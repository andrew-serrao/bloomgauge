"""Guardian G1, "Keep this Mac earning" (guardian_modes.py): the scope, and keep-warm, restore
and the stall ladder for a model picked by hand, against the fake Darkbloom.

Incidents: Sep 28 22:25 gpt-oss picked by hand (Manual), idle-unloaded, dark overnight; Sep 29
06:55-08:41 a session locked out of paid work (base reward, no jobs) went unnoticed.
"""

import copy
import threading
import unittest
import uuid
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import guardian_modes as gm
import manager
from fake_darkbloom import COORDINATOR, GEMMA, GPT, QWEN, QWEN38, user_mac
from history import History
import test_stall_recovery as ladder

DAY = 86400
MANUAL = {'mode': 'observe'}
DEMAND = {'mode': 'demand', 'demandPolicy': {}}
ARRAY_FORM = """
[backend]
enabled_models = [ 'gpt-oss-20b' ]

# Optional availability windows
[schedule]
enabled = true             # windows only take effect when this is true

[[schedule.windows]]
days  = ["mon", "tue", "wed", "thu", "fri"]
start = "22:00"
end   = "08:00"

[[schedule.windows]]
days = ['sat']
start = '10:00'
end = '12:00'
"""
INLINE_FORM = """
[schedule]
enabled = true
windows = [
    { days = [ 'mon', 'tue', 'wed', 'thu', 'fri' ], end = '08:00', start = '22:00' },
    { days = [ 'saturday' ], end = '12:00', start = '10:00' },
]
"""


def local(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute).timestamp()


def scope_of(settings, **readings):
    return gm.decide(settings, **{'selection': GPT, **readings})['scope']


def quiet_stall(o):
    """No keychain lookup and no request leaves a test: the ladder's nudge goes nowhere."""
    o.stall.keychain = lambda: None
    o.stall.route = Mock(return_value={'kind': 'self-route', 'ok': True, 'code': 'served'})
    o.stall.local = Mock()


def enroll(mac, phase='active', key='autopilot'):
    """Darkbloom Autopilot on: provider.toml's [backend.model_autopilot] consent (what
    Darkbloom and autopilot.state() go by) and the daemon-state fields (`key`: 0.9.15's
    `autopilot`, 0.9.16's `autopilot_state`)."""
    fake = mac.darkbloom
    write = fake.write_state
    table = fake.read_config()
    selected = list((table.get('backend') or {}).get('enabled_models') or []) or ['gemma']
    table['backend.model_autopilot'] = {
        'enabled': True,
        'consent_recorded': True,
        'revision': 'r1',
        'selected_models': selected,
        'paused': phase == 'paused',
    }
    fake.write_config(table)

    def write_state():
        write()
        path = fake.state_path
        if fake.proc and path.exists():
            import json

            state = json.loads(path.read_text())
            state[key] = {
                'enabled': True,
                'active': phase in ('active', 'transitioning'),
                'observe_only': phase == 'shadow',
                'paused': phase == 'paused',
                'revision': 'r1',
            }
            state['autopilot_phase'] = phase
            path.write_text(json.dumps(state))

    fake.write_state = write_state
    write_state()


def demand_for(mac, model, active=30, warm=50):
    """Darkbloom's public capacity feed: `model` has network demand (0.6 per warm Mac)."""

    def snapshot(key=None):
        now = mac.clock.time()
        row = {'id': model, 'active_requests': active, 'queued_requests': 0,
               'warm_providers': warm, 'routable_providers': warm}  # fmt: skip
        value = {'capacity': {'status': 'ok', 'updatedAt': now - 5, 'data': {'models': [row]}}}
        return value if key is None else value.get(key) or {}

    mac.network.snapshot = snapshot


def drained(mac, disabled=True):
    """A start's drain finished and nothing restarted it: running, serving nothing."""
    proc = mac.darkbloom.proc
    proc.lifecycle = {'outcome': 'drained', 'remaining': 0}
    proc.warm = {}
    mac.darkbloom.disabled = disabled
    mac.darkbloom.write_state()


def own_drained(mac, disabled=True):
    """BloomGauge's own `darkbloom start` killed right after its drain (Sep 26): drained, its
    launch agent disabled. Only BloomGauge's own drain is repaired (Review A1)."""
    mac.app.note_command('start', mac.darkbloom.proc.models[0])
    drained(mac, disabled)


def keep_earning(mac, on):
    body = {'action': 'keep-earning', 'requestId': str(uuid.uuid4()), 'enabled': on}
    return mac.app.automatic_control.action(body, 'mac')


def details(mac, kind):
    return [e[3] for e in mac.events((kind,))]


