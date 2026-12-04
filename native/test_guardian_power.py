"""Guardian G5: power readers, runway, power and sleep alerts, events and setup hints.

Every command is answered by FakeMac on a virtual clock; nothing runs on this Mac."""

import pathlib
import plistlib
import sqlite3
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import guardian_power as gp
from alerts import Alerts
from collector import Collector
from guardian_power import (
    GuardianPower,
    auto_login,
    back_alert,
    battery_alert,
    earning_now,
    low_alert,
    parse_battery,
    parse_filevault,
    parse_pmset,
    parse_root,
    parse_times,
    pending_update,
    power_events,
    runway,
    runway_text,
)
from history import History
from notify_settings import DEFAULTS, KINDS, URGENT, NotificationSettings

ACCOUNT = 'acct'
NOON = time.mktime((2026, 9, 28, 12, 0, 0, 0, 0, -1))
ON_BATTERY = 'BloomGauge · on battery'
AT_30, AT_15 = 'BloomGauge · battery at 30%', 'BloomGauge · battery at 15%'
BACK = 'BloomGauge · back on power'
COMMANDS = {
    '/usr/sbin/sysctl': 'sysctl',
    '/usr/bin/fdesetup': 'fdesetup',
    '/usr/bin/pmset': 'pmset',
}


def macos_update(name, version):
    return {'Display Name': name, 'Display Version': version, 'MobileSoftwareUpdate': True}


def fake_push(ready=True, accept=True):
    push = Mock()
    push.enqueue_notice.return_value = accept
    push.has_event.return_value = False
    push.ready.return_value = ready
    return push


