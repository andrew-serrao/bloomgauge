"""Your pick of other models goes by `darkbloom switch` (Darkbloom 0.9.10+) like the Manager's move,
after waiting for a quiet moment, and never for ever.

The wait (serving_now.manual_switch_wait) holds while a request is in flight and nothing has
finished for 30 s, until that request has run longer than is ordinary for the models running (the
Overview's long-request line: 12 minutes, 18 on Qwen 3.5 9B, 24 on Qwen 3.8 27B, 12 on a request
proven hung). Past it the pick goes anyway: the live switch's drain, its one repeat and the
restore are the Manager's. A pick that can't go live (an old Darkbloom, off after trouble, a
runtime verification, an endpoint setup) is the `darkbloom start --model` it was.

Run from native/: TZ=America/Chicago python3 test_manual_live_switch.py
"""

import unittest
import uuid
from unittest import mock

import guardian_modes
import optimizer
import serving_now as sn
from fake_darkbloom import GEMMA, QWEN
from test_bug_matrix import Regression
from test_live_switch import commands
from test_serving_now import MIN, PID, T0, daemon, run, running_models

HOUR = 3600
SWITCH_QWEN = ['switch', '--model', QWEN, '--timeout', '300']


class Owner:
    """What manual_switch_wait reads from the Optimizer: its collector's tracker."""

    def __init__(self, tracker=None):
        self.serving_now = tracker