class ScopeTests(unittest.TestCase):
    """decide(): who owns the model choice, and what the Guardian may do."""

    def test_each_scope(self):
        s = gm.decide(DEMAND)
        self.assertEqual((s['scope'], s['owner'], s['keepWarm']), ('manager', 'manager', False))
        s = gm.decide({**DEMAND, 'demandPolicy': {'managerStrategy': 0}})
        self.assertEqual((s['scope'], s['owner']), ('manager', 'optimizer'))
        for mode in ('week', 'optimize', 'combo'):
            self.assertEqual(gm.decide({'mode': mode})['owner'], 'optimizer')
        s = gm.decide(MANUAL, selection=GPT)
        self.assertEqual((s['scope'], s['owner'], s['selection']), ('manual', 'you', GPT))
        self.assertTrue(s['keepWarm'] and s['repairs'])
        self.assertIn('Keeping your model gpt-oss-20b running', s['reason'])
        s = gm.decide(MANUAL, selection=GPT, schedule={'name': 'nights'})
        self.assertEqual((s['scope'], s['owner'], s['keepWarm']), ('schedule', 'schedule', True))
        s = gm.decide(MANUAL, selection=GPT, pilot=True)
        self.assertEqual((s['scope'], s['keepWarm'], s['repairs']), ('autopilot', False, True))
        s = gm.decide(MANUAL, online=False, disabled=True, selection=GPT)
        self.assertEqual((s['scope'], s['keepWarm'], s['repairs']), ('stopped', False, False))
        for s in (gm.decide(DEMAND), gm.decide(MANUAL, selection=GPT)):
            self.assertIn(s['scope'], gm.SCOPES)

    def test_the_setting_off_keeps_today(self):
        off = {**MANUAL, gm.SETTING: {'enabled': False}}
        s = gm.decide(off, selection=GPT)
        self.assertEqual((s['scope'], s['keepWarm'], s['repairs']), ('manual', False, False))
        # The card already shows "Off" next to it (Review C N1): the text doesn't repeat it.
        self.assertEqual(s['reason'], gm.TEXT['off'])
        self.assertTrue(s['reason'].startswith('While the Manager is off, '), s['reason'])
        # Under the manager the setting changes nothing, except that Autopilot always makes the
        # manager step back: no model command under Autopilot, setting on or off (Review C).
        s = gm.decide({**DEMAND, gm.SETTING: {'enabled': False}})
        self.assertEqual(s['scope'], 'manager')
        s = gm.decide({**DEMAND, gm.SETTING: {'enabled': False}}, pilot=True)
        self.assertEqual((s['scope'], s['repairs']), ('autopilot', True))
        self.assertTrue(gm.holds(s, 'recovery') and gm.holds(s, 'voluntary'))
        self.assertTrue(gm.enabled({}))
        self.assertFalse(gm.enabled(off))

    def test_unreadable_launch_settings_allow_only_the_launch_agent_repair(self):
        s = gm.decide(MANUAL, selection=None)
        self.assertEqual((s['scope'], s['keepWarm'], s['repairs']), ('manual', False, True))
        self.assertEqual(s['reason'], gm.TEXT['unreadable'])

    def test_a_list_of_three_or_more_models_is_watched_in_its_own_words(self):
        """MULTIMODEL-KEEP-EARNING.md (Oct 2, JMe's 4 models): Darkbloom runs its own list.
        The Guardian keeps no model of it warm (the launch agent only), whether or not the
        launch settings name one, and says so instead of "can't be read"."""
        for selection in (None, GPT):
            s = gm.decide(MANUAL, selection=selection, many=4)
            self.assertEqual((s['scope'], s['owner']), ('manual', 'you'))
            self.assertEqual((s['keepWarm'], s['repairs'], s['many']), (False, True, 4))
            self.assertEqual(
                s['reason'],
                'Darkbloom runs your 4 models itself. BloomGauge watches and won’t change the '
                'list.',
            )
            self.assertTrue(gm.holds(s, 'recovery'))
            self.assertFalse(gm.holds(s, 'repair'))
        # The setting off, a stop, Autopilot and the Manager keep their own words.
        self.assertEqual(gm.decide({**MANUAL, gm.SETTING: {'enabled': False}}, many=4)['reason'],
                         gm.TEXT['off'])  # fmt: skip
        self.assertEqual(gm.decide(MANUAL, online=False, disabled=True, many=4)['scope'], 'stopped')
        self.assertEqual(gm.decide(MANUAL, pilot=True, many=4)['scope'], 'autopilot')
        self.assertEqual(gm.decide(DEMAND, many=4)['scope'], 'manager')
        # One model or a pair is a selection: kept running as before.
        self.assertTrue(gm.decide(MANUAL, selection=GPT, many=0)['keepWarm'])

    def test_autopilot_is_detected_by_its_daemon_state_fields(self):
        self.assertFalse(gm.autopilot({}))
        self.assertFalse(gm.autopilot(None))
        self.assertTrue(gm.autopilot({'autopilot': {'enabled': True, 'paused': True}}))
        off = {'autopilot': {'enabled': False}, 'autopilot_phase': 'active'}
        self.assertFalse(gm.autopilot(off))
        for phase in ('active', 'waiting', 'paused', 'transitioning', 'recovering'):
            self.assertTrue(gm.autopilot({'autopilot_phase': phase}), phase)
        for phase in ('off', 'OFF', '', None):
            self.assertFalse(gm.autopilot({'autopilot_phase': phase}), phase)
        self.assertTrue(gm.autopilot({'autopilot': True}))

    def test_automatic_control_steps_back_for_autopilot(self):
        s = gm.decide(DEMAND, pilot=True)
        self.assertEqual((s['scope'], s['owner'], s['repairs']), ('autopilot', 'autopilot', True))
        self.assertTrue(gm.holds(s, 'recovery') and gm.holds(s, 'voluntary'))
        self.assertFalse(gm.holds(s, 'repair'))

    def test_a_stop_is_the_user_s_whatever_the_mode(self):
        for settings in (MANUAL, DEMAND, {'mode': 'week'}):
            s = gm.decide(settings, online=False, disabled=True, selection=GPT)
            self.assertEqual(s['scope'], 'stopped', settings)
        # Running with its agent disabled is a finished drain, not a stop (manager.restore).
        self.assertEqual(scope_of(MANUAL, online=True, disabled=True), 'manual')
        # Enabled and gone: a failed relaunch or a crash (manager.unloaded, launchd).
        self.assertEqual(scope_of(MANUAL, online=False, disabled=False), 'manual')
        # launchctl couldn't tell: the last answer stands.
        self.assertEqual(scope_of(MANUAL, online=False, was_stopped=True), 'stopped')
        self.assertEqual(scope_of(MANUAL, online=False), 'manual')

    def test_bloomgauge_s_own_stop_counts_until_darkbloom_starts_again(self):
        stop = {
            **MANUAL,
            'providerRequests': [{'id': 'r1', 'action': 'provider-stop'}],
            'providerResult': {'id': 'r1', 'status': 'completed', 'at': 1000},
        }
        self.assertEqual(scope_of(stop, online=False, disabled=False, started=900), 'stopped')
        # A session started after it (`darkbloom start`): no longer BloomGauge's stop.
        self.assertEqual(scope_of(stop, online=False, disabled=False, started=1100), 'manual')
        # Whatever its result (Review A1): in progress, or 'failed' because its drain timed out.
        working = {**stop, 'providerResult': {'id': 'r1', 'status': 'working'}}
        self.assertEqual(scope_of(working, online=False, disabled=False), 'stopped')
        failed = {**stop, 'providerResult': {'id': 'r1', 'status': 'failed', 'at': 1000}}
        self.assertEqual(scope_of(failed, online=False, disabled=False, started=900), 'stopped')

    def test_a_stop_whose_drain_timed_out_is_a_stop(self):
        """Review A1: `darkbloom stop`, Darkbloom's Pause or BloomGauge's Stop drains first; a
        drain that times out leaves Darkbloom running with admission closed and its launch agent
        disabled. Unless BloomGauge's own command (or your On) closed it (`stuck` False), that
        is a stop: nothing restarts it, in any mode."""
        for settings in (MANUAL, DEMAND):
            s = gm.decide(settings, online=True, disabled=True, selection=GPT, stuck=True)
            self.assertEqual((s['scope'], s.get('stuck')), ('stopped', True), settings)
            self.assertIn('drain timed out', s['reason'])
            self.assertTrue(gm.holds(s, 'recovery'))
        # BloomGauge's own Stop whose drain timed out 'failed', launchctl unread: still a stop.
        stop = {
            **MANUAL,
            'providerRequests': [{'id': 'r1', 'action': 'provider-stop'}],
            'providerResult': {'id': 'r1', 'status': 'failed', 'at': 1000},
        }
        self.assertEqual(scope_of(stop, online=True, stuck=True, started=900), 'stopped')
        # Closed, but not a stop: the launch agent still enabled and no Stop of yours (a
        # `darkbloom switch` that failed). The manager says so and leaves it (manager.stuck).
        self.assertEqual(scope_of(MANUAL, online=True, disabled=False, stuck=True), 'manual')
        # BloomGauge's own drain (stuck False) stays its to repair.
        self.assertEqual(scope_of(MANUAL, online=True, disabled=True, stuck=False), 'manual')

    def test_holds(self):
        self.assertFalse(gm.holds('manager', 'voluntary'))
        self.assertFalse(gm.holds('manager', 'recovery'))
        for name in ('manual', 'schedule'):
            self.assertTrue(gm.holds(name, 'voluntary'))
            self.assertFalse(gm.holds(name, 'recovery'))
            self.assertFalse(gm.holds(name, 'repair'))
        for kind in ('voluntary', 'recovery', 'repair'):
            self.assertTrue(gm.holds('stopped', kind))
            self.assertTrue(gm.holds({'scope': 'stopped'}, kind))
        self.assertTrue(gm.holds('autopilot', 'recovery'))
        self.assertFalse(gm.holds('autopilot', 'repair'))
        off = gm.decide({**MANUAL, gm.SETTING: {'enabled': False}}, selection=GPT)
        self.assertTrue(gm.holds(off, 'recovery'))  # the Guardian is off: Manual repairs nothing
        self.assertFalse(gm.holds(None, 'recovery'))

    def test_scope_of_saved_settings_uses_the_latest_tick(self):
        saved = dict(gm._latest)
        self.addCleanup(lambda: (gm._latest.clear(), gm._latest.update(saved)))
        gm._latest.clear()
        self.assertEqual(gm.scope(copy.deepcopy(DEMAND))['scope'], 'manager')
        self.assertEqual(gm.scope(MANUAL)['scope'], 'manual')
        gm._latest.update(online=False, disabled=True, selection=GPT)
        self.assertEqual(gm.scope(MANUAL)['scope'], 'stopped')
        self.assertEqual(gm.scope(DEMAND)['scope'], 'stopped')
        self.assertEqual(gm.scope(MANUAL, online=True)['scope'], 'manual')

    def test_model_schedule_hook(self):
        self.addCleanup(gm.SCHEDULES.clear)
        gm.SCHEDULES.append(lambda s, now: {'name': 'nights'} if s.get('nights') else None)
        gm.SCHEDULES.append(Mock(side_effect=RuntimeError('broken hook')))
        self.assertIsNone(gm.scheduled(MANUAL, 0))
        self.assertEqual(gm.scheduled({**MANUAL, 'nights': True}, 0), {'name': 'nights'})