class FakeMac:
    """This Mac's read-only commands (ioreg, sysctl, fdesetup, pmset) on the test clock."""

    def __init__(self, clock):
        self.clock = clock
        self.has_battery = True
        self.external, self.charging = True, False
        self.level, self.since, self.rate = 80.0, None, 0.0  # percent at `since`, %/h drain
        self.amperage, self.full = 0, 7500  # mA, mAh
        self.remaining = None  # macOS's minutes to empty
        self.lid, self.lid_sleeps = 'open', True
        self.reason, self.wake_reason = 'Idle Sleep', 'lid'
        self.boot, self.slept, self.woke = NOON - 3 * 86400, NOON - 7200, NOON - 3600
        self.filevault = 'FileVault is On.\n'
        self.pmset = None  # text for pmset -g batt
        self.fail = set()  # commands that fail: 'battery', 'root', 'sysctl', 'fdesetup'
        self.calls = []

    def percent(self):
        if self.since is None:
            return self.level
        return max(0.0, min(100.0, self.level - self.rate * (self.clock() - self.since) / 3600))

    def unplug(self, amperage=-2500, remaining=None):
        """On battery; the percent falls at the rate the current implies."""
        self.level, self.since = self.percent(), self.clock()
        self.rate = -amperage / self.full * 100
        self.external, self.charging = False, False
        self.amperage, self.remaining = amperage, remaining

    def weak_charger(self, amperage=-1500):
        """AC attached, not charging, the battery still falling (a charger too small)."""
        self.unplug(amperage)
        self.external = True

    def plug(self, rate=40.0):
        self.level, self.since, self.rate = self.percent(), self.clock(), -rate
        self.external, self.charging, self.amperage, self.remaining = True, True, 2000, None

    def __call__(self, args, **kwargs):
        assert kwargs.get('timeout') and kwargs.get('check'), kwargs
        name = COMMANDS.get(args[0])
        if args[0] == '/usr/sbin/ioreg':
            name = 'battery' if 'AppleSmartBattery' in args else 'root'
        self.calls.append(name)
        if name in self.fail:
            raise subprocess.CalledProcessError(1, args)
        if name == 'battery':
            percent = self.percent()
            entry = {
                'CurrentCapacity': int(round(percent)),
                'MaxCapacity': 100,
                'AppleRawCurrentCapacity': int(self.full * percent / 100),
                'InstantAmperage': self.amperage,
                'Amperage': self.amperage,
                'ExternalConnected': self.external,
                'IsCharging': self.charging,
                'FullyCharged': self.external and percent >= 100,
                'AvgTimeToEmpty': self.remaining or 65535,
                'TimeRemaining': 65535,
            }
            out = plistlib.dumps([entry] if self.has_battery else [])
        elif name == 'root':
            entry = {'Last Sleep Reason': self.reason, 'Wake Reason': self.wake_reason}
            if self.lid:
                entry.update(
                    AppleClamshellState=self.lid == 'closed',
                    AppleClamshellCausesSleep=self.lid_sleeps,
                )
            out = plistlib.dumps([entry])
        elif name == 'sysctl':
            out = ''.join(
                '{ sec = %d, usec = %d } Mon Sep 28 12:00:00 2026\n' % (int(t), round(t % 1 * 1e6))
                for t in (self.boot, self.slept, self.woke)
            ).encode()
        elif name == 'fdesetup':
            out = self.filevault.encode()
        else:
            out = (self.pmset or '').encode()
        return SimpleNamespace(stdout=out, returncode=0)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.settings = NotificationSettings(self.h)
        self.push = fake_push()
        self.alerts = Alerts(self.h, self.settings, self.push, clock=lambda: self.now)
        self.now = NOON
        self.mac = FakeMac(lambda: self.now)
        self.prefs = {gp.LOGIN_PREFS: {}, gp.UPDATE_PREFS: {}}
        self.power = self.monitor()

    def monitor(self):
        return GuardianPower(
            self.h, self.alerts, runner=self.mac, read_plist=self.prefs.get, os_major='26'
        )

    def raw(self, earning=True, online=True):
        return {
            'written_at': self.now - 1,
            'trust': {'status': 'online' if online else 'connecting'},
            'warm_models': ['gemma-4'] if earning else [],
        }

    def tick(self, seconds=5, earning=True, source=None, account=ACCOUNT, raw=None):
        self.now += seconds
        if source is None:
            source = 'AC Power' if self.mac.external else 'Battery Power'
        hardware = {'at': self.now - 0.5, 'powerSource': source} if source != 'none' else {}
        self.power.tick(self.now, hardware, self.raw(earning) if raw is None else raw, account)

    def wait(self, seconds, **kwargs):
        for _ in range(int(seconds // 5)):
            self.tick(**kwargs)

    def sent(self):
        """(title, body) of every alert handed to the phone, in order."""
        return [(c.args[2], c.args[3]) for c in self.push.enqueue_notice.call_args_list]

    def titles(self):
        return [t for t, _ in self.sent()]

    def on_mac(self):
        """(at, title, body) of every notification queued for this Mac, in order."""
        with self.h.lock:
            rows = self.h.db.execute('SELECT at, title, body FROM native_notifications ORDER BY at')
            return [tuple(r) for r in rows]

    def mac_titles(self):
        return [t for _, t, _ in self.on_mac()]

    def events(self, *kinds):
        rows = power_events(self.h, 0, self.now + 1)
        return [r for r in rows if not kinds or r['kind'] in kinds]

    def drain_to(self, percent, limit=6 * 3600, **kwargs):
        """Tick until the battery reads `percent` or lower."""
        for _ in range(int(limit // 5)):
            if self.power.percent(self.now) is not None and self.power.percent(self.now) <= percent:
                return
            self.tick(**kwargs)
        self.fail('battery never reached %s%%' % percent)


class ParserTests(unittest.TestCase):
    def battery(self, **values):
        base = {
            'CurrentCapacity': 85,
            'MaxCapacity': 100,
            'AppleRawCurrentCapacity': 7000,
            'InstantAmperage': -2400,
            'Amperage': -2300,
            'ExternalConnected': False,
            'IsCharging': False,
            'FullyCharged': False,
            'AvgTimeToEmpty': 170,
            'TimeRemaining': 175,
        }
        return plistlib.dumps([{**base, **values}])

    def test_ioreg_battery(self):
        self.assertEqual(
            parse_battery(self.battery()),
            {
                'present': True,
                'percent': 85,
                'external': False,
                'charging': False,
                'charged': False,
                'amperage': -2400,
                'charge': 7000,
                'remaining': 170,
            },
        )
        # Older ioreg prints a negative current as its unsigned 64-bit twin.
        twin = parse_battery(self.battery(InstantAmperage=(1 << 64) - 2400))
        self.assertEqual(twin['amperage'], -2400)
        self.assertEqual(parse_battery(self.battery(InstantAmperage='x'))['amperage'], -2300)
        on_ac = parse_battery(
            self.battery(
                ExternalConnected=True, IsCharging=True, InstantAmperage=1800, AvgTimeToEmpty=65535
            )
        )
        self.assertEqual(
            (on_ac['external'], on_ac['charging'], on_ac['remaining']), (True, True, None)
        )
        unknown = parse_battery(self.battery(AvgTimeToEmpty=65535, TimeRemaining=65535))
        self.assertIsNone(unknown['remaining'])
        # Intel Macs report capacities in mAh.
        intel = parse_battery(self.battery(CurrentCapacity=3000, MaxCapacity=6000))
        self.assertEqual(intel['percent'], 50)
        self.assertEqual(parse_battery(plistlib.dumps([])), {'present': False})  # a desktop
        for bad in (b'', b'not a plist', plistlib.dumps({'a': 1}), self.battery(MaxCapacity=0)):
            self.assertIsNone(parse_battery(bad), bad)

    def test_pmset_fallback(self):
        head = "Now drawing from '%s'\n -InternalBattery-0 (id=4653155)\t"
        on_battery = parse_pmset(
            head % 'Battery Power' + '85%; discharging; 3:12 remaining present: true\n'
        )
        self.assertEqual(
            on_battery,
            {
                'present': True,
                'percent': 85,
                'external': False,
                'charging': False,
                'charged': False,
                'amperage': None,
                'charge': None,
                'remaining': 192,
            },
        )
        pending = parse_pmset(
            head % 'Battery Power' + '85%; discharging; (no estimate) present: true'
        )
        self.assertIsNone(pending['remaining'])
        held = parse_pmset(head % 'AC Power' + '80%; AC attached; not charging present: true')
        self.assertEqual((held['external'], held['charging'], held['percent']), (True, False, 80))
        charged = parse_pmset(head % 'AC Power' + '100%; charged; 0:00 remaining present: true')
        self.assertTrue(charged['charged'])
        charging = parse_pmset(head % 'AC Power' + '47%; charging; 1:02 remaining present: true')
        self.assertTrue(charging['charging'])
        self.assertEqual(parse_pmset("Now drawing from 'AC Power'\n"), {'present': False})
        self.assertIsNone(parse_pmset('garbage'))

    def test_root_domain_times_and_filevault(self):
        laptop = plistlib.dumps(
            [
                {
                    'AppleClamshellState': True,
                    'AppleClamshellCausesSleep': False,
                    'Last Sleep Reason': 'Low Power Sleep',
                    'Wake Reason': 'pwrbtn rtc',
                }
            ]
        )
        self.assertEqual(
            parse_root(laptop),
            {
                'lid': 'closed',
                'lidSleeps': False,
                'sleepReason': 'Low Power Sleep',
                'wakeReason': 'pwrbtn rtc',
            },
        )
        desktop = parse_root(plistlib.dumps([{'Last Sleep Reason': 'Idle Sleep'}]))
        self.assertEqual(
            (desktop['lid'], desktop['lidSleeps'], desktop['sleepReason']),
            (None, None, 'Idle Sleep'),
        )
        self.assertIsNone(parse_root(b'x'))
        self.assertIsNone(parse_root(plistlib.dumps([])))
        text = (
            '{ sec = 1789129248, usec = 812585 } Fri Sep 11 07:20:48 2026\n'
            '{ sec = 1790659646, usec = 189558 } Tue Sep 29 00:27:26 2026\n'
            '{ sec = 1790681971, usec = 200550 } Tue Sep 29 06:39:31 2026\n'
        )
        times = parse_times(text)
        self.assertAlmostEqual(times['sleep'], 1790659646.189558)
        self.assertAlmostEqual(times['wake'] - times['sleep'], 6 * 3600 + 12 * 60 + 5.011, places=3)
        never = parse_times(text.replace('1790659646', '0').replace('189558', '0'))
        self.assertIsNone(never['sleep'])
        self.assertIsNone(parse_times(text.splitlines()[0]))
        self.assertIs(parse_filevault('FileVault is On.\n'), True)
        self.assertIs(parse_filevault('FileVault is Off.\n'), False)
        self.assertIs(parse_filevault('FileVault is On.\nDeferred enablement is active'), True)
        self.assertIsNone(parse_filevault('Error: not allowed'))

    def test_preferences(self):
        self.assertIs(auto_login({'autoLoginUser': 'andrew'}), True)
        self.assertIs(auto_login({'lastUserName': 'andrew'}), False)
        self.assertIsNone(auto_login(None))
        updates = {
            'RecommendedUpdates': [
                {'Display Name': 'Safari', 'Display Version': '27.0'},
                macos_update('macOS 27.0.1', '27.0.1'),
                macos_update('macOS Tahoe 26.7.1', '26.7.1'),
            ]
        }
        # Automatic installs stay within the running major version.
        self.assertEqual(pending_update(updates, '26'), 'macOS Tahoe 26.7.1')
        self.assertIsNone(pending_update(updates, '25'))
        self.assertIsNone(pending_update(None, '26'))
        self.assertIsNone(pending_update({'RecommendedUpdates': 'x'}, '26'))

    def test_earning_means_online_with_a_model_loaded(self):
        now = NOON
        raw = {'written_at': now - 2, 'trust': {'status': 'online'}, 'warm_models': ['gemma']}
        self.assertTrue(earning_now(raw, now))
        self.assertFalse(earning_now({**raw, 'warm_models': []}, now))  # idle-unloaded
        self.assertFalse(earning_now({**raw, 'trust': {'status': 'connecting'}}, now))
        self.assertFalse(earning_now({**raw, 'written_at': now - 120}, now))  # provider stopped
        self.assertFalse(earning_now(None, now))


class RunwayTests(unittest.TestCase):
    def sample(self, at, percent, amperage=None, charge=None, earning=True):
        return {
            'at': at,
            'percent': percent,
            'amperage': amperage,
            'charge': charge,
            'earning': earning,
        }

    def test_mean_current_while_earning(self):
        battery = {'percent': 80, 'external': False, 'remaining': 400}
        samples = [
            self.sample(NOON - 60, 81, -2000, 6100),
            self.sample(NOON - 30, 80, -3000, 6000),
            self.sample(NOON - 90, 81, -500, 6100, earning=False),  # idle, not serving: left out
        ]
        minutes, source = runway(samples, battery, NOON)
        # 6000 mAh x 79/80 usable before Low Power Sleep at 1%, at 2500 mA.
        self.assertEqual(source, 'current')
        self.assertAlmostEqual(minutes, 6000 * 79 / 80 / 2500 * 60)
        self.assertEqual(runway_text(minutes), 'about 2 h 20 min')
        # Readings older than 15 min don't count for the current.
        old = [self.sample(NOON - t, 81, -9000, 6100) for t in (1000, 990, 980)]
        self.assertEqual(runway(old, battery, NOON)[1], 'macos')

    def test_the_first_estimate_needs_three_readings(self):
        """Right after an unplug one reading can be off several-fold (idle vs inference): the
        first alert names no time left until the run has three."""
        battery = {'percent': 80, 'external': False, 'remaining': 400}
        two = [self.sample(NOON - 30, 80, -900, 6000), self.sample(NOON, 80, -4000, 6000)]
        self.assertEqual(runway(two, battery, NOON), (None, None))
        three = [self.sample(NOON - 60, 80, -2000, 6000)] + two
        self.assertEqual(runway(three, battery, NOON)[1], 'current')

    def test_percent_fall_then_macos_estimate(self):
        battery = {'percent': 76, 'external': False, 'remaining': 300}
        samples = [self.sample(NOON - 1200, 80), self.sample(NOON - 600, 78), self.sample(NOON, 76)]
        minutes, source = runway(samples, battery, NOON)
        self.assertEqual(source, 'percent')  # 4 points in 20 min: 12 %/h
        self.assertAlmostEqual(minutes, 75 / 12 * 60)
        # Three readings within a minute: too short a fall, so macOS's own estimate.
        close = [self.sample(NOON - 60, 76), self.sample(NOON - 30, 76), self.sample(NOON, 76)]
        minutes, source = runway(close, battery, NOON)
        self.assertEqual((source, round(minutes)), ('macos', round(300 * 75 / 76)))
        self.assertEqual(runway(close, {**battery, 'remaining': None}, NOON), (None, None))
        self.assertEqual(runway(close, {**battery, 'external': True}, NOON), (None, None))
        self.assertEqual(runway([], None, NOON), (None, None))
        # A tiny current would mean days: not an estimate.
        tiny = [self.sample(NOON - t, 80, -5, 6000) for t in (60, 30, 0)]
        self.assertEqual(runway(tiny, {'percent': 80, 'external': False}, NOON), (None, None))

    def test_plain_rounding(self):
        for minutes, text in (
            (4, 'under 10 min'),
            (12, 'about 10 min'),
            (34, 'about 35 min'),
            (57, 'about 55 min'),
            (58, 'about 1 h'),
            (100, 'about 1 h 40 min'),
            (120, 'about 2 h'),
            (134, 'about 2 h 10 min'),
            (None, None),
        ):
            self.assertEqual(runway_text(minutes), text, minutes)

    def test_texts_fit_the_phone(self):
        for kind in ('battery', 'draining', 'ups'):
            for left in ('about 1 h 40 min', None):
                for title, body in (
                    battery_alert(kind, 85, left),
                    low_alert(kind, 15, left),
                    back_alert(kind, 42),
                    back_alert(kind, None),
                ):
                    self.assertLessEqual(len(title), 60, title)
                    self.assertLessEqual(len(body), 240, body)
                    self.assertNotIn('$', body)
        self.assertEqual(
            battery_alert('battery', 85, 'about 1 h 40 min')[1],
            'This Mac is earning on battery (85%). It sleeps in about 1 h 40 min at this battery drain, and '
            'earning stops. Plug it in to keep earning.',
        )


class TransitionTests(Fixture):
    def test_unplugged_while_earning_then_back_on_power(self):
        self.wait(60)
        self.assertEqual(self.sent(), [])
        self.mac.unplug(-2500)
        self.wait(115)
        self.assertEqual(self.sent(), [])  # moving the Mac for a minute or two is not news
        self.wait(10)
        [(title, body)] = self.sent()
        self.assertEqual(title, ON_BATTERY)
        self.assertIn('earning on battery (79%)', body)
        self.assertIn('It sleeps in about 2 h 20 min at this battery drain', body)
        call = self.push.enqueue_notice.call_args
        self.assertEqual(call.kwargs['screen'], 'overview')
        self.assertTrue(call.args[1].startswith('power-battery-'))
        self.wait(600)
        self.assertEqual(len(self.sent()), 1)  # once per run
        self.mac.plug()
        self.wait(55)
        self.assertEqual(self.mac_titles(), [ON_BATTERY])  # power must hold for a minute
        self.wait(10)
        # Back on power: a note on this Mac only; the phone got just the warning.
        self.assertEqual(self.mac_titles(), [ON_BATTERY, BACK])
        self.assertRegex(self.on_mac()[-1][2], r'^This Mac is on power again \(7\d%\)\.$')
        self.assertEqual(self.titles(), [ON_BATTERY])
        self.assertEqual(self.alerts.recent(ACCOUNT)[0]['channels'], ['mac'])
        self.wait(600)
        self.assertEqual(len(self.on_mac()), 2)
        self.assertEqual([e['kind'] for e in self.events('ac', 'battery')], ['ac', 'battery', 'ac'])
        battery = self.events('battery')[0]
        self.assertEqual(
            (battery['percent'], battery['earning'], battery['detail']), (80, True, {'from': 'ac'})
        )

    def test_a_brief_unplug_sends_nothing(self):
        self.wait(30)
        for _ in range(8):  # moved around the house: 100 s unplugged at a time, for 30 min
            self.mac.unplug()
            self.wait(100)
            self.mac.plug()
            self.wait(125)
        self.assertEqual((self.sent(), self.on_mac()), ([], []))
        self.assertEqual(len(self.events('battery')), 8)  # still recorded for the ledger

    def test_a_loose_cable_is_one_alert(self):
        self.wait(30)
        for _ in range(8):  # unplugged 3 min, back 90 s (each a run of its own), for 36 min
            self.mac.unplug()
            self.wait(180)
            self.mac.plug()
            self.wait(90)
        self.assertEqual(self.titles(), [ON_BATTERY])  # one alert per 30 min
        self.assertEqual(self.mac_titles(), [ON_BATTERY, BACK])
        # A blip under a minute continues the run: no note, no second alert.
        self.mac.unplug()
        self.wait(1900)
        before = len(self.on_mac())
        self.mac.plug()
        self.wait(30)
        self.mac.unplug()
        self.wait(180)
        self.assertEqual(len(self.on_mac()), before)

    def test_battery_levels_once_each_until_it_charges(self):
        self.mac.level = 45
        self.wait(30)
        self.mac.unplug(-3000)  # 40 %/h
        self.drain_to(30)
        self.wait(5)
        self.assertEqual(self.titles(), [ON_BATTERY, AT_30])
        self.assertIn('still earning on battery. It sleeps in about', self.sent()[-1][1])
        self.drain_to(15)
        self.wait(5)
        self.assertEqual(self.titles()[-1], AT_15)
        self.drain_to(5)
        self.assertEqual(len(self.sent()), 3)
        # Charged above 35%, unplugged again later: 30% and 15% are told again.
        self.mac.plug(rate=60)
        self.wait(3600)
        self.assertEqual(self.mac_titles()[-1], BACK)
        self.mac.unplug(-3000)
        self.drain_to(30)
        self.wait(5)
        self.assertEqual(self.titles()[3:], [ON_BATTERY, AT_30])

    def test_first_seen_below_a_level_is_one_alert_with_the_percent(self):
        self.mac.level = 25
        self.mac.unplug(-2500)
        self.wait(130)
        [(title, body)] = self.sent()
        self.assertEqual(title, ON_BATTERY)
        self.assertIn('(24%)', body)
        self.drain_to(15)
        self.wait(5)
        self.assertEqual(self.titles(), [ON_BATTERY, AT_15])

    def test_without_three_readings_the_alert_names_no_time(self):
        self.wait(30)
        self.mac.unplug(-2500)
        self.tick()
        self.mac.fail = {'battery'}  # ioreg stops answering, pmset too: one reading only
        self.wait(130)
        [(title, body)] = self.sent()
        self.assertEqual(title, ON_BATTERY)
        self.assertIn('It sleeps when the battery runs low, and earning stops.', body)
        self.assertNotIn(' h ', body)

    def test_nothing_while_not_earning(self):
        self.mac.unplug()
        self.wait(300, earning=False)  # the model is unloaded
        self.wait(300, raw={'written_at': self.now - 300})  # the provider is stopped
        self.wait(300, raw=self.raw(online=False))  # not trusted to serve yet
        self.assertEqual(self.sent(), [])
        self.assertEqual(len(self.events('battery')), 1)  # the event is still recorded
        self.assertFalse(self.events('battery')[0]['earning'])
        self.wait(115)  # the model loads again on battery: earning for 2 min first
        self.assertEqual(self.sent(), [])
        self.wait(10)
        self.assertEqual(self.titles(), [ON_BATTERY])

    def test_no_account_records_events_but_sends_nothing(self):
        self.mac.unplug()
        self.wait(300, account='')
        self.assertEqual(self.sent(), [])
        self.assertEqual(len(self.events('battery')), 1)

    def test_a_weak_charger(self):
        self.wait(30)
        self.mac.weak_charger(-1500)
        self.wait(25)
        self.assertEqual(self.events('draining'), [])  # one weak reading is not enough
        self.wait(180)
        [(title, body)] = self.sent()
        self.assertEqual(title, 'BloomGauge · charger not keeping up')
        self.assertIn('draining while this Mac earns on power (79%)', body)
        self.assertIn('It sleeps in about 3 h 50 min', body)
        self.assertEqual(self.events('draining')[0]['detail'], {'from': 'ac'})
        self.mac.plug()
        self.wait(120)
        self.assertEqual(self.mac_titles()[-1], 'BloomGauge · battery steady')
        self.assertRegex(self.on_mac()[-1][2], r'^The battery is no longer draining \(\d+%\)\.$')
        self.assertEqual(len(self.sent()), 1)  # the note is for this Mac only

    def test_a_weak_charger_is_told_once_per_plug_in(self):
        self.wait(30)
        for _ in range(6):  # the charger keeps up for 5 min, then can't for 5 min, for an hour
            self.mac.weak_charger(-1500)
            self.wait(300)
            self.mac.plug(rate=0)
            self.wait(300)
        self.assertEqual(self.titles(), ['BloomGauge · charger not keeping up'])
        # Unplugged and plugged into the same charger: a new plug-in may be told again.
        self.mac.unplug()
        self.wait(60)
        self.mac.weak_charger(-1500)
        self.wait(300)
        self.assertEqual(self.titles(), ['BloomGauge · charger not keeping up'] * 2)

    def test_unplugged_after_a_weak_charger_alert(self):
        self.wait(30)
        self.mac.weak_charger(-1500)
        self.wait(240)
        self.assertEqual(self.titles(), ['BloomGauge · charger not keeping up'])
        self.mac.unplug(-1500)  # the cable comes out: that is news of its own
        self.wait(130)
        self.assertEqual(self.titles(), ['BloomGauge · charger not keeping up', ON_BATTERY])

    def test_ups_power_on_a_desktop(self):
        self.mac.has_battery = False
        self.mac.lid = None
        self.wait(30)
        self.wait(115, source='UPS Power')
        self.assertEqual(self.sent(), [])
        self.wait(10, source='UPS Power')
        self.assertEqual(self.titles(), ['BloomGauge · on UPS power'])
        self.wait(120, source='AC Power')
        self.assertEqual(self.on_mac()[-1][1:], (BACK, 'This Mac is on power again.'))
        self.assertEqual([e['kind'] for e in self.events('ac', 'ups')], ['ac', 'ups', 'ac'])

    def test_without_telemetry_the_battery_reading_decides(self):
        self.wait(30, source='none')
        self.mac.unplug()
        self.wait(160, source='none')
        self.assertEqual(self.titles(), [ON_BATTERY])


class DeliveryTests(Fixture):
    def test_quiet_hours_hold_nothing_but_the_back_on_power_note(self):
        self.assertIn('power', URGENT)
        self.settings.save({'quietHours': {'enabled': True, 'start': '11:00', 'end': '13:00'}})
        self.mac.level = 32
        self.mac.unplug(-3000)
        self.drain_to(30)
        self.wait(5)
        self.assertEqual(self.titles(), [ON_BATTERY, AT_30])
        self.mac.plug()
        self.wait(120)
        self.assertEqual(len(self.sent()), 2)  # the optional note is dropped, not held
        self.assertFalse(self.power.state['owed'])

    def test_quiet_hours_the_owner_turned_off_drop_nothing(self):
        """Andrew, Sep 30: quiet hours are off unless the owner turns them on; times kept from a
        window turned off again hold nothing (the back-on-power note isn't dropped)."""
        self.settings.save({'quietHours': {'enabled': True, 'start': '11:00', 'end': '13:00'}})
        self.settings.save({'quietHours': {'enabled': False}})
        self.mac.unplug(-3000)
        self.wait(130)
        self.mac.plug()
        self.wait(120)
        self.assertEqual(self.mac_titles(), [ON_BATTERY, BACK])

    def test_a_weak_charger_at_night_is_told_that_night_with_quiet_hours_off(self):
        """Andrew, Sep 30: the charger alert isn't urgent, so only quiet hours the owner turned
        on hold it (Review B3, below); with the defaults it comes at 22:30, not after 07:00."""
        self.now = time.mktime((2026, 9, 28, 22, 30, 0, 0, 0, -1))
        start = self.now
        self.mac.level = 95
        while self.now < start + 3600:  # draining 5 min, steady 5 min
            self.mac.weak_charger(-400)
            self.wait(300)
            self.mac.plug(rate=0)
            self.wait(300)
        (at, title, _), *_ = self.on_mac()
        self.assertEqual(title, 'BloomGauge · charger not keeping up')
        self.assertLess(at, start + 3600)
        self.assertEqual(self.titles(), [title])

    def test_turned_off_is_final_and_retries_nothing(self):
        self.settings.save({'kinds': {'power': {'mac': False, 'phone': False}}})
        self.mac.level = 35
        self.mac.unplug(-3000)
        self.drain_to(12)
        self.push.enqueue_notice.assert_not_called()
        self.settings.save({'kinds': {'power': {'mac': True, 'phone': True}}})
        self.wait(60)
        self.push.enqueue_notice.assert_not_called()  # those levels were passed while off

    def test_phone_only_waits_for_a_phone(self):
        self.settings.save({'kinds': {'power': {'mac': False}}})
        self.push.ready.return_value = False
        self.mac.unplug()
        self.wait(120)
        self.push.enqueue_notice.assert_not_called()
        self.push.ready.return_value = True
        self.wait(30)
        self.assertEqual(self.titles(), [ON_BATTERY])

    def test_a_restart_mid_run_does_not_repeat(self):
        self.mac.level = 40
        self.mac.unplug(-3000)
        self.drain_to(30)
        self.wait(5)
        self.assertEqual(len(self.sent()), 2)
        self.power = self.monitor()  # BloomGauge restarts, still on battery
        self.wait(600)
        self.assertEqual(len(self.sent()), 2)
        self.drain_to(15)
        self.wait(5)
        self.assertEqual(self.titles()[-1], AT_15)

    def test_at_most_eight_in_any_24_hours(self):
        """The cap is rolling: midnight doesn't start a fresh eight (Review B3)."""
        self.now = time.mktime((2026, 9, 28, 20, 0, 0, 0, 0, -1))
        midnight = time.mktime((2026, 9, 29, 0, 0, 0, 0, 0, -1))
        self.mac.level = 90
        for _ in range(10):  # unplugged 40 min, plugged 20 min: an alert and a note each hour
            self.mac.unplug(-500)
            self.wait(2400)
            self.mac.plug(rate=10)
            self.wait(1200)
        self.assertEqual(len(self.on_mac()), gp.DAILY_CAP)
        self.assertEqual([at for at, _, _ in self.on_mac() if at >= midnight], [])
        self.assertEqual(len(self.power.state['sent']), gp.DAILY_CAP)
        # A day after the first, alerts come again.
        self.now = self.on_mac()[0][0] + 86400
        self.mac.unplug(-500)
        self.wait(130)
        self.assertEqual(self.mac_titles()[-1], ON_BATTERY)

    def test_a_weak_charger_at_night_waits_for_the_morning(self):
        """Review B3: a marginal charger under bursty inference, quiet hours 22:00-07:00. Before,
        11 urgent alerts in one night with the battery never below 71%. Now one, after 07:00."""
        self.settings.save({'quietHours': {'enabled': True, 'start': '22:00', 'end': '07:00'}})
        self.now = time.mktime((2026, 9, 28, 22, 30, 0, 0, 0, -1))
        morning = time.mktime((2026, 9, 29, 7, 0, 0, 0, 0, -1))
        self.mac.level = 95
        while self.now < morning + 1800:  # draining 5 min, steady 5 min, for 9 hours
            self.mac.weak_charger(-400)
            self.wait(300)
            self.mac.plug(rate=0)
            self.wait(300)
        (at, title, _), *rest = self.on_mac()
        self.assertEqual(title, 'BloomGauge · charger not keeping up')
        self.assertGreaterEqual(at, morning)
        self.assertEqual(self.titles(), [title])  # the phone too, once
        # The Mac alone hears when the drain pauses; nothing else all night.
        self.assertEqual([t for _, t, _ in rest], ['BloomGauge · battery steady'])
        self.assertGreater(self.power.percent(self.now), 60)  # never near a low battery

    def test_a_low_battery_still_comes_through_quiet_hours_on_a_weak_charger(self):
        self.settings.save({'quietHours': {'enabled': True, 'start': '11:00', 'end': '13:00'}})
        self.mac.level = 34
        self.mac.weak_charger(-3000)
        self.drain_to(30)
        self.wait(5)
        # The charger alert waits for the morning; the 30% one is urgent and says it all.
        self.assertEqual(self.titles(), [AT_30])
        self.assertIn("its charger isn't keeping up", self.sent()[0][1])
        self.settings.save({'quietHours': {'enabled': False}})
        self.wait(60)
        self.assertEqual(self.titles(), [AT_30])  # told by the 30% alert: not again

    def test_after_an_update_power_alerts_follow_the_problems_switches(self):
        """Review C D1: settings saved by a build without power alerts. Whoever switched
        'problems' off (or off for the phone) gets no power alerts there either, and quiet hours
        hold nothing new for them."""
        old = {k: dict(v) for k, v in DEFAULTS['kinds'].items() if k != 'power'}
        old['problems'] = {'mac': True, 'phone': False}
        self.h.cache(
            'notification-settings',
            {'kinds': old, 'quietHours': {'enabled': True, 'start': '11:00', 'end': '13:00'}},
        )
        self.assertEqual(self.settings.get()['kinds']['power'], {'mac': True, 'phone': False})
        self.mac.unplug()
        self.wait(130)
        self.push.enqueue_notice.assert_not_called()
        self.assertEqual(self.mac_titles(), [ON_BATTERY])

    def test_after_an_update_all_alerts_off_stays_off(self):
        old = {k: {'mac': False, 'phone': False} for k in DEFAULTS['kinds'] if k != 'power'}
        self.h.cache('notification-settings', {'kinds': old})
        self.mac.unplug()
        self.wait(300)
        self.assertEqual((self.sent(), self.on_mac()), ([], []))


class EventTests(Fixture):
    def test_sleep_wake_restart_and_lid(self):
        self.mac.unplug(-2500)
        self.wait(60)
        rows = self.events('sleep', 'restart')
        self.assertEqual([r['kind'] for r in rows], ['restart', 'sleep'])
        self.assertEqual((rows[1]['at'], rows[1]['until']), (NOON - 7200, NOON - 3600))
        self.assertIsNone(rows[1]['percent'])  # before BloomGauge was watching
        self.assertIsNone(rows[0]['until'])  # booted days before this first reading
        self.assertEqual(rows[0]['detail'], {'login': 'FileVault is on'})
        # The battery runs flat: macOS sleeps at 1%, and the Mac wakes on power 6 h later.
        self.drain_to(2)
        slept = self.now + 60
        self.mac.slept, self.mac.woke, self.mac.reason = slept, slept + 6 * 3600, 'Low Power Sleep'
        self.mac.wake_reason = 'pwrbtn rtc'
        self.now = slept + 6 * 3600 + 1
        self.mac.plug()
        self.tick()
        sleep = self.events('sleep')[-1]
        self.assertEqual((sleep['at'], sleep['until']), (slept, slept + 6 * 3600))
        self.assertEqual(
            sleep['detail'], {'reason': 'Low Power Sleep', 'wake': 'pwrbtn rtc', 'power': 'battery'}
        )
        self.assertEqual((sleep['percent'], sleep['earning']), (2, True))
        self.wait(60)
        self.assertEqual(len(self.events('sleep')), 2)  # once
        # The lid closes with an external display (the Mac stays awake): recorded.
        self.mac.lid, self.mac.lid_sleeps = 'closed', False
        self.wait(65)
        lids = [r['kind'] for r in self.events('lid-open', 'lid-closed')]
        self.assertEqual(lids, ['lid-open', 'lid-closed'])
        self.assertEqual(self.events('lid-closed')[0]['detail'], {'lidSleeps': False})
        # A restart: noted with the time BloomGauge first saw it (login and app start).
        self.mac.boot = self.now + 10
        self.now += 400
        self.power = self.monitor()
        self.tick()
        restart = self.events('restart')[-1]
        self.assertEqual((restart['at'], restart['until']), (self.mac.boot, self.now))

    def test_darkwakes_it_slept_through_fold_into_the_first_sleep(self):
        """Review B10: the lid closed at night (Sep 26), maintenance DarkWakes about hourly,
        which this process didn't run in. kern.sleeptime then names the last DarkWake's sleep
        (53 s, "Maintenance Sleep"); the row starts at the loop's last pass instead."""
        self.wait(60)
        last_pass = self.now
        self.mac.slept, self.mac.reason = self.now + 9 * 3600, 'Maintenance Sleep'
        self.mac.woke = self.mac.slept + 53
        self.mac.wake_reason = 'lid'
        self.now = self.mac.woke + 2
        self.tick()
        sleep = self.events('sleep')[-1]
        self.assertEqual((sleep['at'], sleep['until']), (last_pass, self.mac.woke))
        self.assertEqual(
            sleep['detail'], {'reason': None, 'wake': 'lid', 'power': 'ac', 'darkWakes': True}
        )

    def test_a_darkwake_it_ran_in_continues_the_sleep(self):
        """The loop ran in a DarkWake: its sleep row stays one row until the full wake, with the
        first sleep's reason, and the closed lid seen then is not "closed while awake"."""
        self.wait(60)
        closed = self.now + 30
        self.mac.slept, self.mac.woke = closed, closed + 3600
        self.mac.reason, self.mac.wake_reason = 'Clamshell Sleep', 'RTC (Maintenance)'
        self.mac.lid, self.mac.lid_sleeps = 'closed', True
        self.now = self.mac.woke + 1  # the DarkWake: 45 s with the lid shut
        self.wait(40)
        [sleep] = [r for r in self.events('sleep') if r['at'] == closed]
        self.assertEqual(sleep['until'], closed + 3600)
        self.assertEqual(self.events('lid-closed'), [])
        # Back to sleep after 45 s; the owner opens the lid 2 hours later.
        self.mac.slept, self.mac.reason = closed + 3645, 'Maintenance Sleep'
        self.mac.woke, self.mac.wake_reason = closed + 3645 + 7200, 'lid'
        self.mac.lid = 'open'
        self.now = self.mac.woke + 3
        self.wait(10)
        rows = [r for r in self.events('sleep') if r['at'] >= closed]
        self.assertEqual([(r['at'], r['until']) for r in rows], [(closed, self.mac.woke)])
        self.assertEqual(
            rows[0]['detail'],
            {'reason': 'Clamshell Sleep', 'wake': 'lid', 'power': 'ac', 'darkWakes': True},
        )
        self.assertEqual(self.events('lid-closed'), [])
        # A new monitor (BloomGauge restarted) picks the row up where it was.
        self.power = self.monitor()
        self.assertEqual(self.power.slept['at'], closed)

    def test_restarting_bloomgauge_adds_no_duplicates(self):
        self.wait(60)
        count = len(self.events())
        self.power = self.monitor()
        self.wait(60)
        self.assertEqual(len(self.events()), count)

    def test_window_query_and_retention(self):
        self.wait(10)
        self.mac.unplug()
        self.wait(300)
        self.mac.plug()
        self.wait(120)
        start = self.now - 200  # on battery then
        rows = power_events(self.h, start, self.now + 1)
        self.assertEqual(rows[0]['kind'], 'battery')  # the state in effect at the start
        self.assertEqual(rows[-1]['kind'], 'ac')
        later = self.now + 91 * 86400
        self.power.event(later, 'lid-open', later)
        self.assertEqual([e['kind'] for e in power_events(self.h, 0, later + 1)], ['lid-open'])

    def test_a_wake_rereads_right_away(self):
        self.wait(20)
        before = self.mac.calls.count('root')
        self.now += 3 * 3600  # asleep: the loop didn't run
        self.tick()
        self.assertEqual(self.mac.calls.count('root'), before + 1)


class ReadTests(Fixture):
    def test_cadence(self):
        self.wait(3600)
        calls = self.mac.calls
        self.assertEqual(calls.count('battery'), 120)  # every 30 s
        self.assertEqual(calls.count('root'), 60)  # every 60 s
        self.assertEqual(calls.count('sysctl'), 60)
        self.assertEqual(calls.count('fdesetup'), 1)  # daily
        self.assertEqual(calls.count('pmset'), 0)

    def test_fallbacks(self):
        self.mac.fail = {'battery', 'fdesetup'}
        self.mac.pmset = (
            "Now drawing from 'Battery Power'\n"
            ' -InternalBattery-0 (id=1)\t64%; discharging; 2:10 remaining present: true'
        )
        self.mac.external = False
        self.wait(130)
        self.assertEqual(self.power.percent(self.now), 64)
        [(title, body)] = self.sent()
        self.assertIn('(64%)', body)
        self.assertIn('about 2 h 10 min', body)  # macOS's own estimate
        self.assertIsNone(self.power.filevault)
        self.mac.fail = set()
        self.wait(1800)
        self.assertIsNone(self.power.filevault)  # a failed check waits an hour
        self.wait(1850)
        self.assertIs(self.power.filevault, True)

    def test_a_mac_without_a_battery_is_asked_rarely(self):
        self.mac.has_battery = False
        self.wait(3600)
        self.assertEqual(self.mac.calls.count('battery'), 2)
        self.assertIsNone(self.power.percent(self.now))
        self.assertEqual(self.power.view(self.now)['source'], 'ac')


class HintTests(Fixture):
    def hints(self):
        return {h['id']: h['text'] for h in self.power.view(self.now)['hints']}

    def test_restart_update_and_lid_hints(self):
        self.wait(10)
        self.assertEqual(
            self.hints(),
            {
                'restart': 'After a restart, like a macOS update, this Mac waits for your login '
                'before it can earn (FileVault is on).',
                'lid': 'Closing the lid puts this Mac to sleep, even on power, and earning stops. '
                'Keep it open, or connect an external display.',
            },
        )
        self.prefs[gp.UPDATE_PREFS] = {
            'AutomaticallyInstallMacOSUpdates': True,
            'RecommendedUpdates': [macos_update('macOS Tahoe 26.7.1', '26.7.1')],
        }
        self.mac.lid_sleeps = False  # an external display
        self.wait(3600)
        self.assertEqual(
            self.hints(),
            {
                'update': 'macOS Tahoe 26.7.1 can install on its own. After that restart, this Mac '
                'waits for your login before it can earn (FileVault is on).',
                'lid': 'With the lid closed, this Mac stays awake only while an external '
                'display is connected and it is on power.',
            },
        )

    def test_without_filevault_it_depends_on_automatic_login(self):
        self.mac.filevault = 'FileVault is Off.\n'
        self.mac.lid = None  # a desktop Mac
        self.wait(10)
        self.assertEqual(list(self.hints()), ['restart'])
        self.assertIn('(automatic login is off)', self.hints()['restart'])
        self.power = self.monitor()
        self.prefs[gp.LOGIN_PREFS] = {'autoLoginUser': 'andrew'}
        self.wait(10)
        self.assertEqual(self.hints(), {})

    def test_view(self):
        self.mac.unplug(-2500)
        self.wait(30)
        self.assertIsNone(self.power.view(self.now)['runway'])  # too few readings yet
        self.wait(60)
        view = self.power.view(self.now)
        self.assertEqual(
            {k: view[k] for k in ('source', 'runway', 'runwaySource', 'lid', 'lidSleeps')},
            {
                'source': 'battery',
                'runway': 'about 2 h 20 min',
                'runwaySource': 'current',
                'lid': 'open',
                'lidSleeps': True,
            },
        )
        self.assertIs(view['fileVault'], True)
        self.assertEqual(view['percent'], 79)
        self.assertIsNone(self.power.view(self.now + 120)['source'])  # the loop stopped


class CollectorTests(unittest.TestCase):
    def test_the_notification_loop_runs_it_with_telemetry_and_a_verified_account(self):
        with tempfile.TemporaryDirectory() as home:
            c = Collector(pathlib.Path(home))
            try:
                self.assertIsInstance(c.power, GuardianPower)
                self.assertIs(c.alerts.power, c.power)
                self.assertEqual(c.alerts.view('')['power']['hints'], [])  # nothing read yet
                c.power = Mock()
                c.hardware = {'at': 1.0, 'powerSource': 'AC Power', 'cpuTemp': 50}
                c.power_tick()
                _, hardware, raw, account = c.power.tick.call_args.args
                self.assertEqual(hardware, {'at': 1.0, 'powerSource': 'AC Power'})
                self.assertEqual((raw, account), ({}, ''))  # no verified provider identity yet
                c.power.tick.side_effect = RuntimeError('boom')
                with self.assertLogs('bloom.collector', 'ERROR'):
                    c.power_tick()  # logged; the loop goes on
            finally:
                c.close()
                c.history.close()

    def test_a_power_monitor_that_cannot_start_does_not_stop_the_app(self):
        """Review B12: a database error at start (a locked DB) leaves power alerts off, logged;
        the collector starts as it would without the module."""
        import collector

        def broken(*args, **kwargs):
            raise sqlite3.OperationalError('database is locked')

        with tempfile.TemporaryDirectory() as home, patch.object(
            collector, 'GuardianPower', broken
        ):
            with self.assertLogs('bloom.collector', 'ERROR') as logs:
                c = Collector(pathlib.Path(home))
            try:
                self.assertIsNone(c.power)
                self.assertIsNone(c.alerts.power)
                self.assertIn('Power alerts are off', '\n'.join(logs.output))
                c.power_tick()  # a no-op
            finally:
                c.close()
                c.history.close()


class SettingsTests(unittest.TestCase):
    def test_power_kind_is_on_by_default_and_urgent(self):
        self.assertIn('power', KINDS)
        self.assertEqual(DEFAULTS['kinds']['power'], {'mac': True, 'phone': True})
        self.assertIn('power', URGENT)

    def test_power_starts_as_the_saved_problems_switches_once(self):
        """Review C D1: settings saved before power alerts existed. The new kind copies the
        owner's 'problems' choice (the only alerts that came in quiet hours), once."""
        h = History(':memory:')
        self.addCleanup(h.close)
        old = {k: dict(v) for k, v in DEFAULTS['kinds'].items() if k != 'power'}
        old['problems'] = {'mac': False, 'phone': False}
        h.cache('notification-settings', {'kinds': old, 'quietHours': {'enabled': True}})
        settings = NotificationSettings(h)
        self.assertEqual(settings.get()['kinds']['power'], {'mac': False, 'phone': False})
        self.assertEqual(
            h.cache('notification-settings')['kinds']['power'], {'mac': False, 'phone': False}
        )  # saved: the owner's choice from now on
        settings.save({'kinds': {'problems': {'mac': True, 'phone': True}}})
        self.assertEqual(settings.get()['kinds']['power'], {'mac': False, 'phone': False})
        # A partial old switch counts with its default for the other channel.
        h.cache('notification-settings', {'kinds': {'problems': {'phone': False}}})
        self.assertEqual(settings.get()['kinds']['power'], {'mac': True, 'phone': False})

    def test_a_new_install_gets_power_alerts_on(self):
        h = History(':memory:')
        self.addCleanup(h.close)
        power = NotificationSettings(h).get()['kinds']['power']
        self.assertEqual(power, {'mac': True, 'phone': True})
        self.assertIsNone(h.cache('notification-settings'))  # nothing to save for a default

    def test_a_kind_this_build_lacks_keeps_the_other_saved_switches(self):
        h = History(':memory:')
        self.addCleanup(h.close)
        mine = {'mac': False, 'phone': True}
        kinds = {**DEFAULTS['kinds'], 'problems': mine, 'later': {'mac': True}}
        h.cache('notification-settings', {'kinds': kinds})
        self.assertEqual(NotificationSettings(h).get()['kinds']['problems'], mine)


if __name__ == '__main__':
    unittest.main()