class ManualWaitTests(unittest.TestCase):
    """serving_now.manual_switch_wait: (sentence while the pick waits, seconds the request had run
    when it stopped waiting)."""

    def at(self, minutes, model=None, gpu=None, names=None):
        """(owner, raw, now) `minutes` into one request, the chip busy (92%) or reading `gpu`."""
        extra = running_models(*names) if names else {'current_model': model}

        def raw_of(at):
            return daemon(at, **extra)

        tracker = sn.ServingNow()
        run(tracker, T0, minutes * MIN, raw=raw_of, gpu={PID: 92.0} if gpu is None else gpu, step=15)
        now = T0 + minutes * MIN
        return Owner(tracker), raw_of(now), now

    def wait(self, *args, **kwargs):
        owner, raw, now = self.at(*args, **kwargs)
        return sn.manual_switch_wait(owner, raw, now), now

    def test_a_quiet_mac_goes_at_once(self):
        tracker = sn.ServingNow()
        run(tracker, T0, 10, raw=lambda at: daemon(at, active=False), gpu={PID: 1.0}, step=5)
        raw = daemon(T0 + 10, active=False)
        self.assertEqual(sn.manual_switch_wait(Owner(tracker), raw, T0 + 10), (None, None))

    def test_a_young_request_goes_at_once(self):
        """The same quiet moment as the Manager's live switch: nothing finished for under 30 s."""
        (words, forced), _ = self.wait(0)
        self.assertEqual((words, forced), (None, None))
        owner, raw, now = self.at(0)
        run(owner.serving_now, now, 20, raw=lambda at: daemon(at), gpu={PID: 92.0}, step=5)
        self.assertEqual(sn.manual_switch_wait(owner, daemon(now + 20), now + 20), (None, None))

    def test_a_request_that_may_still_be_writing_is_waited_for_until_the_time_it_ends_by(self):
        (words, forced), now = self.wait(5)
        self.assertIsNone(forced)
        self.assertIn('waits for it to finish before it switches models without a restart', words)
        until = sn.clock_text(T0 + 12 * MIN)  # the model's line, from when the request began
        self.assertTrue(words.endswith('until %s at the latest.' % until), words)
        (words, forced), _ = self.wait(11)
        self.assertIsNone(forced)
        self.assertIsNotNone(words)

    def test_past_the_line_the_pick_goes_and_says_how_long_the_request_had_run(self):
        for minutes in (12, 13, 30):
            (words, forced), _ = self.wait(minutes)
            self.assertIsNone(words, minutes)
            self.assertEqual(forced, minutes * MIN, minutes)

    def test_each_model_has_its_own_line(self):
        for model, line in (
            ('gemma-3-27b-it', 12), ('Qwen3.5-9B', 18), ('EigenLabs/Qwen3.8-27B-4bit-mtp', 24),
        ):  # fmt: skip
            (words, forced), _ = self.wait(line - 1, model)
            self.assertIsNotNone(words, model)
            self.assertIsNone(forced, model)
            (words, forced), _ = self.wait(line, model)
            self.assertIsNone(words, model)
            self.assertEqual(forced, line * MIN, model)

    def test_with_two_models_running_the_longer_line_applies(self):
        names = ('gemma-3-27b-it', 'EigenLabs/Qwen3.8-27B-4bit-mtp')
        (words, forced), _ = self.wait(20, names=names)
        self.assertIsNotNone(words)
        self.assertIsNone(forced)
        (words, forced), _ = self.wait(24, names=names)
        self.assertEqual((words, forced), (None, 24 * MIN))

    def test_a_request_proven_hung_is_not_given_the_models_longer_line(self):
        """Nothing finished and the chip quiet: Qwen 3.8 27B's 24 minutes don't apply (12 do)."""
        model = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
        (words, forced), _ = self.wait(13, model, gpu={PID: 1.0})
        self.assertEqual((words, forced), (None, 13 * MIN))
        (words, forced), _ = self.wait(13, model)  # the chip busy: still writing
        self.assertIsNotNone(words)

    def test_only_a_request_stuck_proves_hung_makes_the_pick_restart(self):
        model = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
        owner, raw, now = self.at(13, model, gpu={PID: 1.0})
        self.assertTrue(sn.request_hung(owner, raw, now))
        owner, raw, now = self.at(13, model)  # the chip busy: still writing
        self.assertFalse(sn.request_hung(owner, raw, now))
        self.assertFalse(sn.request_hung(object(), raw, now))  # no collector reading

    def test_a_pick_that_drops_a_model_that_never_loaded_goes_at_once(self):
        """Nov 7, an M4 Max 64 GB: Gemma 4 26B 8-bit was advertised next to Qwen 3.6 35B A3B but
        couldn't load (54 GB for 41 GB free), so its requests never finished. A pick of Qwen alone
        waited behind them for the long-request line (12 minutes); it goes at once now, with the
        request's age, so request_hung chooses a restart if the request hung."""
        cold, kept = 'gemma-4-26b-8bit', 'qwen3.6-35b-a3b-vl-mtp-mxfp8'
        pair = {'advertised_models': [cold, kept], 'warm_models': [kept], 'current_model': kept}
        tracker = sn.ServingNow()
        run(tracker, T0, 5 * MIN, raw=lambda at: daemon(at, **pair), gpu={PID: 92.0}, step=15)
        now, owner = T0 + 5 * MIN, Owner(tracker)
        raw = daemon(now, **pair)
        self.assertEqual(sn.manual_switch_wait(owner, raw, now, target=kept), (None, 5 * MIN))
        # Without a target, or a pick that keeps the cold model, the wait is as before.
        self.assertIsNotNone(sn.manual_switch_wait(owner, raw, now)[0])
        self.assertIsNotNone(sn.manual_switch_wait(owner, raw, now, target=cold)[0])
        # Both loaded: the request may be writing on the dropped model; the pick waits.
        both = daemon(now, **dict(pair, warm_models=[cold, kept]))
        self.assertIsNotNone(sn.manual_switch_wait(owner, both, now, target=kept)[0])

    def test_dropped_cold_names_only_advertised_models_not_loaded_that_the_pick_leaves_out(self):
        raw = {'advertised_models': ['a', 'b', 'c'], 'warm_models': ['a']}
        self.assertEqual(sn.dropped_cold(raw, 'a'), ['b', 'c'])
        self.assertEqual(sn.dropped_cold(raw, 'b'), ['c'])
        self.assertEqual(sn.dropped_cold(raw, None), [])
        self.assertEqual(sn.dropped_cold({'advertised_models': ['a']}, 'b'), [])  # no warm list
        self.assertEqual(sn.dropped_cold(None, 'a'), [])

    def test_a_shut_or_closed_admission_never_waits(self):
        """A drain or switch under way or given up starts no request: the pick is the repair."""
        owner, raw, now = self.at(5)
        for key, outcome in (('lifecycle', 'draining'), ('model_switch', 'timedOut'),
                             ('lifecycle', 'drained')):  # fmt: skip
            shut = dict(raw, **{key: {'outcome': outcome, 'remaining': 0}})
            self.assertEqual(sn.manual_switch_wait(owner, shut, now), (None, None), (key, outcome))

    def test_without_the_collectors_reading_a_pick_goes_at_once(self):
        owner, raw, now = self.at(5)
        owner.serving_now = None
        self.assertEqual(sn.manual_switch_wait(owner, raw, now), (None, None))

    def test_a_broken_reading_never_stands_in_the_way(self):
        owner, raw, now = self.at(5)
        with mock.patch.object(sn, 'check', side_effect=RuntimeError('boom')):
            self.assertEqual(sn.manual_switch_wait(owner, raw, now), (None, None))