class AvailabilityTests(unittest.TestCase):
    """Darkbloom's own availability schedule (provider.toml [schedule]): off-hours are a stop."""

    def forms(self):
        yield ARRAY_FORM
        yield INLINE_FORM

    def test_both_toml_shapes_parse_the_same(self):
        expected = [
            (frozenset(range(5)), 22 * 3600, 8 * 3600),
            (frozenset({5}), 10 * 3600, 12 * 3600),
        ]
        for text in self.forms():
            self.assertEqual(gm.availability(text), expected)
            with patch.object(gm, 'tomllib', None):  # Python 3.9's reader
                self.assertEqual(gm.availability(text), expected)

    def test_always_available_unless_on_with_a_valid_window(self):
        for text in (
            '',
            '[backend]\nidle_timeout_mins = 60\n',
            ARRAY_FORM.replace('enabled = true', 'enabled = false'),
            '[schedule]\nenabled = true\n',
            "[schedule]\nenabled = true\n"
            "windows = [ { days = [ 'someday' ], start = '22:00', end = '08:00' } ]\n",
            "[schedule]\nenabled = true\n"
            "windows = [ { days = [ 'mon' ], start = '25:00', end = '08:00' } ]\n",
            '[schedule\nenabled = true = false\n',
        ):
            for reader in (gm.tomllib, None):
                with patch.object(gm, 'tomllib', reader):
                    self.assertIsNone(gm.availability(text), text)

    def test_windows_as_darkbloom_reads_them(self):
        windows = gm.availability(ARRAY_FORM)
        # Sep 28 2026 is a Monday.
        for at, expected in (
            (local(2026, 9, 28, 21, 59), False),
            (local(2026, 9, 28, 22, 0), True),
            (local(2026, 9, 29, 7, 59), True),
            (local(2026, 9, 29, 8, 0), False),
            (local(2026, 10, 3, 7, 0), True),  # Saturday morning: Friday's night window
            (local(2026, 10, 3, 11, 0), True),
            (local(2026, 10, 4, 7, 0), False),  # Sunday: Saturday has no night window
        ):
            self.assertEqual(gm.available(windows, at), expected, datetime.fromtimestamp(at))
        opens = gm.next_window(windows, local(2026, 9, 29, 9, 0))
        self.assertEqual(opens, local(2026, 9, 29, 22, 0))
        text = 'Mon,Tue,Wed,Thu,Fri 22:00-08:00 | Sat 10:00-12:00'
        self.assertEqual(gm.describe_windows(windows), text)

    def test_off_hours_are_a_stop_in_every_mode(self):
        off = {'until': local(2026, 9, 29, 22, 0), 'windows': 'Mon 22:00-08:00'}
        for settings in (MANUAL, DEMAND):
            s = gm.decide(settings, selection=GPT, off=off)
            self.assertEqual(s['scope'], 'stopped')
            self.assertIn('schedule (Mon 22:00-08:00) has this Mac off until', s['reason'])


class HoldTests(unittest.TestCase):
    """Never fight Darkbloom: what holds a restart of the owner's model (Guardian.hold)."""

    def guardian(self, **o):
        h = History(':memory:')
        self.addCleanup(h.close)
        optimizer = SimpleNamespace(h=h, lock=threading.RLock(), raw={}, **o)
        return gm.Guardian(optimizer)

    def test_a_reload_is_never_held(self):
        g = self.guardian(network_health=SimpleNamespace(outage=Mock(return_value={'x': 1})))
        self.assertIsNone(g.hold({}, 'watchdog', GPT, True, {}, 1000))

    def test_outage_verification_update_and_budget(self):
        outage = {'since': 900, 'scope': 'network', 'key': None, 'dropPct': 62.0, 'detail': 'x'}
        health = SimpleNamespace(
            outage=lambda now, model=None: outage, signal=lambda now, model=None: 'warm'
        )
        g = self.guardian(network_health=health)
        held = g.hold({}, 'watchdog', GPT, False, {}, 1000)
        self.assertIn('Not restarting: nothing to fix on this Mac', held)
        g = self.guardian()
        pending = {'path': 'none', 'reason': 'app_attest_qualification_required'}
        verifying = {
            'started_at': 1000,
            'trust': {'status': 'online', 'trust_level': 'self_signed', 'authorization': pending},
        }
        held = g.hold({}, 'stall', GPT, False, verifying, 1000 + 600)
        self.assertIn('still verifying this session', held)
        later = 1000 + gm.VERIFY_GRACE_SECONDS
        self.assertIsNone(g.hold({}, 'stall', GPT, False, verifying, later))
        g.watch_version({'version': '0.9.10'}, 1000)
        self.assertIsNone(g.hold({}, 'watchdog', GPT, False, {}, 1100))
        g.watch_version({'version': '0.9.11'}, 1200)
        self.assertIn('Darkbloom updated itself', g.hold({}, 'watchdog', GPT, False, {}, 1300))
        self.assertIsNone(g.hold({}, 'watchdog', GPT, False, {}, 1200 + gm.UPDATE_HOLD_SECONDS))
        # The shared restart budget (guardian/budget's Optimizer.guardian_check), when merged.
        check = Mock(return_value='3 restarts in the last hour.')
        g = self.guardian(guardian_check=check)
        self.assertEqual(g.hold({}, 'stall', GPT, False, {}, 1000), '3 restarts in the last hour.')
        # BK Main, Sep 29 (G4's original rule): a stall restart counts against the one budget's
        # caps with no pass for a down Mac; a dark or stopped Mac's repair keeps that pass.
        self.assertEqual(check.call_args.kwargs['down'], False)
        self.assertEqual(check.call_args.kwargs['action'], 'restart')
        g.hold({}, 'watchdog', GPT, False, {}, 1000)
        self.assertEqual(check.call_args.kwargs['down'], True)
        g.hold({}, 'stopped', GPT, False, {}, 1000)
        self.assertEqual((check.call_args.kwargs['down'], check.call_args.kwargs['action']),
                         (True, 'start'))  # fmt: skip
        check.side_effect = RuntimeError('broken')
        self.assertIsNone(g.hold({}, 'watchdog', GPT, False, {}, 1000))  # permissive

    def test_a_relaunch_of_the_new_version_holds_again(self):
        """Darkbloom's watchdog relaunched the new version after its first start failed: the
        600-s stabilization starts over, so the update hold runs from that start too."""
        g = self.guardian()
        g.watch_version({'version': '0.9.10', 'started_at': 100}, 1000)
        g.watch_version({'version': '0.9.11', 'started_at': 1200}, 1200)
        g.watch_version({'version': '0.9.11', 'started_at': 1500}, 1510)  # relaunched
        held = g.hold({}, 'watchdog', GPT, False, {}, 1200 + gm.UPDATE_HOLD_SECONDS + 60)
        self.assertIn('Darkbloom updated itself', held)
        self.assertIsNone(g.hold({}, 'watchdog', GPT, False, {}, 1500 + gm.UPDATE_HOLD_SECONDS))
        # A later restart of that version is not an update.
        g.watch_version({'version': '0.9.11', 'started_at': 9000}, 9010)
        self.assertIsNone(g.hold({}, 'watchdog', GPT, False, {}, 9020))

    def test_darkbloom_updating_itself_holds_every_restart_with_one_line(self):
        """B19: the keep-warm's restart or start waits while the restart budget says Darkbloom
        is updating itself (until its watchdog promotes the new version, not 10 min after the
        version changed), with the budget's one status line. Its reload waits in the manager's
        dispatch; without the budget the version change below still holds."""
        text = 'Darkbloom is updating itself; BloomGauge waits until it’s done.'
        updating = Mock(return_value=text)
        g = self.guardian(darkbloom_updating=updating)
        self.assertEqual(g.hold({}, 'watchdog', GPT, False, {}, 1000), text)
        self.assertEqual(g.hold({}, 'stopped', GPT, False, {}, 1000), text)
        self.assertEqual(updating.call_args.args, (1000,))
        updating.return_value = None
        self.assertIsNone(g.hold({}, 'watchdog', GPT, False, {}, 1000))

    def test_starting_a_provider_left_stopped_does_not_wait_for_an_outage(self):
        """Review A2: a stopped process can't reconnect when a Darkbloom outage ends, so the
        start BloomGauge owes isn't held for one (a restart of a running provider is)."""
        outage = {'since': 900, 'scope': 'network', 'key': None, 'dropPct': 62.0, 'detail': 'x'}
        health = SimpleNamespace(
            outage=lambda now, model=None: outage, signal=lambda now, model=None: 'warm'
        )
        g = self.guardian(network_health=health)
        self.assertIn('Not restarting', g.hold({}, 'watchdog', GPT, False, {}, 1000))
        self.assertIsNone(g.hold({}, 'stopped', GPT, False, {}, 1000))


class ViewTests(unittest.TestCase):
    def test_before_the_first_tick_a_manual_mac_never_reads_the_manager_sentence(self):
        h = History(':memory:')
        self.addCleanup(h.close)

        def view(mode, **state):
            optimizer = SimpleNamespace(
                h=h,
                lock=threading.RLock(),
                raw={},
                state={'mode': mode, **state},
                manager=SimpleNamespace(dark_text=None),
            )
            return gm.Guardian(optimizer).view(1000)

        manual = view('observe')
        self.assertEqual((manual['scope'], manual['detail']), ('manual', gm.EXPLAIN))
        managed = view('demand')
        self.assertEqual((managed['scope'], managed['detail']), ('manager', gm.TEXT['manager']))
        off = view('observe', keepEarning={'enabled': False})
        self.assertEqual(off['detail'], gm.TEXT['off'])


class UpdateNoticeTests(unittest.TestCase):
    """Andrew, Sep 29: one Mac notification (never the phone) after the update for a Mac with
    the Manager off, pointing to the What's new card; once per install, not for new ones."""

    NOW = 1_790_000_000

    def setUp(self):
        from alerts import Alerts
        from notify_settings import NotificationSettings

        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.push = Mock()
        self.settings = NotificationSettings(self.h)
        self.alerts = Alerts(self.h, self.settings, self.push, clock=lambda: self.NOW)
        self.alerts.relay.update(polledAt=self.NOW, permission='granted')
        self.status = {'schema': 1, 'available': True, 'returning': True, 'seen': []}
        self.notes = SimpleNamespace(status=lambda: copy.deepcopy(self.status))

    def guardian(self, scope='manual', **state):
        optimizer = SimpleNamespace(
            h=self.h, lock=threading.RLock(), raw={}, state={'mode': 'observe', **state}
        )
        g = gm.Guardian(optimizer)
        g.current = {'scope': scope, 'at': self.NOW}
        return g

    def items(self, now=None):
        return self.alerts.poll('acct', 'granted', now or self.NOW)['items']

    def test_the_note_is_the_what_s_changed_card(self):
        import pathlib

        card = pathlib.Path(__file__).resolve().parent.parent / 'lib' / 'whats-changed.ts'
        if not card.exists():  # release_check.py runs a copy of native/ only
            self.skipTest('web sources are not in this copy')
        # The beta 47-48 card's id: beta 52's card shows its sections to a Mac that never
        # closed it, so the notice still points somewhere that explains Keep this Mac earning.
        self.assertIn("earlierChangedId = '%s'" % gm.NOTICE_NOTE, card.read_text())

    def test_an_updated_manual_mac_gets_one_mac_notification(self):
        g = self.guardian()
        self.assertEqual(g.update_notice(self.NOW, self.alerts, self.notes, 'acct'), 'sent')
        [item] = self.items()
        self.assertEqual((item['title'], item['screen']), (gm.NOTICE_TITLE, 'now'))
        self.assertIn('What’s new in Control → Now', item['body'])
        self.push.enqueue_notice.assert_not_called()  # never the phone
        # Once per install: again, or after a relaunch, nothing more is queued.
        self.assertEqual(g.update_notice(self.NOW + 5, self.alerts, self.notes, 'acct'), 'sent')
        again = self.guardian()
        self.assertEqual(again.update_notice(self.NOW + 60, self.alerts, self.notes, 'acct'), 'sent')
        self.assertEqual(len(self.items(self.NOW + 60)), 1)

    def test_it_waits_for_manual_mode_quiet_hours_and_the_relay(self):
        g = self.guardian(scope='manager')
        self.assertIsNone(g.update_notice(self.NOW, self.alerts, self.notes, 'acct'))
        g.current = {'scope': 'manual', 'at': self.NOW}
        hhmm = lambda t: datetime.fromtimestamp(t).strftime('%H:%M')
        self.settings.save({'quietHours': {'enabled': True, 'start': hhmm(self.NOW - 3600),
                                           'end': hhmm(self.NOW + 3600)}})  # fmt: skip
        self.assertIsNone(g.update_notice(self.NOW, self.alerts, self.notes, 'acct'))
        self.settings.save({'quietHours': {'enabled': False}})
        self.alerts.relay['polledAt'] = self.NOW - 600  # the Swift relay isn't polling
        self.assertIsNone(g.update_notice(self.NOW, self.alerts, self.notes, 'acct'))
        self.assertEqual(self.items(), [])
        self.alerts.relay['polledAt'] = self.NOW
        self.assertEqual(g.update_notice(self.NOW, self.alerts, self.notes, 'acct'), 'sent')

    def test_quiet_hours_off_it_goes_at_any_hour_on_they_hold_it(self):
        """Andrew, Sep 30: quiet hours are off by default. The settings never changed send it at
        once at 3 AM; quiet hours the owner turned on hold it until they turn them off."""
        night = datetime.fromtimestamp(self.NOW).replace(hour=3, minute=0).timestamp()
        self.alerts.clock = lambda: night
        self.alerts.relay['polledAt'] = night
        g = self.guardian()
        self.assertEqual(g.update_notice(night, self.alerts, self.notes, 'acct'), 'sent')
        self.assertEqual(len(self.items(night)), 1)  # 3 AM, settings never changed
        self.h.db.execute('DELETE FROM cache WHERE key=?', (gm.NOTICE_KEY,))
        self.h.db.execute('DELETE FROM native_notifications')
        self.settings.save({'quietHours': {'enabled': True, 'start': '22:00', 'end': '07:00'}})
        g = self.guardian()
        self.assertIsNone(g.update_notice(night, self.alerts, self.notes, 'acct'))  # held
        self.settings.save({'quietHours': {'enabled': False}})
        self.assertEqual(g.update_notice(night, self.alerts, self.notes, 'acct'), 'sent')

    def test_never_for_a_new_install_a_closed_card_or_the_setting_off(self):
        cases = (
            ({'returning': False}, {}, 'a new install'),
            ({'seen': [gm.NOTICE_NOTE]}, {}, 'the card was closed'),
            ({}, {gm.SETTING: {'enabled': False}}, 'Keep this Mac earning is off'),
        )
        for status, state, why in cases:
            with self.subTest(why=why):
                self.h.db.execute('DELETE FROM cache WHERE key=?', (gm.NOTICE_KEY,))
                self.status = {'schema': 1, 'available': True, 'returning': True, 'seen': []}
                self.status.update(status)
                g = self.guardian(**state)
                self.assertEqual(g.update_notice(self.NOW, self.alerts, self.notes, 'acct'), why)
                self.status = {'schema': 1, 'available': True, 'returning': True, 'seen': []}
                self.assertEqual(self.guardian().update_notice(
                    self.NOW, self.alerts, self.notes, 'acct'), why)  # fmt: skip
        self.assertEqual(self.items(), [])
        # A week after the first run of this version it is old news.
        self.h.db.execute('DELETE FROM cache WHERE key=?', (gm.NOTICE_KEY,))
        g = self.guardian(scope='manager')
        self.assertIsNone(g.update_notice(self.NOW, self.alerts, self.notes, 'acct'))
        g.current = {'scope': 'manual', 'at': self.NOW}
        later = self.NOW + gm.NOTICE_DAYS * DAY + 1
        self.assertEqual(g.update_notice(later, self.alerts, self.notes, 'acct'), 'old news')