class ManualLiveSwitchTests(Regression):
    """A pick on a Mac as Andrew has it (M5 Pro 48 GB, Gemma serving, Darkbloom 0.9.16)."""

    def pick(self, mac, model=QWEN, verify_runtime=False):
        o = mac.app
        mac.refresh_ui()
        view = o.manual_snapshot()
        body = {
            'action': 'select',
            'requestId': str(uuid.uuid4()),
            'model': model,
            'expectedProvider': view['providerControl'].get('version') or '',
            'expectedSession': view.get('session') or '',
            'verifyRuntime': verify_runtime,
        }
        return mac.act('select', lambda: o.manual_action(body, 'mac'))

    def landed(self, mac, model=QWEN):
        return lambda: mac.raw().get('advertised_models') == [model] and mac.serving()

    def test_a_pick_is_one_live_switch_in_the_same_session(self):
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        session = (mac.raw()['started_at'], mac.raw()['pid'])
        starts, restarts = len(db.starts), len(db.restarts)
        since = mac.clock.now
        self.assertIsNone(self.pick(mac))
        self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        sent = commands(mac, since, 'start', 'switch', 'restart', 'stop')
        self.assertEqual([argv for _, argv in sent], [SWITCH_QWEN])
        self.assertEqual((len(db.starts), len(db.restarts)), (starts, restarts))
        raw = mac.raw()
        self.assertEqual((raw['started_at'], raw['pid']), session)  # nothing restarted
        self.assertEqual(db.read_config(None)['backend']['enabled_models'], [QWEN])
        self.assertEqual(o.state['manualResult']['status'], 'completed')
        self.assertEqual(o.state['lastSwitchResult']['outcome'], 'switched')
        self.assertEqual(o.state['mode'], 'observe')  # a pick with the Manager off stays Manual
        words = [e[3] for e in mac.events(('switching',)) if e[0] >= since]
        self.assertTrue(any('for your pick, without restarting Darkbloom' in w for w in words), words)
        self.assertFalse(any('longer than is usual' in w for w in words), words)
        self.assertEqual(mac.events(('failed',)), [])
        self.assertEqual(mac.errors, [])

    def test_a_pick_under_the_manager_goes_live_and_the_manager_resumes(self):
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(20 * 60, until=mac.holding))
        session = (mac.raw()['started_at'], mac.raw()['pid'])
        since = mac.clock.now
        self.assertIsNone(self.pick(mac))
        self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        sent = commands(mac, since, 'start', 'switch', 'restart', 'stop')
        self.assertEqual([argv for _, argv in sent][:1], [SWITCH_QWEN])
        self.assertFalse(any(argv[0] in ('start', 'restart') for _, argv in sent[:1]))
        self.assertEqual(o.state['manualResult']['status'], 'completed')
        raw = mac.raw()
        self.assertEqual((raw['started_at'], raw['pid']), session)
        self.assertEqual(mac.errors, [])

    def test_a_busy_mac_holds_the_pick_in_the_queue_and_says_so(self):
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        words = 'Darkbloom is working on a request. BloomGauge waits for it to finish.'
        asks = []

        def busy(owner, raw, now=None, target=None):
            asks.append(mac.clock.time())
            return (words, None) if len(asks) < 4 else (None, None)

        since = mac.clock.now
        with mock.patch.object(optimizer.serving_now, 'manual_switch_wait', busy):
            self.assertIsNone(self.pick(mac))
            mac.run(30)
            self.assertEqual(commands(mac, since, 'start', 'switch', 'restart'), [])  # nothing sent
            self.assertEqual((o.status, o.detail), ('waiting', words))
            self.assertEqual(o.state['manualResult']['status'], 'queued')
            self.assertEqual(o.state['manualResult']['detail'], words)
            self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        self.assertGreaterEqual(len(asks), 4)
        sent = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv for _, argv in sent], [SWITCH_QWEN])  # one, after the waits
        self.assertNotIn('liveSwitch', o.state)  # a wait is no strike
        self.assertEqual(o.state['manualResult']['status'], 'completed')
        self.assertEqual(mac.errors, [])

    def test_a_waiting_pick_is_dropped_when_a_battery_pause_is_due(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        words = 'Darkbloom is working on a request. BloomGauge waits for it to finish.'

        class Pause:
            by = None
            calls = 0

            def pick_in_the_way(self):
                Pause.calls += 1
                return Pause.by

        o.pause_on_battery = Pause()
        since = mac.clock.now
        with mock.patch.object(
            optimizer.serving_now, 'manual_switch_wait', lambda owner, raw, now=None, target=None: (words, None)
        ):
            self.assertIsNone(self.pick(mac))
            mac.run(30)
            self.assertEqual(o.state['manualResult']['status'], 'queued')  # asked each tick, nothing in the way
            self.assertGreater(Pause.calls, 1)
            Pause.by = 'due'
            mac.run(30)
        self.assertEqual(commands(mac, since, 'start', 'switch', 'restart'), [])
        self.assertEqual(o.state['manualResult']['status'], 'cancelled')
        self.assertIsNone(o.state.get('requestedModel'))
        self.assertIsNone(o.state.get('requestedKind'))
        self.assertEqual(o.status, 'observing')
        self.assertEqual(mac.errors, [])

    def test_a_broken_battery_pause_reading_leaves_the_pick_waiting(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)

        class Broken:
            def pick_in_the_way(self):
                raise RuntimeError('no reading')

        o.pause_on_battery = Broken()
        since = mac.clock.now
        with mock.patch.object(
            optimizer.serving_now, 'manual_switch_wait', lambda owner, raw, now=None, target=None: ('Waiting.', None)
        ):
            self.assertIsNone(self.pick(mac))
            mac.run(60)
        self.assertEqual(o.state['manualResult']['status'], 'queued')
        self.assertEqual(o.state.get('requestedKind'), 'manual')
        self.assertEqual(commands(mac, since, 'start', 'switch', 'restart'), [])

    def test_a_request_past_the_models_line_stops_the_wait_and_the_event_says_why(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        since = mac.clock.now
        with mock.patch.object(
            optimizer.serving_now, 'manual_switch_wait', lambda owner, raw, now=None, target=None: (None, 14 * MIN)
        ):
            self.assertIsNone(self.pick(mac))
            self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        sent = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv for _, argv in sent], [SWITCH_QWEN])
        words = [e[3] for e in mac.events(('switching',)) if e[0] >= since]
        self.assertTrue(
            any('A request had run for 14 min, longer than is usual for this model' in w
                for w in words), words)  # fmt: skip
        self.assertEqual(mac.errors, [])

    def test_a_pick_behind_a_request_proven_hung_restarts_instead_of_draining(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        since = mac.clock.now
        with mock.patch.object(
            optimizer.serving_now, 'manual_switch_wait', lambda owner, raw, now=None, target=None: (None, 14 * MIN)
        ), mock.patch.object(optimizer.serving_now, 'request_hung', lambda owner, raw, now=None: True):
            self.assertIsNone(self.pick(mac))
            self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        names = [argv[0] for _, argv in commands(mac, since, 'start', 'switch', 'restart')]
        self.assertEqual(names, ['start'])  # no drain that could only time out
        self.assertNotIn('liveSwitch', o.state)
        words = [e[3] for e in mac.events(('switching',)) if e[0] >= since]
        self.assertTrue(
            any(w.startswith('Restarting from') and 'A request had run for 14 min with no sign of progress' in w
                for w in words), words)  # fmt: skip
        self.assertEqual(optimizer.pending_why({'kind': 'manual', 'liveHung': True}), 'pick-hung')
        self.assertEqual(optimizer.pending_why({'kind': 'manual'}), 'pick')
        self.assertIn('pick-hung', optimizer.bloom_events.WHY)
        self.assertEqual(mac.errors, [])

    def test_a_pick_waits_for_nothing_on_a_provider_that_restarts_anyway(self):
        """A Darkbloom without `switch` (before 0.9.10): the pick is the `start --model` it was,
        no wait."""
        mac = self.mac(version='0.9.16')
        o = mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        since = mac.clock.now
        with mock.patch.object(optimizer, 'LIVE_SWITCH_VERSION', (9, 9, 9)), mock.patch.object(
            optimizer.serving_now, 'manual_switch_wait', side_effect=AssertionError('asked')
        ):
            self.assertIsNone(self.pick(mac))
            self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        sent = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv[0] for _, argv in sent], ['start'])
        self.assertEqual(mac.errors, [])

    def test_with_live_switching_off_a_pick_is_a_start_as_before(self):
        mac = self.mac(version='0.9.16')
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        since = mac.clock.now
        with mock.patch.object(optimizer, 'MANUAL_LIVE_SWITCH', False):
            self.assertIsNone(self.pick(mac))
            self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        sent = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv[0] for _, argv in sent], ['start'])

    def test_a_live_switch_turned_off_after_trouble_leaves_picks_as_starts(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        o.state['liveSwitch'] = {'offUntil': mac.clock.time() + HOUR, 'why': 'timeout'}
        since = mac.clock.now
        self.assertIsNone(self.pick(mac))
        self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        sent = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv[0] for _, argv in sent], ['start'])

    def test_a_runtime_verification_still_restarts(self):
        """Observe mode proves the model loads after a restart: not a switch."""
        mac = self.mac(version='0.9.16')
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        since = mac.clock.now
        self.pick(mac, verify_runtime=True)
        mac.run(HOUR, until=self.landed(mac))
        sent = commands(mac, since, 'start', 'switch', 'restart')
        self.assertFalse(any(argv[0] == 'switch' for _, argv in sent), sent)

    def long_request(self, mac, seconds_left):
        """A request in flight when the switch goes out: it ends `seconds_left` after that."""
        db = mac.darkbloom
        original = db.switch_command
        sent = []

        def wrapped(argv, args, kwargs):
            if not sent:
                db.proc.active_until = mac.clock.time() + seconds_left
            sent.append(mac.clock.time())
            return original(argv, args, kwargs)

        db.switch_command = wrapped
        return sent

    def test_a_request_that_outlasts_the_wait_is_repaired_by_the_same_switch_again(self):
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        sent = self.long_request(mac, 400)  # past the 5-minute wait, gone before the second ends
        since = mac.clock.now
        self.assertIsNone(self.pick(mac))
        self.assertTrue(mac.run(HOUR, until=self.landed(mac)))
        tries = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv for _, argv in tries], [SWITCH_QWEN, SWITCH_QWEN])
        self.assertEqual(len(sent), 2)
        self.assertEqual(mac.raw()['model_switch']['outcome'], 'committed')
        self.assertEqual(o.state['manualResult']['status'], 'completed')
        self.assertEqual(mac.events(('failed',)), [])
        self.assertEqual(mac.errors, [])

    def test_two_timeouts_leave_your_pick_failed_and_darkbloom_reopened_on_what_served(self):
        """No scenario where Darkbloom stays shut: the request ends, BloomGauge reopens it."""
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        self.long_request(mac, 900)  # outlasts both 5-minute waits
        since = mac.clock.now
        self.assertIsNone(self.pick(mac))
        self.assertTrue(mac.run(2 * HOUR, until=lambda: mac.serving()))
        mac.run(HOUR)
        tries = commands(mac, since, 'start', 'switch', 'restart')
        names = [argv[0] for _, argv in tries]
        self.assertEqual(names[:2], ['switch', 'switch'])
        self.assertFalse(any('--force' in argv for _, argv in db.bloomgauge_commands(since)))
        raw = mac.raw()
        self.assertTrue(mac.serving(), (names, raw.get('model_switch'), o.status, o.detail))
        self.assertNotIn(raw.get('model_switch', {}).get('outcome'), ('timedOut', 'draining'))
        self.assertEqual(raw['advertised_models'], [GEMMA])  # your pick failed; Gemma serves
        self.assertEqual(o.state['manualResult']['status'], 'failed')
        self.assertTrue(o.state['lastSwitchFailure'].get('live'))
        # The repeat is the same trouble: one strike, so the Manager keeps switching live.
        record = o.state.get('liveSwitch') or {}
        self.assertEqual(len(record.get('strikes') or []), 1, record)
        self.assertNotIn('offUntil', record)
        failed = mac.events(('failed',))
        self.assertEqual(len(failed), 1)
        self.assertIn('outlasted Darkbloom’s 5-minute wait', failed[0][3])
        self.assertEqual(mac.errors, [])

    def test_with_keep_this_mac_earning_off_the_failed_pick_is_still_reopened(self):
        """The Guardian's watchdog is a setting you can turn off. A live pick that failed in its
        drain is BloomGauge's own command, so its end-of-request reopening (restore_drained)
        needs no setting: Darkbloom does not stay shut."""
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        with o.lock:
            o.state[guardian_modes.SETTING] = {'enabled': False, 'at': mac.clock.time(), 'source': 'mac'}
            o.save()
        self.long_request(mac, 900)
        since = mac.clock.now
        self.assertIsNone(self.pick(mac))
        mac.run(HOUR)
        names = [argv[0] for _, argv in commands(mac, since, 'start', 'switch', 'restart')]
        self.assertEqual(names[:2], ['switch', 'switch'])
        self.assertEqual(names[2:], ['start'])  # one reopening, plain, no --force
        self.assertTrue(mac.serving(), (names, mac.raw().get('model_switch'), o.status, o.detail))
        self.assertEqual(mac.raw()['advertised_models'], [GEMMA])
        self.assertTrue(
            any('left drained after the failed switch' in e[3] for e in mac.events(('recovered',)))
        )
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    unittest.main()