class LadderScopeTests(unittest.TestCase):
    """StallControl in the Guardian's scope: Manual mode, the owner's model, never another."""

    setUp = ladder.ControlTests.setUp
    tearDown = ladder.ControlTests.tearDown
    control = ladder.ControlTests.control
    scope = {'scope': 'manual', 'owner': 'you', 'selection': 'a'}

    def test_manual_mode_runs_the_ladder_only_in_the_guardian_s_scope(self):
        c = self.control()
        self.assertFalse(c.tick(ladder.T0 + 300, MANUAL, self.live, self.raw, 'a', [], {}))
        self.assertEqual(c.snapshot(ladder.T0 + 300)['status'], 'inactive')
        c.tick(ladder.T0 + 300, MANUAL, self.live, self.raw, 'a', [], {}, scope=self.scope)
        status = c.snapshot(ladder.T0 + 300)
        self.assertEqual((status['step'], status['keepsModel']), ('probe', True))

    def test_a_restart_goes_through_the_manager_s_restore(self):
        self.o.manager = SimpleNamespace(dispatch=Mock(return_value=True))
        c = self.control()
        self.store.event('acct', 'mac', ladder.T0 + 300, 'stall-probe', 'a', 'probe')
        at = ladder.T0 + 480
        self.assertTrue(c.tick(at, MANUAL, self.live, self.raw, 'a', [], {}, scope=self.scope))
        self.o.dispatch_stall_restart.assert_not_called()
        args = self.o.manager.dispatch.call_args.args
        self.assertEqual((args[1], args[2], args[6]), ('a', 'stall', 'a'))
        self.assertIn('No work reached a in', args[7])

    def test_it_never_escapes_to_another_model(self):
        c = self.control()
        for at, step in ((ladder.T0 + 300, 'probe'), (ladder.T0 + 480, 'restart')):
            self.store.event('acct', 'mac', at, 'stall-' + step, 'a', step)
        c.tick(ladder.T0 + 1100, MANUAL, self.live, self.raw, 'a', [], {}, scope=self.scope)
        status = c.snapshot(ladder.T0 + 1100)
        self.assertEqual(status['step'], 'hold')
        self.assertIn('Keeping this model; BloomGauge has stopped trying', status['reason'])


class OldLoadErrorTests(unittest.TestCase):
    """B21 (8a25ee9): a load error older than the model's last load in this session is not a
    failed load here either. A pair serves (a runs work) while b, which loaded after an
    earlier refusal, sits idle-unloaded: ready, so the stall ladder runs, not the restore."""

    def keep(self, loaded_since_error):
        now = 5000.0
        mc = Mock(loaded_since_error=Mock(return_value=loaded_since_error), scope=None)
        o = SimpleNamespace(
            home='/nonexistent',
            warmup_worker=None,
            lock=threading.Lock(),
            state={},
            manager=mc,
            stall=Mock(),
            detail='',
            save=Mock(),
        )
        g = gm.Guardian.__new__(gm.Guardian)
        g.o = o
        g.journal = Mock()
        raw = {
            'advertised_models': ['a', 'b'],
            'warm_models': ['a'],
            'inference_active': True,
            'started_at': 1000.0,
            'written_at': now,
            'trust': {'status': 'online'},
            'last_model_load_error': {'model': 'b', 'message': 'refused', 'at': 1148.0},
        }
        live = {'account': 'acct', 'device': 'mac'}
        pair = manager.selection_key(['a', 'b'])
        s = {'scope': 'manual', 'owner': 'you', 'selection': pair, 'keepWarm': True}
        with patch('guardian_modes.same_selection', return_value=True):
            g.keep(now, {'manager': {}}, live, raw, s, True, [], {})
        return mc, o

    def test_an_old_error_is_ready_and_a_fresh_one_goes_to_the_restore(self):
        mc, o = self.keep(loaded_since_error=True)
        mc.tick.assert_not_called()
        o.stall.tick.assert_called_once()
        mc, o = self.keep(loaded_since_error=False)
        mc.tick.assert_called_once()
        o.stall.tick.assert_not_called()


class ManualModeTests(unittest.TestCase):
    """The fake Darkbloom with BloomGauge in Manual (observe) mode, Keep this Mac earning on."""

    def mac(self, **spec):
        network = spec.pop('demand', None)
        mac = user_mac(**spec)
        self.addCleanup(mac.stop)
        if network:
            demand_for(mac, network)
        mac.launch()
        quiet_stall(mac.app)
        mac.run(120)
        return mac

    def test_an_idle_unloaded_hand_pick_is_loaded_again(self):
        # Sep 28 22:25: gpt-oss picked by hand; Darkbloom unloaded it after an idle hour.
        mac = self.mac()
        self.assertIsNone(mac.ui_select(GPT))
        mac.run(900)
        self.assertEqual(mac.app.state['mode'], 'observe')
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        starts = len(mac.darkbloom.starts)
        mac.darkbloom.traffic_seconds = None  # no work: unloaded after 60 idle minutes
        mac.run(75 * 60)
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        self.assertEqual(len(mac.darkbloom.starts), starts)  # a local reload, no restart
        self.assertEqual(mac.app.state['mode'], 'observe')  # automatic control stays off
        [why] = details(mac, 'guardian')
        self.assertIn('your model GPT-OSS 20B (Manual): Darkbloom unloaded GPT-OSS 20B', why)
        self.assertTrue(any('Loaded GPT-OSS 20B again' in d for d in details(mac, 'manager')))  # b57 names
        view = mac.control_view()['keepEarning']
        seen = (view['scope'], view['selection'], view['last']['action'])
        self.assertEqual(seen, ('manual', GPT, 'reload'))
        self.assertEqual(mac.errors, [])

    def test_a_hand_pick_that_never_served_is_reloaded_within_a_minute_of_its_unload(self):
        # Sep 29 08:03 in Manual: loaded, no request in 60 minutes, idle-unloaded. Ready in this
        # session, so it rests: reloaded at once, not after the watchdog's ~14 minutes.
        mac = self.mac()
        mac.darkbloom.traffic_seconds = None
        self.assertIsNone(mac.ui_select(GPT))
        mac.run(900)
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        # (the pick is a live switch: the session is the old one, so its counters are not zero)
        mac.run(75 * 60)
        unloaded = [at for at, model in mac.darkbloom.unloads if model == GPT]
        self.assertTrue(unloaded)
        loads = [at for at, model in mac.darkbloom.local_loads if at >= unloaded[0]]
        self.assertTrue(loads)
        self.assertLessEqual(loads[0] - unloaded[0], 60)
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        self.assertEqual(mac.errors, [])

    def test_a_drained_provider_is_restored_on_the_owner_s_model_never_the_manager_s(self):
        mac = self.mac(models=[GPT])
        with mac.app.lock:  # left over from the manager: a home, a pin and a failed switch
            mac.app.state['manager'] = {
                'home': manager.pin(GEMMA, mac.clock.now - DAY),
                'lastGood': {'model': GEMMA, 'at': mac.clock.now - DAY},
                'recovery': {'failedTarget': GPT, 'previous': GEMMA, 'at': mac.clock.now - DAY},
            }
        mac.run(300)
        self.assertTrue(mac.serving())
        own_drained(mac)
        mac.run(120)
        self.assertFalse(mac.serving())
        self.assertTrue(mac.run(1800, until=mac.serving), mac.app.detail)
        self.assertEqual(len(mac.darkbloom.starts), 1)
        self.assertEqual(mac.darkbloom.starts[0][1].count('--model'), 1)
        self.assertIn(GPT, mac.darkbloom.starts[0][1])
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        self.assertFalse(mac.darkbloom.disabled)
        restored = details(mac, 'recovered')[-1]
        self.assertIn('Watchdog restored GPT-OSS 20B', restored)
        self.assertIn('Your model choice is unchanged.', restored)
        self.assertNotIn('Automatic control continues', restored)
        self.assertEqual(mac.app.state['mode'], 'observe')
        self.assertEqual(mac.errors, [])

    def test_a_session_locked_out_of_paid_work_is_probed_then_restarted(self):
        # Sep 29 06:55-08:41: online, base reward, no job for 1.5 h while gpt-oss had demand.
        mac = self.mac(models=[GPT], refused_sessions=1, demand=GPT)
        restarted = lambda: bool(mac.events(('stall-restart',))) and mac.darkbloom.proc.requests > 0
        self.assertTrue(mac.run(2 * 3600, until=restarted), mac.app.stall.snapshot(mac.clock.now))
        probe, restart = mac.events(('stall-probe',)), mac.events(('stall-restart',))
        self.assertEqual((len(probe), len(restart)), (1, 1))
        self.assertLess(probe[0][0], restart[0][0])
        self.assertIn('no work since it started', probe[0][3])
        self.assertEqual(len(mac.darkbloom.starts), 1)  # one restart, on the same model
        self.assertEqual([a for a in mac.darkbloom.starts[0][1] if a == GPT], [GPT])
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        self.assertEqual(mac.app.state['mode'], 'observe')
        actions = details(mac, 'guardian')
        probe = '(Manual): This session has had no work'
        self.assertTrue(any(probe in d for d in actions), actions)
        self.assertTrue(any('(Manual): No work reached GPT-OSS 20B' in d for d in actions), actions)
        # Work flows again: no second restart (H1: at most 3 a day, an hour apart).
        mac.run(3600)
        self.assertEqual(len(mac.events(('stall-restart',))), 1)
        self.assertEqual(len(mac.darkbloom.starts), 1)
        self.assertEqual(mac.errors, [])

    def test_a_user_stop_is_left_alone_and_logged_as_paused(self):
        mac = self.mac(models=[GPT])
        mac.run(300)
        stopped_at = mac.clock.now
        mac.darkbloom.run([str(mac.darkbloom.bin), 'stop'])  # disables the launch agent
        mac.darkbloom.unloaded = True
        mac.run(3600)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(mac.darkbloom.bootstraps, [])
        self.assertFalse(mac.darkbloom.running())
        [stop] = mac.events(('user-stop',))
        self.assertLess(abs(stop[0] - stopped_at), 30)  # at its last state write
        self.assertIn('BloomGauge leaves it stopped', stop[3])
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'stopped')
        # Your own Stop is not a pause on purpose (guardian_pause.py): no `paused`.
        self.assertIsNone(mac.control_view()['keepEarning']['paused'])
        mac.launch()  # BloomGauge reopens while it stays stopped: nothing new
        quiet_stall(mac.app)
        mac.run(600)
        self.assertEqual(len(mac.events(('user-stop',))), 1)
        # The user starts it again.
        mac.darkbloom.disabled = mac.darkbloom.unloaded = False
        mac.darkbloom.spawn()
        mac.run(300)
        [resume] = mac.events(('user-resume',))
        self.assertIn('Darkbloom is running again', resume[3])
        self.assertEqual(mac.errors, [])

    def test_bloomgauge_s_own_stop_stays_stopped(self):
        mac = self.mac(models=[GPT])
        mac.run(300)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        mac.darkbloom.unloaded = True
        mac.run(3600)
        self.assertEqual((mac.darkbloom.starts, mac.darkbloom.bootstraps), ([], []))
        self.assertEqual(len(mac.events(('user-stop',))), 1)

    def test_a_relaunch_that_left_the_agent_unloaded_is_repaired(self):
        mac = self.mac(models=[GPT])
        mac.run(300)
        mac.darkbloom.failed_restart()
        mac.run(900)
        self.assertEqual(len(mac.darkbloom.bootstraps), 1)
        self.assertTrue(mac.serving(), mac.app.detail)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(mac.events(('user-stop',)), [])
        self.assertTrue(any('(Manual)' in d for d in details(mac, 'guardian')))

    def test_a_scheduled_model_is_kept_running_like_a_pick(self):
        # B8 (model schedules) plugs in through SCHEDULES; its model is the owner's choice.
        self.addCleanup(gm.SCHEDULES.clear)
        gm.SCHEDULES.append(lambda settings, now: {'name': 'nights'})
        mac = self.mac(models=[GPT])
        mac.run(300)
        mac.darkbloom.traffic_seconds = None
        mac.run(75 * 60)
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        self.assertEqual(mac.darkbloom.starts, [])
        [why] = details(mac, 'guardian')
        self.assertIn('the scheduled model GPT-OSS 20B (Schedule)', why)  # display names (b57)
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'schedule')

    def test_a_list_of_three_models_is_never_replaced(self):
        # provider.toml lists three models (Darkbloom's app, the start picker): a restart with
        # --model would replace that list, so the Guardian only watches and says so plainly.
        mac = self.mac(models=[GEMMA, QWEN, GPT], plist_models=[GEMMA])
        self.assertEqual(len(mac.raw()['advertised_models']), 3)
        own_drained(mac)
        mac.run(3600)
        self.assertEqual(mac.darkbloom.starts, [])
        # Drained: nothing loaded, and the card says so (base reward only while one is loaded).
        self.assertEqual(mac.raw()['warm_models'], [])
        self.assertEqual(mac.app.detail, gm.TEXT['many'] % 3 + gm.NOT_LOADED)
        self.assert_calm(mac, 3, gm.NOT_LOADED)
        self.assertEqual(mac.errors, [])

    def assert_calm(self, mac, count, more=''):
        """The card: the list in plain words, On, nothing to fix (MULTIMODEL-KEEP-EARNING.md)."""
        view = mac.control_view()['keepEarning']
        self.assertEqual(view['detail'], gm.TEXT['many'] % count + more)
        self.assertEqual(
            view['detail'],
            'Darkbloom runs your %d models itself. BloomGauge watches and won’t change the '
            'list.' % count + more,
        )
        self.assertIsNone(view['attention'])  # the card says "On", not "Working on it"
        seen = (view['scope'], view['enabled'], view['keepWarm'])
        self.assertEqual(seen, ('manual', True, False))

    def test_three_or_more_model_picks_in_the_launch_agent_read_as_a_list(self):
        # The start picker's --model picks (4 in the launch agent, the model controls' reading
        # fails): its own words, not "launch settings can't be read".
        four = [GEMMA, QWEN, GPT, QWEN38]
        mac = self.mac(models=four, enabled=False, memory_gb=256, chip='Apple M5 Ultra')
        self.assertEqual(len(mac.raw()['advertised_models']), 4)
        mac.run(1800)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(mac.app.guardian.current['reason'], gm.TEXT['many'] % 4)
        self.assert_calm(mac, 4)
        self.assertEqual(mac.errors, [])

    def test_a_list_darkbloom_advertises_before_it_follows_its_settings_is_not_called_a_list(self):
        # provider.toml and the launch agent name one model, but Darkbloom still serves the four
        # it was started with (e.g. just after Autopilot is turned off): keep() waits as before,
        # and says the two disagree. A single-model Mac is never told "your 4 models" (BK Guardian).
        four = [GEMMA, QWEN, GPT, QWEN38]
        mac = self.mac(models=four, memory_gb=256, chip='Apple M5 Ultra')
        db = mac.darkbloom
        table = db.read_config()
        table['backend']['enabled_models'] = [GEMMA]
        db.write_config(table)
        db.write_plist(['--coordinator-url', COORDINATOR, '--model', GEMMA,
                        '--local-endpoint', '--port', '8000', '--bind', '127.0.0.1'])  # fmt: skip
        mac.run(900)
        self.assertEqual(len(mac.raw()['advertised_models']), 4)
        self.assertEqual(db.starts, [])
        self.assertIn('while its launch settings name', mac.app.detail)
        self.assertNotIn('models itself', mac.app.detail)
        self.assertNotIn('models itself', mac.control_view()['keepEarning']['detail'] or '')
        self.assertEqual(mac.errors, [])

    def test_an_empty_list_is_every_downloaded_model(self):
        # `enabled_models = []`: Darkbloom serves every downloaded model (Darkbloom.swift:
        # 160-161), whatever the launch agent's one --model says: a list of three (b51).
        mac = self.mac(models=[], plist_models=[GEMMA], downloaded=(GEMMA, QWEN, GPT))
        self.assertEqual(len(mac.raw()['advertised_models']), 3)
        own_drained(mac)
        mac.run(3600)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assert_calm(mac, 3, gm.NOT_LOADED)
        self.assertEqual(mac.errors, [])

    def test_a_list_with_models_still_downloading_is_never_replaced(self):
        # Three listed, two downloaded: Darkbloom serves the pair (Darkbloom.swift:157-164) and
        # fetches the third. The card names the two it runs; a restore would replace the list
        # (dropping the one still downloading), so it counts as written: nothing is sent (b51).
        mac = self.mac(
            models=[GEMMA, QWEN, GPT], plist_models=[GEMMA, QWEN], downloaded=(GEMMA, QWEN)
        )
        self.assertEqual(sorted(mac.raw()['advertised_models']), sorted([GEMMA, QWEN]))
        toml = mac.darkbloom.config_path().read_bytes()
        own_drained(mac)
        mac.run(3600)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(mac.darkbloom.config_path().read_bytes(), toml)
        view = mac.control_view()['keepEarning']
        self.assertEqual(view['detail'], gm.TEXT['many'] % 2 + gm.NOT_LOADED)
        self.assertIsNone(view['attention'])
        # The card matches keep()'s hold: no model of the list is kept warm (B52).
        self.assertEqual((view['scope'], view['enabled'], view['keepWarm']), ('manual', True, False))
        self.assertEqual(mac.errors, [])

    def test_four_listed_two_downloaded_card_shows_no_keep_warm(self):
        # Four listed, two downloaded (Darkbloom fetches the others): keep() holds the list as
        # written, and the card says the Guardian keeps nothing warm (B52).
        four = [GEMMA, QWEN, GPT, QWEN38]
        mac = self.mac(models=four, plist_models=[GEMMA, QWEN], downloaded=(GEMMA, QWEN))
        toml = mac.darkbloom.config_path().read_bytes()
        mac.run(1800)
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(mac.darkbloom.config_path().read_bytes(), toml)
        view = mac.control_view()['keepEarning']
        self.assertEqual(view['detail'].split('.')[0], (gm.TEXT['many'] % 2).split('.')[0])
        self.assertEqual((view['scope'], view['enabled'], view['keepWarm']), ('manual', True, False))
        self.assertEqual(mac.errors, [])

    def test_autopilot_gets_no_model_command_only_the_launch_agent_repair(self):
        mac = self.mac(models=[GPT])
        enroll(mac)
        mac.run(300)
        mac.darkbloom.traffic_seconds = None
        mac.run(2 * 3600)  # the model is unloaded (by Darkbloom or Autopilot)
        self.assertEqual(mac.raw()['warm_models'], [])
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(details(mac, 'guardian'), [])
        self.assertIn('Darkbloom Autopilot manages which models are loaded', mac.app.detail)
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'autopilot')
        mac.darkbloom.failed_restart()
        mac.run(900)
        self.assertEqual(len(mac.darkbloom.bootstraps), 1)
        self.assertTrue(mac.darkbloom.running())
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(mac.errors, [])

    def test_the_manager_steps_back_for_autopilot(self):
        mac = self.mac(models=[GEMMA])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(1200, until=mac.holding))
        enroll(mac)
        starts = len(mac.darkbloom.starts)
        mac.darkbloom.traffic_seconds = None
        mac.run(2 * 3600)
        self.assertEqual(mac.raw()['warm_models'], [])  # the manager would have reloaded it
        self.assertEqual(len(mac.darkbloom.starts), starts)
        self.assertEqual(mac.app.state['mode'], 'demand')  # automatic control stays on
        self.assertIn('Darkbloom Autopilot manages which models are loaded', mac.app.detail)

    def test_the_manager_steps_back_for_autopilot_with_the_setting_off_too(self):
        """Review C: "no model commands under Autopilot" held only while Keep this Mac earning
        was on; with it off the manager kept reloading and switching under Autopilot."""
        mac = self.mac(models=[GEMMA])
        keep_earning(mac, False)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(1200, until=mac.holding))
        enroll(mac)
        starts, loads = len(mac.darkbloom.starts), len(mac.darkbloom.local_loads)
        mac.darkbloom.traffic_seconds = None
        mac.run(2 * 3600)
        self.assertEqual(mac.raw()['warm_models'], [])  # Autopilot's to reload, not ours
        self.assertEqual(len(mac.darkbloom.starts), starts)
        self.assertEqual(len(mac.darkbloom.local_loads), loads)
        self.assertEqual(mac.app.state['mode'], 'demand')
        self.assertIn('Darkbloom Autopilot manages which models are loaded', mac.app.detail)
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'autopilot')
        # The launch agent is still loaded again after a failed relaunch (not a model command).
        mac.darkbloom.failed_restart()
        mac.run(900)
        self.assertEqual(len(mac.darkbloom.bootstraps), 1)
        self.assertEqual(len(mac.darkbloom.starts), starts)

    def test_off_hours_of_darkbloom_s_schedule_are_a_stop(self):
        for manager_on in (False, True):
            with self.subTest(manager_on=manager_on):
                mac = self.mac(models=[GEMMA])
                if manager_on:
                    self.assertIsNone(mac.ui_on())
                    self.assertTrue(mac.run(1200, until=mac.holding))
                today = datetime.fromtimestamp(mac.clock.now).weekday()
                path = mac.darkbloom.config_path()
                path.write_text(
                    path.read_text()
                    + "\n[schedule]\nenabled = true\n\n[[schedule.windows]]\ndays = ['%s']\n"
                    "start = '00:00'\nend = '01:00'\n" % gm.DAY_NAMES[(today + 3) % 7].lower()
                )
                starts = len(mac.darkbloom.starts)
                drained(mac, disabled=False)  # outside a window Darkbloom runs drained
                mac.run(3600)
                self.assertEqual(len(mac.darkbloom.starts), starts)
                [stop] = mac.events(('user-stop',))
                self.assertIn('availability schedule', stop[3])
                self.assertEqual(mac.control_view()['keepEarning']['scope'], 'stopped')

    def test_with_the_setting_off_manual_mode_is_as_before(self):
        mac = self.mac(models=[GPT])
        view = keep_earning(mac, False)['keepEarning']
        self.assertEqual((view['enabled'], view['scope']), (False, 'manual'))
        self.assertIn('turned off from the Mac', details(mac, 'guardian')[-1])
        mac.darkbloom.traffic_seconds = None
        mac.run(2 * 3600)
        self.assertEqual(mac.raw()['warm_models'], [])
        self.assertEqual(mac.darkbloom.starts, [])
        self.assertEqual(len(details(mac, 'guardian')), 1)  # only the change of setting
        drained(mac)
        mac.run(1800)
        self.assertEqual(mac.darkbloom.starts, [])

    def test_the_setting_keeps_its_receipts(self):
        mac = self.mac(models=[GPT])
        body = {'action': 'keep-earning', 'requestId': str(uuid.uuid4()), 'enabled': False}
        first = mac.app.automatic_control.action(dict(body), 'phone')['keepEarning']
        again = mac.app.automatic_control.action(dict(body), 'phone')['keepEarning']
        self.assertEqual((first['enabled'], again['enabled']), (False, False))
        self.assertEqual(first['lastRequestId'], body['requestId'])
        self.assertEqual(len(details(mac, 'guardian')), 1)
        with self.assertRaises(ValueError):
            mac.app.automatic_control.action({**body, 'enabled': True}, 'mac')
        with self.assertRaises(ValueError):
            mac.app.automatic_control.action({**body, 'requestId': 'x'}, 'mac')
        self.assertEqual(mac.app.state[gm.SETTING]['source'], 'phone')
        keep_earning(mac, True)
        self.assertTrue(gm.enabled(mac.app.state))

    def test_under_the_manager_nothing_changes(self):
        # The manager reloads its own idle-unloaded home as before; the Guardian only watches.
        mac = self.mac(models=[GEMMA])
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(1200, until=mac.holding))
        mac.darkbloom.traffic_seconds = None
        mac.run(75 * 60)
        self.assertEqual(mac.raw()['warm_models'], [GEMMA])
        self.assertEqual(details(mac, 'guardian'), [])
        self.assertTrue(any('Loaded Gemma 4 26B again' in d for d in details(mac, 'manager')))
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'manager')



class ColdStartTests(unittest.TestCase):
    """Oct 1 14:08:36: BloomGauge's first control tick after it opened ran before the collector's
    first reading. Darkbloom read as offline with no session start, so the user's Stop in
    BloomGauge from Sep 27 (Darkbloom started again since) counted as a stop (own_stop), and the
    first verdict at 14:08:38 said 'paused' (guardian_scope_stopped) while Darkbloom earned; at
    14:09:40 it said 'earning'. A missing reading is no evidence of a stop."""

    def setUp(self):
        with gm._latest_lock:
            saved = dict(gm._latest)
            gm._latest.clear()

        def restore():
            with gm._latest_lock:
                gm._latest.clear()
                gm._latest.update(saved)

        self.addCleanup(restore)

    def reopened(self):
        """Your Stop in BloomGauge, Darkbloom started again outside it, then BloomGauge reopens,
        before its first reading (a new Optimizer has no live or raw readings yet)."""
        mac = user_mac(models=[GPT])
        self.addCleanup(mac.stop)
        mac.launch()
        quiet_stall(mac.app)
        mac.run(300)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        mac.darkbloom.unloaded = True
        mac.run(600)
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'stopped')
        db = mac.darkbloom
        db.disabled = db.unloaded = False  # `darkbloom start`, or Darkbloom's own Resume
        db.spawn()
        mac.run(600)
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'manual')
        o = mac.launch()
        quiet_stall(o)
        with o.lock:
            o.live, o.raw = None, {}
        with gm._latest_lock:
            gm._latest.clear()
        return mac, o

    def test_the_first_tick_before_any_reading_reports_no_stop(self):
        from guardian_verdict import guardian_scope

        mac, o = self.reopened()
        events = len(mac.events())
        o.tick(mac.clock.now)
        settings = copy.deepcopy(o.state)
        self.assertNotEqual(gm.scope(settings)['scope'], 'stopped')
        self.assertNotEqual(guardian_scope(settings), 'stopped')  # the verdict's reader
        self.assertIsNone(o.guardian.current)
        self.assertEqual(gm.latest_inputs(), {})
        mac.run(60)
        self.assertEqual(gm.scope(copy.deepcopy(o.state))['scope'], 'manual')
        self.assertEqual(mac.events()[events:], [])  # no user-stop, no user-resume
        self.assertEqual(mac.errors, [])

    def test_readings_late_past_the_stop_confirmation_log_no_stop(self):
        from optimizer_store import device_id

        mac, o = self.reopened()
        with o.lock:  # saved by an earlier run under the manager, as on Andrew's Mac
            o.state.update(account='acct', device=device_id(mac.raw()))
        stops = len(mac.events(('user-stop',)))
        for _ in range(3):  # 45 s without a reading (STOP_CONFIRM_SECONDS is 10)
            o.tick(mac.clock.now)
            mac.clock.now += 15
        self.assertEqual(len(mac.events(('user-stop',))), stops)
        self.assertIsNone(o.guardian.memory.get('stopped'))
        mac.run(60)
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'manual')
        self.assertEqual(len(mac.events(('user-stop',))), stops)
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    unittest.main()
