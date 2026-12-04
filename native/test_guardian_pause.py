"""Pause on battery (guardian_pause.py, private): the policy, the controller against the fake
Darkbloom, and what the rest of the app does while a pause stands.

Two kinds of Mac: `hold` (a Darkbloom with `darkbloom addon`, d-inference #1620: the pause is a
hold) and `stop` (Darkbloom 0.10.3, which has nothing lighter: the pause is a stop, the way back a
start). The fake models both from daemon-state alone, as the controller does.
"""

import os
import unittest
import uuid
from unittest import mock

import autopilot
import guardian_modes
import guardian_pause as gp
import guardian_report
import optimizer
import test_guardian_replay as base
import test_keeps_earning_replay as gate
from fake_darkbloom import GEMMA, QWEN
from model_combinations import selection_key

MINUTE = 60


# ---- the policy: pure -----------------------------------------------------------------------


class PolicyTest(unittest.TestCase):
    def want(self, power='battery', power_for=300, on=True, method='hold', **kwargs):
        return gp.wanted(1000.0, on, method, power, power_for, **kwargs)

    def test_off_means_no_pause_whatever_the_power(self):
        self.assertIsNone(self.want(on=False))
        self.assertIsNone(self.want(on=False, power='ac'))

    def test_a_hold_waits_60_seconds_of_battery_and_a_stop_120(self):
        self.assertIsNone(self.want(power_for=59, method='hold'))
        self.assertEqual(self.want(power_for=60, method='hold'), 'battery')
        self.assertIsNone(self.want(power_for=119, method='stop'))
        self.assertEqual(self.want(power_for=120, method='stop'), 'battery')

    def test_nothing_runs_to_pause(self):
        self.assertIsNone(self.want(method=None))

    def test_a_pause_that_stands_needs_no_debounce_on_battery(self):
        pause = {'by': 'battery', 'how': 'stop'}
        self.assertEqual(self.want(power_for=0, method='stop', pause=pause), 'battery')

    def test_power_back_ends_the_pause_after_10_seconds(self):
        pause = {'by': 'battery', 'how': 'hold'}
        self.assertEqual(self.want(power='ac', power_for=9, pause=pause), 'battery')
        self.assertIsNone(self.want(power='ac', power_for=10, pause=pause))

    def test_a_mac_whose_power_cannot_be_read_serves_again_after_3_minutes(self):
        pause = {'by': 'battery', 'how': 'hold'}
        self.assertEqual(self.want(power=None, power_for=179, pause=pause), 'battery')
        self.assertIsNone(self.want(power=None, power_for=180, pause=pause))

    def test_unknown_power_never_starts_a_pause(self):
        self.assertIsNone(self.want(power=None, power_for=9999))

    def test_power_alone_never_starts_one(self):
        self.assertIsNone(self.want(power='ac', power_for=9999))

    def test_resume_now_on_battery_beats_the_battery_pause(self):
        self.assertIsNone(self.want(override={'power': 'battery'}))
        pause = {'by': 'battery', 'how': 'hold'}
        self.assertIsNone(self.want(pause=pause, override={'power': 'battery'}))

    def test_pause_now_wins_on_power_with_the_switch_off_and_over_resume_now(self):
        self.assertEqual(self.want(power='ac', on=False, user={'until': None}), 'user')
        self.assertEqual(self.want(user={'until': 2000.0}, override={'power': 'battery'}), 'user')

    def test_a_timed_pause_now_runs_out(self):
        self.assertEqual(self.want(power='ac', user={'until': 1000.1}), 'user')
        self.assertIsNone(self.want(power='ac', user={'until': 1000.0}))

    def test_resume_now_stands_until_the_power_source_changes_for_10_seconds(self):
        override = {'power': 'battery'}
        self.assertTrue(gp.override_alive(override, True, 'battery', 99999))
        self.assertTrue(gp.override_alive(override, True, 'ac', 9))
        self.assertFalse(gp.override_alive(override, True, 'ac', 10))
        self.assertTrue(gp.override_alive(override, True, None, 9999))
        self.assertFalse(gp.override_alive(override, False, 'battery', 0))
        self.assertFalse(gp.override_alive(None, True, 'battery', 0))

    def test_a_provider_started_after_the_battery_stretch_began_is_the_owners(self):
        self.assertTrue(gp.started_since(105.0, 100.0))
        self.assertFalse(gp.started_since(95.0, 100.0))
        self.assertFalse(gp.started_since(None, 100.0))
        self.assertFalse(gp.started_since(105.0, None))
        self.assertFalse(gp.started_since(float('nan'), 100.0))

    def test_the_retry_ladder_doubles_and_stops_at_8_minutes(self):
        self.assertEqual(
            [gp.retry_wait(n) for n in (0, 1, 2, 3, 4, 5, 6, 40)],
            [60, 60, 120, 240, 480, 480, 480, 480],
        )
        self.assertEqual(
            [gp.retry_wait(n, hold=True) for n in (1, 2, 3, 4, 9)], [5, 10, 20, 40, 40]
        )

    def test_four_resume_attempts_fit_the_gates_ten_minute_storm_limit(self):
        times, at = [0], 0
        for tries in range(1, 5):
            at += gp.retry_wait(tries)
            times.append(at)
        self.assertGreaterEqual(times[4] - times[0], 10 * MINUTE - 120)  # and the 5th comes later
        self.assertEqual(times[:4], [0, 60, 180, 420])

    def test_what_daemon_state_says(self):
        self.assertIsNone(gp.holds_of({}))
        self.assertIsNone(gp.holds_of(None))
        self.assertEqual(gp.holds_of({'addon_hold': {'holds': []}}), [])
        self.assertEqual(gp.holds_of({'addon_hold': {}}), [])
        self.assertEqual(gp.holds_of({'addon_hold': {'holds': 'x'}}), [])
        rows = [{'addon': 'operator'}, 'junk', {'addon': 'io.darkbloom.sandbox'}]
        self.assertEqual(len(gp.holds_of({'addon_hold': {'holds': rows}})), 2)
        self.assertEqual(gp.method_of({}), 'stop')
        self.assertEqual(gp.method_of({'addon_hold': {'holds': []}}), 'hold')
        mixed = gp.holds_of({'addon_hold': {'holds': rows}})
        self.assertEqual(gp.operator_hold(mixed)['addon'], 'operator')
        self.assertEqual([h['addon'] for h in gp.other_holds(mixed)], ['io.darkbloom.sandbox'])
        self.assertIsNone(gp.operator_hold(None))
        self.assertEqual(gp.other_holds(None), [])

    def test_the_helpers_power_words(self):
        self.assertEqual(gp.power_kind('Battery Power'), 'battery')
        self.assertEqual(gp.power_kind('AC Power'), 'ac')
        self.assertEqual(gp.power_kind('UPS Power'), 'ac')  # a UPS is power: nobody asked to pause
        for other in (None, '', 'Unknown', 5, 'battery'):
            self.assertIsNone(gp.power_kind(other))

    def test_a_cli_failure_is_one_short_line(self):
        self.assertEqual(gp.short(None), '')
        self.assertEqual(gp.short('  \n'), '')
        self.assertEqual(gp.short('Error: no.\nUsage: darkbloom'), 'Error: no.')
        self.assertEqual(len(gp.short('x' * 500)), 161)

    def test_the_setting_is_off_unless_it_says_true(self):
        self.assertFalse(gp.enabled({}))
        self.assertFalse(gp.enabled({gp.SETTING: {'enabled': 'yes'}}))
        self.assertFalse(gp.enabled({gp.SETTING: True}))
        self.assertFalse(gp.enabled(None))
        self.assertTrue(gp.enabled({gp.SETTING: {'enabled': True}}))


# ---- the controller on a simulated Mac --------------------------------------------------------


def hold_calls(db, kind=None):
    return [c for c in db.hold_calls if kind is None or c[1].startswith(kind)]


def provider_commands(mac, since=0):
    """BloomGauge's own stop, start, restart, switch and bootstrap commands since `since` (the
    ones you run in Terminal, db.user_run, are not here)."""
    return [c.kind for c in gate.commands_of(mac, since) if c.kind in gate.meters.PROVIDER_COMMANDS]


def fail_next(db, name, count, message='Error: refused.', code=1):
    """The next `count` calls of the fake's `name` command (start_command, stop_command,
    restart_command, addon_command) fail at once and touch nothing. Returns each failure's clock."""
    real = getattr(db, name)
    failed = []

    def command(argv, *args, **kwargs):
        if len(failed) < count:
            failed.append(db.mac.clock.time())
            kwargs = args[-1] if args and isinstance(args[-1], dict) else kwargs
            return db.fail(argv, kwargs if isinstance(kwargs, dict) else {}, code, message)
        return real(argv, *args, **kwargs)

    setattr(db, name, command)
    return failed


class PauseTest(gate.GateReplay):
    """Andrew's Mac, with Pause on battery switched on. `hold`: a Darkbloom with add-on holds."""

    hold = True

    def mac(self, **spec):
        spec = {'addon_holds': self.hold, 'version': '0.10.4' if self.hold else '0.10.3', **spec}
        mac = super().mac(**spec)
        self.pause = mac.app.pause_on_battery
        self.assertIsNotNone(
            self.pause, 'the app has no Pause on battery (private module missing?)'
        )
        return mac

    def on(self, mac):
        self.assertIsNone(mac.ui_battery_pause(enabled=True))

    def card(self, mac):
        return mac.control_view()['batteryPause']

    def scope(self, mac):
        return mac.control_view()['keepEarning']['scope']

    def who(self, mac):
        """Who holds Darkbloom, as the Keep earning row and the report say it (both agree)."""
        view = mac.control_view()['keepEarning']
        brief = guardian_report.keep_earning(mac.app, mac.clock.time())
        self.assertEqual(brief['paused'], view['paused'])
        return view['paused']

    def stage(self):
        pause = self.pause.memory['pause']
        return pause['stage'] if pause else None

    def run_until(self, mac, seconds, until, step=5):
        found = mac.run(seconds, until=until, step=step)
        return found

    def unplug(self, mac, then=None):
        mac.plug(False)
        if then:
            mac.run(then, step=5)

    def plugin(self, mac, then=None):
        mac.plug(True)
        if then:
            mac.run(then, step=5)


class HoldPauseTest(PauseTest):
    hold = True

    def test_the_card_is_in_the_control_view_and_off_by_default(self):
        mac = self.mac()
        card = self.card(mac)
        self.assertFalse(card['enabled'])
        self.assertEqual(card['state'], 'off')
        self.assertEqual(card['method'], 'hold')
        self.assertFalse(card['canKeepServing'])

    def test_unplugging_pauses_after_a_minute_and_plugging_in_resumes(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        t0 = mac.clock.now
        self.unplug(mac, 50)
        self.assertEqual(hold_calls(db), [], 'paused before the 60-second debounce')
        self.unplug(mac, 45)
        self.assertEqual(self.stage(), 'paused', self.pause.memory['pause'])
        self.assertEqual(list(db.holds), ['operator'])
        self.assertTrue(db.proc.warm == {} and not db.admits(db.proc))
        self.assertEqual(self.scope(mac), 'stopped')
        self.assertIn('Paused on battery', self.card(mac)['detail'])
        # The neighbors read who holds Darkbloom: the Keep earning row, the report, the verdict.
        self.assertEqual(self.who(mac), 'battery')
        # The provider is never restarted, stopped or switched for a hold.
        self.assertEqual(provider_commands(mac, t0), [])
        self.plugin(mac, 40)
        self.assertEqual(self.who(mac), None)
        self.assertEqual(db.holds, {})
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(db.admits(db.proc))
        self.assertEqual(self.card(mac)['last']['what'], 'resumed')
        self.assertTrue(self.run_until(mac, 300, lambda: db.earning_ready(mac.clock.now)))
        self.assertEqual(provider_commands(mac, t0), [])
        self.assertEqual([c[1] for c in hold_calls(db) if c[1] == 'release'], ['release'])

    def test_a_flicker_of_the_cable_pauses_nothing(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        for _ in range(4):
            self.unplug(mac, 10)
            self.plugin(mac, 10)
        self.assertEqual(db.hold_calls, [])
        self.assertIsNone(self.pause.memory['pause'])

    def test_with_the_switch_off_nothing_is_ever_sent(self):
        mac = self.mac()
        db = mac.darkbloom
        self.unplug(mac, 600)
        self.assertEqual(db.hold_calls, [])
        self.assertTrue(db.admits(db.proc))
        self.assertEqual(self.card(mac)['state'], 'off')

    def test_turning_it_on_while_already_on_battery_pauses_at_once(self):
        mac = self.mac()
        db = mac.darkbloom
        self.unplug(mac, 300)
        self.assertEqual(db.hold_calls, [])
        self.on(mac)
        mac.run(30, step=5)
        self.assertEqual(self.stage(), 'paused')

    def test_turning_it_off_while_paused_resumes(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        self.assertIsNone(mac.ui_battery_pause(enabled=False))
        mac.run(60, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(db.holds, {})
        self.assertFalse(self.card(mac)['enabled'])

    def test_the_lease_is_renewed_for_as_long_as_the_pause_lasts(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 20 * MINUTE)
        self.assertEqual(list(db.holds), ['operator'])
        calls = [at for at, kind, outcome in hold_calls(db, 'hold') if outcome == 'ok']
        gaps = [b - a for a, b in zip(calls, calls[1:])]
        self.assertTrue(gaps and all(35 <= gap <= 50 for gap in gaps), gaps)
        self.assertTrue(all(h['lease_until'] > mac.clock.time() for h in db.holds.values()))

    def test_renewals_stay_out_of_the_event_log_but_the_first_hold_and_release_do_not(self):
        mac = self.mac()
        self.on(mac)
        with mock.patch.object(gp.bloom_events, 'emit') as emit:
            self.unplug(mac, 10 * MINUTE)
            self.plugin(mac, 60)
        kinds = [
            (c.args[0], c.kwargs.get('kind'), c.kwargs.get('result')) for c in emit.call_args_list
        ]
        self.assertEqual(
            [k for k in kinds if k[0] == 'darkbloom.cmd'],
            [('darkbloom.cmd', 'hold', 'ok'), ('darkbloom.cmd', 'release', 'ok')],
        )
        self.assertTrue(
            all(
                c.kwargs['why'] == 'battery-pause'
                for c in emit.call_args_list
                if c.args[0] == 'darkbloom.cmd'
            )
        )

    def test_the_model_is_loaded_again_after_the_pause(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        self.plugin(mac, 10)
        self.assertTrue(
            mac.run(300, until=lambda: GEMMA in db.proc.warm and db.earning_ready(mac.clock.now))
        )
        self.assertEqual(provider_commands(mac), [])

    def test_the_manager_does_not_move_anything_while_paused(self):
        mac = self.mac()
        self.manager_on(mac)
        self.on(mac)
        since = mac.clock.now
        self.unplug(mac, 40 * MINUTE)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(provider_commands(mac, since), [])
        self.assertEqual(base.reloads(mac, since), [])
        self.assertEqual(mac.app.state['mode'], 'demand')
        self.plugin(mac, 60)
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))
        self.assertEqual(provider_commands(mac, since), [])

    def test_the_activity_rows_name_whose_they_are(self):
        mac = self.mac()
        self.on(mac)
        since = mac.clock.now
        self.unplug(mac, 90)
        self.plugin(mac, 60)
        rows = {
            kind: detail for _, kind, _, detail in mac.events(('user-stop', 'user-resume')) if True
        }
        stop = next(d for _, k, _, d in mac.events(('user-stop',)))
        resume = next(d for _, k, _, d in mac.events(('user-resume',)))
        self.assertEqual(guardian_report.who_of('user-stop', stop, 'you'), 'bloomgauge')
        self.assertEqual(guardian_report.who_of('user-resume', resume, 'you'), 'bloomgauge')
        self.assertIn('on battery', stop)
        self.assertEqual(rows.keys(), {'user-stop', 'user-resume'})
        self.assertGreater(len(base.story(mac, since)), 0)


class GateTest(PauseTest):
    """Optimizer._tick runs nothing that loads, switches or restarts while Darkbloom is held."""

    def ticks(self, mac, seconds):
        """(prewarm ticks, paused ticks) the optimizer ran in `seconds`."""
        o = mac.app
        prewarm = mock.Mock(wraps=o.tick_prewarm)
        paused = mock.Mock(wraps=o.tick_paused)
        with (
            mock.patch.object(o, 'tick_prewarm', prewarm),
            mock.patch.object(o, 'tick_paused', paused),
        ):
            mac.run(seconds, step=15)
        return prewarm.call_count, paused.call_count

    def test_a_pause_that_stands_ticks_only_what_observes(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        prewarm, paused = self.ticks(mac, 120)
        self.assertEqual((prewarm, paused > 0), (0, True))
        self.plugin(mac, 90)
        self.assertIsNone(self.pause.memory['pause'])
        prewarm, paused = self.ticks(mac, 120)
        self.assertEqual(paused, 0)

    def test_an_addons_hold_ticks_only_what_observes_too(self):
        mac = self.mac()
        mac.darkbloom.hold_addon('io.darkbloom.sandbox', 600, lock=True)
        mac.run(30, step=5)
        prewarm, paused = self.ticks(mac, 120)
        self.assertEqual((prewarm, paused > 0), (0, True))


class PickDuringPauseTest(PauseTest):
    """A model pick made while a pause stands. The optimizer's tick that would carry a queued pick
    out is off, and a pick left queued kept the pause's own commands from running (start_worker
    waits for it): the hold's lease ran out unrenewed while the app still said paused. So a pick on
    a running Darkbloom is refused now, with the way out in its words."""

    hold = True

    def row(self, mac, model):
        return next(m for m in mac.app.manual_snapshot()['models'] if m['id'] == model)

    def test_a_pick_is_refused_with_the_way_out_and_nothing_is_queued(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 200)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(mac.ui_select(QWEN), gp.PICK_REFUSAL['battery'])
        self.assertIsNone(mac.app.state.get('requestedModel'))
        row = self.row(mac, QWEN)
        self.assertEqual(
            (row['canSwitch'], row['switchReason']), (False, gp.PICK_REFUSAL['battery'])
        )
        # The lease goes on being renewed, and power ends the pause as usual.
        mac.run(5 * MINUTE, step=5)
        self.assertLess(
            mac.clock.now - self.pause.memory['pause']['renewedAt'], gp.RENEW_SECONDS + 15
        )
        self.assertEqual(list(db.holds), ['operator'])
        self.plugin(mac, 60)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))
        self.assertIsNone(mac.ui_select(QWEN))  # the same pick is taken once the pause is over

    def test_the_words_follow_whose_pause_it_is(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(mac.ui_select(QWEN), gp.PICK_REFUSAL['user'])
        self.assertIsNone(mac.app.state.get('requestedModel'))
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))
        self.assertIsNone(mac.ui_select(QWEN))

    def test_an_addons_hold_refuses_a_pick_too(self):
        mac = self.mac()
        mac.darkbloom.hold_addon('io.darkbloom.sandbox', 600, lock=True)
        mac.run(30, step=5)
        self.assertEqual(mac.ui_select(QWEN), gp.PICK_REFUSAL['addon'])
        self.assertIsNone(mac.app.state.get('requestedModel'))

    def test_while_resuming_it_says_to_wait_a_moment(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 200)
        with mac.app.lock:
            self.pause.memory['pause']['stage'] = 'resuming'
        self.assertEqual(self.pause.pick_refusal(), gp.PICK_REFUSAL['resuming'])

    def test_with_no_pause_a_pick_goes_through(self):
        mac = self.mac()
        self.on(mac)
        self.assertIsNone(self.pause.pick_refusal())
        self.assertIsNone(mac.ui_select(QWEN))

    def test_a_pick_cannot_start_a_darkbloom_stopped_for_the_pause_on_battery(self):
        """The stop kind: a pick on a stopped Darkbloom is a Start, and a start on battery waits
        (optimizer.environment_reason), so the pause stands."""
        mac = self.mac(version='0.10.3', addon_holds=False)
        self.on(mac)
        self.unplug(mac, 300)
        self.assertEqual(self.stage(), 'paused')
        self.assertIn('battery', mac.ui_select(QWEN))
        self.assertFalse(mac.darkbloom.running())
        self.assertIsNone(mac.app.state.get('requestedModel'))

    def test_a_pick_during_a_stop_kind_pause_now_on_power_is_a_start_and_ends_the_pause(self):
        mac = self.mac(version='0.10.3', addon_holds=False)
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(30, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(self.pause.memory['last']['what'], 'ended')
        self.assertTrue(db_ready(mac) or mac.run(300, until=lambda: db_ready(mac)))
        self.assertEqual(provider_commands(mac, 0), ['stop', 'start'])


class WaitingPickTest(PauseTest):
    """A model pick that waits for a quiet moment (the optimizer's requestedModel, nothing sent for
    it yet) holds back a pause that is due: start_worker runs nothing beside it. The pause wins,
    and pick_in_the_way tells the code that owns the waiting pick to drop it."""

    hold = True

    def wait(self, mac, pending=False):
        with mac.app.lock:
            mac.app.state['requestedModel'] = QWEN
            if pending:
                mac.app.state['pending'] = {'model': QWEN}

    def drop(self, mac):
        with mac.app.lock:
            mac.app.state.pop('requestedModel', None)
            mac.app.state.pop('pending', None)

    def test_a_waiting_pick_is_in_the_way_of_a_pause_that_is_due(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        with mock.patch.object(mac.app, 'tick'):  # the optimizer leaves the waiting pick alone
            self.wait(mac)
            self.unplug(mac, 90)
            self.assertEqual(self.pause.pick_in_the_way(), 'battery')
            self.assertIsNone(self.pause.memory['pause'])
            self.assertEqual(list(db.holds), [])
            self.drop(mac)  # what the owner of the waiting pick does
            mac.run(10, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(list(db.holds), ['operator'])
        self.assertIsNone(self.pause.pick_in_the_way())

    def test_it_is_not_in_the_way_before_the_pause_is_due(self):
        mac = self.mac()
        self.on(mac)
        with mock.patch.object(mac.app, 'tick'):
            self.wait(mac)
            self.unplug(mac, 30)  # the battery has not been stable for PAUSE_AFTER yet
            self.assertIsNone(self.pause.pick_in_the_way())

    def test_a_pick_that_is_already_switching_is_never_in_the_way(self):
        mac = self.mac()
        self.on(mac)
        with mock.patch.object(mac.app, 'tick'):
            self.wait(mac, pending=True)
            self.unplug(mac, 200)
            self.assertIsNone(self.pause.pick_in_the_way())
            self.assertIsNone(self.pause.memory['pause'])  # the pause waits for the switch
            self.drop(mac)
            mac.run(10, step=5)
        self.assertEqual(self.stage(), 'paused')

    def test_pause_now_is_held_back_by_a_waiting_pick_too(self):
        mac = self.mac()
        with mock.patch.object(mac.app, 'tick'):
            self.wait(mac)
            self.assertIsNone(mac.ui_battery_pause(command='pause'))
            mac.run(10, step=5)
            self.assertEqual(self.pause.pick_in_the_way(), 'user')
            self.drop(mac)
            mac.run(10, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertIsNone(self.pause.pick_in_the_way())

    @unittest.skipUnless(
        hasattr(optimizer.Optimizer, 'drop_pick_for_pause'),
        'the manual-pick guard (Optimizer.drop_pick_for_pause) is not in this tree',
    )
    def test_the_manual_pick_guard_drops_a_waiting_pick_and_the_pause_begins(self):
        """The two ends together: the optimizer's guard asks pick_in_the_way each tick."""
        mac = self.mac()
        o = mac.app
        self.on(mac)
        words = 'Darkbloom is working on a request. BloomGauge waits for it to finish.'
        with mock.patch.object(
            optimizer.serving_now, 'manual_switch_wait', lambda owner, raw, now=None, target=None: (words, None)
        ):
            self.assertIsNone(mac.ui_select(QWEN))
            mac.run(10, step=5)
            self.assertEqual(o.state['manualResult']['status'], 'queued')
            self.unplug(mac, 200)
        self.assertEqual(o.state['manualResult']['status'], 'cancelled')
        self.assertEqual(o.state['manualResult']['detail'], gp.PICK_CANCELLED['battery'])
        self.assertIsNone(o.state.get('requestedModel'))
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(list(mac.darkbloom.holds), ['operator'])

    def test_nothing_waiting_nothing_in_the_way(self):
        mac = self.mac()
        self.on(mac)
        self.assertIsNone(self.pause.pick_in_the_way())
        self.unplug(mac, 200)
        self.assertEqual(self.stage(), 'paused')
        self.assertIsNone(self.pause.pick_in_the_way())

    def test_the_cancelled_words_name_the_way_out(self):
        self.assertEqual(set(gp.PICK_CANCELLED), {'battery', 'user'})
        for by, text in gp.PICK_CANCELLED.items():
            self.assertIn('cancelled', text)
            self.assertIn('Resume now', text)


class WarmMinutesTest(PauseTest):
    """The estimates count warm minutes (opt_ready_minutes, written by Optimizer.observe through
    optimizer_store.sample). A held Mac has none: nothing is written while a pause or an add-on
    holds Darkbloom, even from a daemon that still says it is ready, as before its models unload."""

    hold = True

    def ready_seconds(self, mac):
        with mac.app.h.lock:
            row = mac.app.h.db.execute('SELECT COALESCE(SUM(seconds), 0) FROM opt_ready_minutes')
            return row.fetchone()[0]

    def test_a_hold_writes_no_warm_minutes_even_while_the_daemon_still_says_ready(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        mac.run(120, step=5)
        self.assertGreater(self.ready_seconds(mac), 0)
        with mock.patch.object(db, 'step_holds'):  # the model stays loaded under the hold
            self.unplug(mac)
            self.assertTrue(mac.run(120, until=self.pause.holds, step=5))
            before = self.ready_seconds(mac)
            mac.run(120, step=5)
            self.assertEqual(list(db.proc.warm), [GEMMA])
            self.assertEqual(self.ready_seconds(mac), before)

    def test_an_addons_hold_writes_none_either(self):
        mac = self.mac()
        db = mac.darkbloom
        mac.run(120, step=5)
        with mock.patch.object(db, 'step_holds'):
            db.hold_addon('io.darkbloom.sandbox', 600, lock=True)
            mac.run(10, step=5)
            self.assertTrue(self.pause.holds())
            before = self.ready_seconds(mac)
            mac.run(120, step=5)
            self.assertEqual(list(db.proc.warm), [GEMMA])
            self.assertEqual(self.ready_seconds(mac), before)

    def test_minutes_count_again_once_the_pause_is_over(self):
        mac = self.mac()
        self.on(mac)
        mac.run(120, step=5)
        self.unplug(mac, 200)
        self.assertEqual(self.stage(), 'paused')
        held = self.ready_seconds(mac)
        self.plugin(mac, 60)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))
        mac.run(120, step=5)
        self.assertGreater(self.ready_seconds(mac), held)

    def test_without_the_module_or_if_it_breaks_minutes_count(self):
        mac = self.mac()
        o = mac.app
        self.assertFalse(o.held_by_pause())
        with mock.patch.object(self.pause, 'holds', side_effect=RuntimeError('broken')):
            self.assertFalse(o.held_by_pause())
        o.pause_on_battery = None  # a public build has no Pause on battery
        self.assertFalse(o.held_by_pause())


class HoldReloadTest(PauseTest):
    """A hold unloads every model, and Darkbloom loads them again only when something asks."""

    hold = True

    def keep_earning_off(self, mac):
        body = {'action': 'keep-earning', 'requestId': str(uuid.uuid4()), 'enabled': False}
        mac.app.automatic_control.action(body, 'mac')
        self.assertFalse(guardian_modes.enabled(mac.app.state))

    def test_the_model_comes_back_after_the_pause_even_with_keep_earning_off(self):
        mac = self.mac()
        db = mac.darkbloom
        self.keep_earning_off(mac)
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(db.proc.warm, {})
        self.plugin(mac, 30)
        since = mac.clock.now
        self.assertTrue(mac.run(600, until=lambda: GEMMA in db.proc.warm, step=5), db.proc.warm)
        self.assertTrue(base.reloads(mac, since - 60))
        self.assertEqual(provider_commands(mac), [])

    def test_the_model_comes_back_after_pause_now_with_the_manager_off_too(self):
        mac = self.mac()
        db = mac.darkbloom
        self.keep_earning_off(mac)
        self.assertIsNone(mac.ui_battery_pause(command='pause', minutes=2))
        mac.run(60, step=5)
        self.assertEqual(db.proc.warm, {})
        self.assertTrue(mac.run(600, until=lambda: GEMMA in db.proc.warm, step=5))


class HoldCommandsTest(PauseTest):
    """Pause now, Resume now, and the owner's other ways in and out of a hold."""

    hold = True

    def paused(self, mac, seconds=90):
        self.on(mac)
        self.unplug(mac, seconds)
        self.assertEqual(self.stage(), 'paused', self.pause.memory['pause'])

    def test_the_reload_after_resume_now_blames_the_pause_not_the_idle_timeout(self):
        mac = self.mac()
        self.paused(mac)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        self.assertTrue(
            mac.run(240, until=lambda: mac.darkbloom.earning_ready(mac.clock.now), step=5)
        )
        detail = mac.control_view()['keepEarning']['last']['detail']
        self.assertIn('The pause unloaded', detail)
        self.assertNotIn('sat idle', detail)
        # Long after, a model Darkbloom itself unloaded is still the idle timeout's doing.
        self.assertFalse(self.pause.ended_lately(mac.clock.now + 10 * MINUTE))

    def test_pause_now_holds_on_power_with_the_switch_off_until_resume_now(self):
        mac = self.mac()
        db = mac.darkbloom
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(self.pause.memory['pause']['by'], 'user')
        self.assertEqual(self.who(mac), 'user')
        self.assertEqual(list(db.holds), ['operator'])
        self.assertIn('Paused by you', self.card(mac)['detail'])
        # Plugged in or not, it ends when you resume (or its time is up): not "when plugged in".
        self.assertNotIn('plugged in', self.card(mac)['detail'])
        self.assertTrue(self.card(mac)['canResume'])
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        mac.run(60, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(db.holds, {})
        self.assertIsNone(self.pause.memory['user'])

    def test_pause_now_for_minutes_ends_by_itself(self):
        mac = self.mac()
        db = mac.darkbloom
        t0 = mac.clock.now
        self.assertIsNone(mac.ui_battery_pause(command='pause', minutes=3))
        mac.run(60, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertAlmostEqual(self.card(mac)['until'], t0 + 180, delta=2)
        mac.run(150, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(db.holds, {})
        self.assertIsNone(self.pause.memory['user'])

    def test_pause_now_for_a_day_at_most(self):
        mac = self.mac()
        t0 = mac.clock.now
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        self.assertAlmostEqual(self.pause.memory['user']['until'], t0 + 24 * 3600, delta=2)

    def test_pause_now_survives_power_changes(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        self.unplug(mac, 60)
        self.plugin(mac, 60)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(self.pause.memory['pause']['by'], 'user')

    def test_resume_now_on_battery_serves_until_the_power_source_changes(self):
        mac = self.mac()
        db = mac.darkbloom
        self.paused(mac)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        mac.run(60, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(db.holds, {})
        self.assertTrue(self.card(mac)['servingOnBattery'])
        self.assertIn('because you resumed', self.card(mac)['detail'])
        holds = len(hold_calls(db, 'hold'))
        mac.run(30 * MINUTE, step=15)
        self.assertEqual(
            len(hold_calls(db, 'hold')), holds, 'paused again on the same battery stretch'
        )
        self.assertTrue(db.admits(db.proc))
        # A flicker of power does not end it; power for 10 seconds does, and the next stretch of
        # battery pauses again.
        self.plugin(mac, 5)
        self.unplug(mac, 90)
        self.assertIsNone(self.pause.memory['pause'])
        self.plugin(mac, 30)
        self.assertIsNone(self.pause.memory['override'])
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')

    def test_resume_now_off_battery_with_nothing_paused_changes_nothing(self):
        mac = self.mac()
        self.on(mac)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        self.assertIsNone(self.pause.memory['override'])
        self.assertEqual(mac.darkbloom.hold_calls, [])

    def test_a_darkbloom_started_after_the_unplugging_is_the_owners_to_serve(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 5)
        self.assertEqual(db.user_run('restart').returncode, 0)
        mac.run(150, step=5)
        self.assertEqual(hold_calls(db, 'hold'), [])
        self.assertEqual(self.pause.memory['override']['why'], 'started')
        self.assertTrue(db.admits(db.proc))
        self.assertTrue(self.card(mac)['servingOnBattery'])
        self.assertIn('Darkbloom was started', self.card(mac)['detail'])

    def test_a_hold_released_in_terminal_ends_the_pause_for_this_stretch_of_battery(self):
        mac = self.mac()
        db = mac.darkbloom
        self.paused(mac)
        self.assertEqual(db.user_run('addon', 'release').returncode, 0)
        mac.run(60, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(self.pause.memory['override']['why'], 'outside')
        self.assertEqual(db.holds, {})
        self.assertEqual(self.card(mac)['last']['what'], 'ended')
        self.assertIn('ended outside BloomGauge', self.card(mac)['detail'])
        holds = len(hold_calls(db, 'hold'))
        mac.run(10 * MINUTE, step=15)
        self.assertEqual(len(hold_calls(db, 'hold')), holds)

    def test_a_restart_of_the_provider_keeps_the_hold_and_the_pause(self):
        mac = self.mac()
        db = mac.darkbloom
        self.paused(mac)
        self.assertEqual(db.user_run('restart').returncode, 0)
        mac.run(120, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(list(db.holds), ['operator'])
        self.assertFalse(db.admits(db.proc))
        self.assertEqual(db.proc.warm, {})

    def test_a_provider_that_stops_for_good_under_a_hold_ends_the_pause(self):
        mac = self.mac()
        db = mac.darkbloom
        self.paused(mac)
        db.holds.clear()
        db.user_run('stop')
        mac.run(5 * MINUTE, step=15)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(self.card(mac)['last']['what'], 'ended')

    def test_it_never_pauses_a_darkbloom_you_stopped(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        mac.run(60, step=15)
        self.unplug(mac, 10 * MINUTE)
        self.plugin(mac, 10 * MINUTE)
        self.assertEqual(db.hold_calls, [])
        self.assertIsNone(self.pause.memory['pause'])
        self.assertFalse(db.running())
        self.assertEqual(provider_commands(mac, 0).count('start'), 0)


class AddonHoldTest(PauseTest):
    """A Darkbloom add-on (the Sandbox) holds the Mac: BloomGauge leaves its hold alone."""

    hold = True
    SANDBOX = 'io.darkbloom.sandbox'

    def test_an_addon_hold_is_left_alone_and_stops_every_automatic_command(self):
        mac = self.mac()
        db = mac.darkbloom
        self.manager_on(mac)
        self.on(mac)
        since = mac.clock.now
        db.hold_addon(self.SANDBOX, 600, lock=True)
        self.unplug(mac, 5 * MINUTE)
        self.assertEqual(hold_calls(db, 'hold'), [], 'BloomGauge added a hold beside the add-on')
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(self.pause.holds())
        self.assertEqual(self.scope(mac), 'stopped')
        self.assertEqual(self.who(mac), 'addon')
        # Sandbox-safe (Oct 30): a Sandbox hold says so in words; any other add-on as before.
        self.assertIn('Darkbloom Sandbox is running a job', mac.control_view()['keepEarning']['detail'])
        self.assertIn('add-on', self.card(mac)['blocker'])
        self.assertEqual(provider_commands(mac, since), [])
        self.assertEqual(base.reloads(mac, since), [])
        self.assertIsNone(mac.app.manager.dark_since)
        [stop] = [d for _, _, _, d in mac.events(('user-stop',)) if True][-1:]
        self.assertEqual(guardian_report.who_of('user-stop', stop, 'you'), 'darkbloom')

    def test_when_the_addon_lets_go_the_battery_pause_comes_in_and_the_model_comes_back_on_power(
        self,
    ):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        db.hold_addon(self.SANDBOX, 600, lock=True)
        mac.run(60, step=5)
        self.assertTrue(self.pause.holds())
        del db.holds[self.SANDBOX]
        mac.run(120, step=5)
        self.assertFalse(self.pause.holds())
        self.assertTrue(mac.run(300, until=lambda: GEMMA in db.proc.warm and db_ready(mac)))

    def test_the_model_comes_back_when_an_addon_that_held_the_mac_lets_go(self):
        mac = self.mac()
        db = mac.darkbloom
        body = {'action': 'keep-earning', 'requestId': str(uuid.uuid4()), 'enabled': False}
        mac.app.automatic_control.action(body, 'mac')  # nothing else would load it
        db.hold_addon(self.SANDBOX, 600, lock=True)
        mac.run(5 * MINUTE, step=15)
        self.assertEqual(db.proc.warm, {})
        del db.holds[self.SANDBOX]
        self.assertTrue(
            mac.run(600, until=lambda: GEMMA in db.proc.warm and db_ready(mac), step=15)
        )

    def test_resuming_never_releases_an_addons_hold(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        db.hold_addon(self.SANDBOX, 600, lock=True)
        self.plugin(mac, 6 * MINUTE)
        self.assertIsNone(self.pause.memory['pause'], 'the pause was never finished')
        self.assertEqual(hold_calls(db, 'release'), [])
        self.assertTrue(all('--force' not in c[1] for c in db.hold_calls))
        self.assertIn(self.SANDBOX, db.holds)  # still the add-on's
        self.assertIn('add-on', self.card(mac)['last']['detail'])
        # The model is not loaded beside the add-on's VMs.
        self.assertEqual(db.proc.warm, {})
        del db.holds[self.SANDBOX]
        self.assertTrue(mac.run(600, until=lambda: GEMMA in db.proc.warm and db_ready(mac)))

    def test_a_release_is_not_sent_while_an_addon_holds_the_machine_lock(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        db.hold_addon(self.SANDBOX, 600, lock=True)
        mac.run(10, step=5)
        before = len(db.hold_calls)
        ok, _ = self.pause.do_release({'by': 'battery', 'how': 'hold'}, mac.raw())
        self.assertTrue(ok)
        self.assertEqual(len(db.hold_calls), before)


class HoldFailureTest(PauseTest):
    """A hold or a release that does not take must leave Darkbloom serving."""

    hold = True

    def test_a_release_that_keeps_failing_is_covered_by_the_lease(self):
        mac = self.mac()
        db = mac.darkbloom
        real = db.addon_command

        def command(argv, args, kwargs):
            if args[:1] == ['release']:
                db.hold_calls.append((mac.clock.time(), 'release', 'refused'))
                return db.fail(argv, kwargs, 1, 'Error: the provider is busy.')
            return real(argv, args, kwargs)

        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        db.addon_command = command
        self.plugin(mac, 60)
        self.assertEqual(self.pause.memory['pause']['stage'], 'resuming')
        self.assertIn('busy', self.card(mac)['failure'] or '')
        # No renewal goes out any more, so Darkbloom's lease runs out within LEASE_SECONDS.
        self.assertTrue(mac.run(180, until=lambda: db.holds == {}, step=5), db.holds)
        self.assertTrue(mac.run(60, until=lambda: self.pause.memory['pause'] is None, step=5))
        self.assertTrue(db.admits(db.proc))
        self.assertGreaterEqual(len(hold_calls(db, 'release')), 3)

    def test_a_hold_that_never_takes_is_given_up_and_darkbloom_keeps_serving(self):
        mac = self.mac()
        db = mac.darkbloom
        real = db.addon_command

        def command(argv, args, kwargs):
            if args[:1] == ['hold']:
                db.hold_calls.append((mac.clock.time(), 'hold', 'refused'))
                return db.fail(argv, kwargs, 1, 'Error: no.')
            return real(argv, args, kwargs)

        db.addon_command = command
        self.on(mac)
        self.unplug(mac, 5 * MINUTE)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(len(hold_calls(db, 'hold')), gp.HOLD_TRIES)
        self.assertTrue(db.admits(db.proc))
        self.assertFalse(self.pause.holds())
        self.assertEqual(self.card(mac)['last']['ok'], False)
        self.assertIn('keeps serving', self.card(mac)['last']['detail'])
        # It does not try again on this stretch of battery, but does on the next.
        self.plugin(mac, 30)
        self.unplug(mac, 100)
        self.assertGreater(len(hold_calls(db, 'hold')), gp.HOLD_TRIES)

    def test_a_hold_that_exits_fine_but_never_shows_is_a_failed_hold(self):
        mac = self.mac()
        db = mac.darkbloom
        db.addon_command = lambda argv, args, kwargs: db.done(
            argv, kwargs, ''
        )  # says nothing, does nothing
        self.on(mac)
        self.unplug(mac, 9 * MINUTE)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(db.admits(db.proc))
        self.assertEqual(self.card(mac)['last']['ok'], False)

    def test_a_cli_that_does_not_serve_holds_falls_back_to_a_stop(self):
        mac = self.mac()
        db = mac.darkbloom
        unsupported = []

        def command(argv, args, kwargs):
            unsupported.append(mac.clock.time())
            return db.fail(
                argv, kwargs, 64, 'Error: The running provider does not serve add-on holds.'
            )

        db.addon_command = command
        self.on(mac)
        self.unplug(mac, 5 * MINUTE)
        self.assertEqual(len(unsupported), 1, 'it asked again')
        self.assertEqual(self.pause.memory['pause']['how'], 'stop')
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(provider_commands(mac, 0), ['stop'])
        self.plugin(mac, 3 * MINUTE)
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))

    def test_bloomgauge_quitting_under_a_hold_leaves_the_lease_to_run_out(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(list(db.holds), ['operator'])
        quit_at = mac.clock.now
        mac.app.stop.set()
        mac.sleep(gp.LEASE_SECONDS + 20)
        self.assertEqual(db.holds, {}, 'the hold outlived the lease')
        self.assertTrue(db.admits(db.proc))
        self.assertLess(mac.clock.now - quit_at, gp.LEASE_SECONDS + 30)

    def test_reopening_on_power_after_a_quit_under_a_hold_finishes_the_resume(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        mac.app.stop.set()
        mac.plug(True)
        mac.sleep(60)
        app = mac.launch()
        self.pause = app.pause_on_battery
        self.assertIsNotNone(self.pause.memory['pause'], 'the pause did not survive the relaunch')
        mac.run(120, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(db.holds, {})
        self.assertTrue(db.admits(db.proc))

    def test_reopening_on_battery_after_a_quit_holds_again(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        mac.app.stop.set()
        mac.sleep(gp.LEASE_SECONDS + 30)
        self.assertEqual(db.holds, {})
        app = mac.launch()
        self.pause = app.pause_on_battery
        mac.run(120, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(list(db.holds), ['operator'])

    def test_a_hold_put_back_after_a_sleep_on_battery_is_not_read_as_released(self):
        # Nov 9: the lease ran out while the Mac slept, the hold was put back, and the look the
        # finished command woke still had daemon-state from before it: "released outside".
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        mac.sleep(gp.LEASE_SECONDS + 30)  # asleep on battery, the app not quit
        self.assertEqual(db.holds, {})
        for _ in range(12):
            mac.clock.now += 5
            self.pause.tick(mac.clock.now)
            mac.join()
            if self.pause.outcome is not None:
                break
        self.assertEqual(list(db.holds), ['operator'])
        self.assertIsNone(gp.operator_hold(gp.holds_of(mac.app.raw)))  # not re-read yet
        self.pause.tick(mac.clock.now)  # the look the finished command wakes
        self.assertEqual(self.stage(), 'paused')
        self.assertIsNone(self.pause.memory['override'])
        mac.run(300, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(list(db.holds), ['operator'])
        self.assertFalse(db.admits(db.proc))
        self.assertNotIn('placedAt', self.pause.memory['pause'])

    def test_a_release_outside_right_after_the_hold_was_put_back_still_ends_the_pause(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        mac.sleep(gp.LEASE_SECONDS + 30)
        mac.run(20, step=5)
        self.assertEqual(list(db.holds), ['operator'])
        db.holds.clear()  # the owner's own `darkbloom addon release`
        mac.run(gp.RENEW_SECONDS + 30, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(db.holds, {})

    def test_a_pause_stands_across_a_relaunch(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        app = mac.launch()
        self.pause = app.pause_on_battery
        self.assertTrue(self.pause.holds())
        mac.run(20, step=5)
        self.assertEqual(self.scope(mac), 'stopped')
        mac.run(5 * MINUTE, step=15)
        self.assertEqual(list(db.holds), ['operator'])
        self.assertEqual(self.stage(), 'paused')


class StopPauseTest(PauseTest):
    """Darkbloom 0.10.3 has no hold: the pause is a stop, the way back a start."""

    hold = False

    def switched(self, mac, model):
        """`darkbloom switch --model` (as a pick or the Manager sends it on 0.9.10 and later):
        the running models change, the launch agent's --model does not."""
        result = mac.darkbloom.user_run('switch', '--model', model)
        self.assertEqual(result.returncode, 0, result.stderr)
        ready = lambda: served(mac) == model and db_ready(mac)
        self.assertTrue(mac.run(15 * MINUTE, until=ready))

    def test_the_card_says_this_darkbloom_stops_and_starts(self):
        mac = self.mac()
        card = self.card(mac)
        self.assertEqual(card['method'], 'stop')

    def test_unplugging_stops_after_2_minutes_and_plugging_in_starts_again(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        t0 = mac.clock.now
        self.unplug(mac, 100)
        self.assertEqual(provider_commands(mac, t0), [], 'stopped before the 2-minute debounce')
        self.unplug(mac, 60)
        self.assertEqual(provider_commands(mac, t0), ['stop'])
        self.assertEqual(self.stage(), 'paused')
        self.assertFalse(db.running())
        self.assertEqual(self.scope(mac), 'stopped')
        self.assertIn('Paused on battery', self.card(mac)['detail'])
        self.plugin(mac, 40)
        self.assertEqual(provider_commands(mac, t0), ['stop', 'start'])
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))
        self.assertIsNone(self.pause.memory['pause'])
        [start] = [argv for _, argv in db.commands if len(argv) > 1 and argv[1] == 'start']
        self.assertIn(GEMMA, start)  # the model it served before the pause
        self.assertEqual(self.card(mac)['last']['what'], 'resumed')

    def test_a_cable_out_for_under_2_minutes_stops_nothing(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 110)
        self.plugin(mac, 120)
        self.assertEqual(provider_commands(mac, 0), [])
        self.assertTrue(db_ready(mac))

    def test_pause_now_stops_at_once_and_resume_now_starts(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        self.assertEqual(provider_commands(mac, 0), ['stop'])
        self.assertEqual(self.stage(), 'paused')
        detail = self.card(mac)['detail']
        self.assertTrue(detail.startswith('Paused by you since '), detail)
        self.assertIn('Darkbloom is stopped.', detail)
        self.assertNotIn('plugged in', detail)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))
        self.assertEqual(provider_commands(mac, 0), ['stop', 'start'])

    def test_pause_now_when_darkbloom_is_not_running_is_refused(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_provider('provider-stop'))
        mac.run(60, step=15)
        refused = mac.ui_battery_pause(command='pause')
        self.assertIn('isn’t running', refused)
        self.assertIsNone(self.pause.memory['pause'])

    def test_a_darkbloom_you_stopped_is_never_started_by_the_pause(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        mac.run(60, step=15)
        self.unplug(mac, 10 * MINUTE)
        self.plugin(mac, 10 * MINUTE)
        self.assertFalse(db.running())
        self.assertEqual(provider_commands(mac, 0), ['stop'])  # your stop, and nothing else
        self.assertIsNone(self.pause.memory['pause'])

    def test_a_start_that_fails_twice_is_tried_again_and_nobody_is_told(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 150)
        starts = fail_next(db, 'start_command', 1)
        restarts = fail_next(db, 'restart_command', 1)
        self.plugin(mac, 20)
        self.assertTrue(mac.run(900, until=lambda: db_ready(mac), step=15))
        mac.run(60, step=5)
        self.assertEqual((len(starts), len(restarts)), (1, 1))
        self.assertEqual(self.pause.memory['notices'], [])
        self.assertIsNone(self.pause.memory['pause'])

    def test_a_start_that_keeps_failing_is_told_after_three_and_never_given_up(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 150)
        failed = fail_next(db, 'start_command', 99, message='Error: could not start.')
        failed_restarts = fail_next(db, 'restart_command', 99, message='Error: could not restart.')
        self.plugin(mac, 40 * MINUTE)
        self.assertGreaterEqual(len(failed) + len(failed_restarts), 6)
        [notice] = self.pause.memory['notices']
        self.assertEqual(notice['title'], 'BloomGauge · Darkbloom did not start')
        self.assertEqual(self.stage(), 'resuming')
        self.assertIn('keeps trying', notice['body'])
        self.assertIn('tries again at', self.card(mac)['detail'])
        self.assertIn('refused to start', self.card(mac)['failure'])  # in words, not a traceback
        # The ladder slows down: never more than 4 commands in 10 minutes (the gate's storm line).
        times = sorted(failed + failed_restarts)
        self.assertLessEqual(gate.meters.most_in_window(times, 10 * MINUTE), 4)
        # The cause clears and the next attempt starts it.
        db.start_command = type(db).start_command.__get__(db)
        db.restart_command = type(db).restart_command.__get__(db)
        self.assertTrue(mac.run(30 * MINUTE, until=lambda: db_ready(mac), step=15))
        self.assertIsNone(self.pause.memory['pause'])

    def test_a_start_refused_because_darkbloom_is_busy_is_tried_again(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 150)
        real = mac.app.restart_same
        refused = []

        def restart_same(*args, **kwargs):
            if not refused:
                refused.append(mac.clock.time())
                raise autopilot.DarkbloomBusy('update')
            return real(*args, **kwargs)

        mac.app.restart_same = restart_same
        self.plugin(mac, 20)
        self.assertEqual(self.stage(), 'resuming')
        self.assertIn('busy with an update', self.card(mac)['failure'])
        self.assertTrue(mac.run(900, until=lambda: db_ready(mac), step=15))
        self.assertEqual(len(refused), 1)

    def test_resume_starts_the_models_served_before_the_pause_not_the_launch_agents(self):
        """Oct 27, Andrew's Mac: Qwen 3.5 9B came by `darkbloom switch`, which leaves the launch
        agent's --model alone. Resume now started the launch agent's model instead, and the
        Manager took it for home. The start names what was serving when the pause began."""
        mac = self.mac()
        db = mac.darkbloom
        self.switched(mac, QWEN)
        agent = db.plist()['ProgramArguments']
        self.assertIn(GEMMA, agent, 'the switch rewrote the launch agent: no stale model to test')
        t0 = mac.clock.now
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(self.pause.memory['pause']['model'], QWEN)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        self.assertTrue(mac.run(300, until=lambda: db_ready(mac)))
        [start] = [argv for at, argv in db.commands if at >= t0 and argv[1:2] == ['start']]
        self.assertIn(QWEN, start)
        self.assertNotIn(GEMMA, start)
        self.assertEqual(served(mac), QWEN)
        self.assertEqual(provider_commands(mac, t0), ['stop', 'start'])

    def test_every_second_try_names_the_models_served_before_the_pause_too(self):
        """A `darkbloom restart` would follow the stale launch agent, so with a known model the
        second way back is the same start again."""
        mac = self.mac()
        db = mac.darkbloom
        self.switched(mac, QWEN)
        t0 = mac.clock.now
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        fail_next(db, 'start_command', 1)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        self.assertTrue(mac.run(600, until=lambda: db_ready(mac)))
        self.assertEqual(provider_commands(mac, t0), ['stop', 'start', 'start'])
        starts = [argv for at, argv in db.commands if at >= t0 and argv[1:2] == ['start']]
        self.assertTrue(starts and all(QWEN in argv for argv in starts), starts)
        self.assertEqual(served(mac), QWEN)

    def test_after_three_failed_starts_of_those_models_darkbloom_restart_is_tried(self):
        """Earning on the launch agent's model beats not earning: the fourth try is a restart."""
        mac = self.mac()
        db = mac.darkbloom
        self.switched(mac, QWEN)
        t0 = mac.clock.now
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        fail_next(db, 'start_command', 3)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        self.assertTrue(mac.run(30 * MINUTE, until=lambda: db_ready(mac)))
        kinds = provider_commands(mac, t0)
        self.assertEqual(kinds, ['stop', 'start', 'start', 'start', 'restart'])
        starts = [argv for at, argv in db.commands if at >= t0 and argv[1:2] == ['start']]
        self.assertEqual(len(starts), 3)
        self.assertTrue(all(QWEN in argv and GEMMA not in argv for argv in starts), starts)

    def test_a_launch_agent_it_cannot_read_at_resume_still_starts_darkbloom_at_once(self):
        """No options to build a start from: `darkbloom restart` on the first try, not three
        failed starts and a false alert."""
        mac = self.mac()
        db = mac.darkbloom
        self.switched(mac, QWEN)
        t0 = mac.clock.now
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        control = mac.app.provider_control
        with mock.patch.object(control, 'inspect', side_effect=ValueError('unreadable')):
            self.assertIsNone(mac.ui_battery_pause(command='resume'))
            self.assertTrue(mac.run(5 * MINUTE, until=lambda: db_ready(mac)))
        self.assertEqual(provider_commands(mac, t0), ['stop', 'restart'])
        self.assertFalse(self.pause.memory.get('pause'))

    def test_every_second_try_uses_darkbloom_restart(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 150)
        fail_next(db, 'start_command', 1)
        self.plugin(mac, 3 * MINUTE)
        kinds = provider_commands(mac, 0)
        self.assertEqual(kinds[:3], ['stop', 'start', 'restart'])

    def test_a_start_that_exits_fine_but_brings_nothing_up_is_tried_again(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 150)
        real = db.start_command
        calls = []

        def command(argv, args, kwargs):
            calls.append(mac.clock.time())
            if len(calls) == 1:
                return db.done(argv, kwargs, 'Provider started.\n')  # and nothing runs
            return real(argv, args, kwargs)

        db.start_command = command
        self.plugin(mac, 10)
        self.assertTrue(mac.run(15 * MINUTE, until=lambda: db_ready(mac), step=15))
        mac.run(60, step=5)
        self.assertGreaterEqual(len(provider_commands(mac, 0)), 3)
        self.assertIsNone(self.pause.memory['pause'])

    def test_a_stop_that_fails_is_given_up_after_three_and_darkbloom_keeps_serving(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        failed = fail_next(db, 'stop_command', 99, message='Error: stop failed.')
        self.unplug(mac, 15 * MINUTE)
        self.assertEqual(len(failed), gp.STOP_TRIES)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(db.running() and db.admits(db.proc))
        self.assertFalse(self.card(mac)['last']['ok'])
        self.assertEqual(self.pause.memory['override']['why'], 'failed')
        self.assertIn('could not pause Darkbloom', self.card(mac)['detail'])
        self.assertFalse(self.pause.holds())

    def test_a_stop_that_exits_fine_but_leaves_darkbloom_serving_is_a_failed_stop(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        db.stop_command = lambda argv, kwargs, *rest: db.done(argv, kwargs, '')
        self.unplug(mac, 15 * MINUTE)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(db.running() and db.admits(db.proc))
        self.assertFalse(self.card(mac)['last']['ok'])

    def test_a_darkbloom_started_from_outside_while_paused_ends_the_pause(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 170)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(db.user_run('restart').returncode, 0)
        mac.run(120, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(self.pause.memory['override']['why'], 'outside')
        self.assertEqual(provider_commands(mac, 0), ['stop'])  # BloomGauge did not stop it again
        self.assertTrue(db.running())

    def test_reopening_on_power_with_a_stopped_darkbloom_finishes_the_resume(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 170)
        self.assertFalse(db.running())
        mac.app.stop.set()
        mac.plug(True)
        mac.sleep(120)
        app = mac.launch()
        self.pause = app.pause_on_battery
        self.assertTrue(self.pause.holds(), 'the pause did not survive the relaunch')
        self.assertTrue(mac.run(600, until=lambda: db_ready(mac), step=15))
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(provider_commands(mac, 0), ['stop', 'start'])

    def test_reopening_on_battery_with_a_stopped_darkbloom_stays_paused(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 170)
        mac.app.stop.set()
        mac.sleep(120)
        app = mac.launch()
        self.pause = app.pause_on_battery
        mac.run(10 * MINUTE, step=15)
        self.assertEqual(self.stage(), 'paused')
        self.assertFalse(db.running())
        self.assertEqual(provider_commands(mac, 0), ['stop'])

    def test_the_manager_and_the_guardian_leave_a_stopped_darkbloom_alone(self):
        mac = self.mac()
        self.manager_on(mac)
        self.on(mac)
        since = mac.clock.now
        self.unplug(mac, 40 * MINUTE)
        self.assertEqual(provider_commands(mac, since), ['stop'])
        self.assertEqual(mac.app.state['mode'], 'demand')
        self.assertIsNone(mac.app.manager.dark_since)
        self.plugin(mac, 30)
        self.assertTrue(mac.run(600, until=lambda: db_ready(mac)))
        self.assertEqual(provider_commands(mac, since), ['stop', 'start'])

    def test_the_week_names_the_start_after_a_pause_as_bloomgauges(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 170)
        self.plugin(mac, 60)
        events = [
            (at, kind, model, detail) for at, kind, model, detail in mac.events(('guardian',))
        ]
        evidence = guardian_report.command_evidence(events)
        self.assertEqual([(who, what) for _, who, what, _ in evidence], [('bloomgauge', 'resume')])
        stops = guardian_report.user_stops(mac.events(('user-stop',)))
        self.assertEqual(stops, [], 'a pause on battery was counted as your stop')

    def test_the_start_after_pause_now_is_yours(self):
        mac = self.mac()
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(60, step=5)
        self.assertIsNone(mac.ui_battery_pause(command='resume'))
        mac.run(60, step=5)
        events = [
            (at, kind, model, detail) for at, kind, model, detail in mac.events(('guardian',))
        ]
        evidence = guardian_report.command_evidence(events)
        self.assertEqual([(who, what) for _, who, what, _ in evidence], [('you', 'resume')])

    def test_the_words_the_report_reads_are_the_words_the_controller_writes(self):
        self.assertEqual(set(gp.RESUME_EVENT.values()), set(guardian_report.PAUSE_STARTS))
        for by, text in gp.RESUME_EVENT.items():
            self.assertEqual(
                guardian_report.PAUSE_STARTS[text], {'battery': 'bloomgauge', 'user': 'you'}[by]
            )
        for by, hows in gp.LOG_TEXT.items():
            for text in hows.values():
                who = guardian_report.who_of('user-stop', text, 'you')
                self.assertEqual(who, 'bloomgauge' if by == 'battery' else 'you', text)
        self.assertTrue(guardian_report.TURNED.match('Pause on battery turned on from the Mac.'))


class ShortcutsTest(PauseTest):
    """The Shortcuts folder: files named pause and resume (an inbox for the Shortcuts app)."""

    hold = True

    def put(self, mac, name, text='', age=0, mode=0o600):
        path = self.pause.inbox() / name
        path.write_text(text)
        os.chmod(path, mode)
        os.utime(path, (mac.clock.now - age, mac.clock.now - age))
        return path

    def status(self):
        return (self.pause.inbox() / gp.STATUS_FILE).read_text()

    def test_the_folder_is_private_and_next_to_the_history(self):
        mac = self.mac()
        folder = self.pause.inbox()
        # A Mac's tmp folder is a symlink (/var to /private/var): compare resolved paths.
        self.assertEqual(folder.resolve(), (mac.home / 'Shortcuts').resolve())
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.card(mac)['folder'], str(folder))

    def test_a_pause_file_pauses_and_a_resume_file_resumes(self):
        mac = self.mac()
        db = mac.darkbloom
        mac.run(15, step=5)
        self.assertEqual(self.status(), 'serving\n')
        path = self.put(mac, 'pause')
        mac.run(60, step=5)
        self.assertFalse(path.exists(), 'the file was left in the folder')
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(self.pause.memory['user']['source'], 'shortcuts')
        self.assertEqual(self.status(), 'paused\n')
        self.assertEqual(list(db.holds), ['operator'])
        self.put(mac, 'resume.txt')
        mac.run(60, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(self.status(), 'serving\n')
        self.assertEqual(db.holds, {})

    def test_a_number_in_the_pause_file_is_minutes(self):
        mac = self.mac()
        t0 = mac.clock.now
        self.put(mac, 'pause.txt', '30\n')
        mac.run(30, step=5)
        self.assertAlmostEqual(self.pause.memory['user']['until'], t0 + 30 * 60, delta=10)
        self.assertFalse(self.pause.memory['user']['open'])

    def test_a_pause_file_with_no_sensible_number_is_an_open_pause(self):
        mac = self.mac()
        self.put(mac, 'pause.txt', 'for lunch')
        mac.run(30, step=5)
        self.assertTrue(self.pause.memory['user']['open'])
        mac.ui_battery_pause(command='resume')
        self.put(mac, 'pause.txt', '99999')
        mac.run(30, step=5)
        self.assertTrue(self.pause.memory['user']['open'])

    def test_what_does_not_belong_in_the_folder_is_not_obeyed(self):
        mac = self.mac()
        folder = self.pause.inbox()
        outside = mac.home / 'elsewhere'
        outside.write_text('')
        (folder / 'pause').symlink_to(outside)  # a link is not the owner's file
        self.put(mac, 'pause.txt', 'x' * 65)  # larger than a command ever is
        old = self.put(
            mac, 'PAUSE.TXT', '', age=gp.INBOX_MAX_AGE + 30
        )  # waited while BloomGauge was closed
        self.put(mac, 'pause-me', '')
        (folder / 'resume').mkdir()
        mac.run(60, step=5)
        self.assertIsNone(self.pause.memory['user'])
        self.assertIsNone(self.pause.memory['pause'])
        self.assertTrue(outside.exists())
        self.assertFalse((folder / 'pause').exists(), 'a link was left to be read again')
        self.assertFalse(old.exists())
        self.assertTrue((folder / 'pause-me').exists())  # not ours to delete

    def test_a_file_owned_by_someone_else_is_not_obeyed(self):
        mac = self.mac()
        path = self.put(mac, 'pause')
        try:
            os.chown(path, 12345, 12345)
        except OSError:
            self.skipTest('cannot change the owner here')
        mac.run(30, step=5)
        self.assertIsNone(self.pause.memory['user'])

    def test_a_resume_file_is_resume_now(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        self.put(mac, 'resume')
        mac.run(60, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(self.pause.memory['override']['why'], 'resume')

    def test_the_status_says_not_running_and_resuming(self):
        mac = self.mac()
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        self.plugin(mac, 20)
        self.assertIn(self.status(), ('resuming\n', 'serving\n'))
        mac.run(60, step=5)
        self.assertEqual(self.status(), 'serving\n')
        db.user_run('stop')
        mac.run(60, step=5)
        self.assertEqual(self.status(), 'not running\n')

    def test_no_folder_means_no_shortcuts_and_nothing_else_breaks(self):
        mac = self.mac()
        self.pause.inbox_dir = None
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        self.assertIsNone(self.card(mac)['folder'])


class ActionTest(PauseTest):
    """What the Control card and the phone may send, and the receipts that make a retry safe."""

    hold = True

    def send(self, **data):
        data.setdefault('action', 'battery-pause')
        data.setdefault('requestId', str(uuid.uuid4()))
        return self.pause.action(data, 'mac')

    def refused(self, **data):
        with self.assertRaises(ValueError) as caught:
            self.send(**data)
        return str(caught.exception)

    def test_only_these_bodies_are_taken(self):
        self.mac()
        self.assertIn('Unsupported', self.refused(action='keep-loaded', enabled=True))
        self.assertIn('takes on or off', self.refused(enabled='yes'))
        self.assertIn('takes on or off', self.refused(enabled=1))
        self.assertIn('Choose Pause or Resume', self.refused(command='stop'))
        self.assertIn('takes on or off, or Pause', self.refused())
        self.assertIn('takes on or off, or Pause', self.refused(enabled=True, command='pause'))
        self.assertIn('takes on or off, or Pause', self.refused(enabled=True, extra=1))
        self.assertIn('valid request ID', self.refused(enabled=True, requestId='not-a-uuid'))
        self.assertIn('valid request ID', self.refused(enabled=True, requestId=None))
        for minutes in (0, -5, 1441, 2.5, '30', True, None):
            self.assertIn(
                'Pause takes 1 to 1440 minutes', self.refused(command='pause', minutes=minutes)
            )
        self.assertIn('Pause takes 1 to 1440 minutes', self.refused(command='resume', minutes=5))
        self.assertIsNone(self.pause.memory['user'])

    def test_a_retried_request_answers_again_without_acting_twice(self):
        mac = self.mac()
        request = str(uuid.uuid4())
        first = self.send(enabled=True, requestId=request)
        self.assertTrue(first['enabled'])
        self.assertIsNone(
            self.send(command='pause', requestId=str(uuid.uuid4()), minutes=5) and None
        )
        before = dict(self.pause.memory['user'])
        again = self.send(enabled=True, requestId=request)
        self.assertEqual(again['enabled'], True)
        events = [d for _, _, _, d in mac.events(('guardian',)) if 'turned on' in d]
        self.assertEqual(len(events), 1)
        self.assertEqual(self.pause.memory['user'], before)

    def test_a_request_id_cannot_be_reused_for_another_action(self):
        self.mac()
        request = str(uuid.uuid4())
        self.send(enabled=True, requestId=request)
        self.assertIn('already used', self.refused(enabled=False, requestId=request))
        self.assertTrue(self.pause.view()['enabled'])

    def test_receipts_are_kept_for_32_requests_and_survive_a_relaunch(self):
        mac = self.mac()
        for _ in range(40):
            self.send(enabled=True)
        self.assertEqual(len(self.pause.memory['requests']), gp.REQUESTS_KEPT)
        last = self.pause.memory['requests'][-1]['id']
        app = mac.launch()
        self.pause = app.pause_on_battery
        self.assertEqual(self.pause.memory['requests'][-1]['id'], last)
        self.assertEqual(self.pause.view()['lastRequestId'], last)

    def test_the_switch_is_remembered_and_says_where_it_was_turned(self):
        mac = self.mac()
        self.pause.action(
            {'action': 'battery-pause', 'requestId': str(uuid.uuid4()), 'enabled': True}, 'phone'
        )
        saved = mac.app.state[gp.SETTING]
        self.assertEqual((saved['enabled'], saved['source']), (True, 'phone'))
        events = [d for _, _, _, d in mac.events(('guardian',))]
        self.assertIn('Pause on battery turned on from the phone.', events)
        app = mac.launch()
        self.assertTrue(app.pause_on_battery.view()['enabled'])
        self.assertTrue(gp.enabled(app.state))

    def test_turning_the_switch_off_forgets_a_resume_now(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 90)
        mac.ui_battery_pause(command='resume')
        mac.run(30, step=5)
        self.assertIsNotNone(self.pause.memory['override'])
        self.assertIsNone(mac.ui_battery_pause(enabled=False))
        self.assertIsNone(self.pause.memory['override'])

    def test_a_failed_save_leaves_the_switch_as_it_was(self):
        mac = self.mac()
        with mock.patch.object(type(mac.app), 'save', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.send(enabled=True)
        self.assertFalse(gp.enabled(mac.app.state))
        self.assertFalse(self.pause.view()['enabled'])

    def test_the_card_tells_what_it_will_do(self):
        mac = self.mac()
        self.on(mac)
        mac.run(20, step=5)
        card = self.card(mac)
        self.assertEqual(card['state'], 'ready')
        self.assertIn('plugged in', card['detail'])
        self.assertTrue(card['canPause'] and not card['canResume'] and not card['canKeepServing'])
        self.unplug(mac, 5)
        card = self.card(mac)
        self.assertIn('pauses Darkbloom at', card['detail'])
        self.assertTrue(card['canKeepServing'])
        self.unplug(mac, 90)
        card = self.card(mac)
        self.assertEqual((card['state'], card['by'], card['how']), ('paused', 'battery', 'hold'))
        self.assertTrue(card['canResume'] and not card['canPause'])
        self.assertIsNone(card['failure'])
        self.assertEqual(card['power'], 'battery')

    def test_the_card_explains_why_it_cannot_pause(self):
        mac = self.mac()
        self.on(mac)
        mac.darkbloom.hold_addon('io.darkbloom.sandbox', 600, lock=True)
        mac.run(20, step=5)
        card = self.card(mac)
        self.assertIn('add-on', card['blocker'])
        self.assertFalse(card['canPause'])
        self.assertIn('plugged in', card['detail'])  # on power there is nothing more to say
        self.unplug(mac, 90)
        card = self.card(mac)
        self.assertEqual(card['state'], 'ready')
        self.assertEqual(
            card['detail'], 'On battery. A Darkbloom add-on is holding the Mac already.'
        )

    def test_a_pause_now_that_cannot_start_says_it_is_waiting_and_starts_when_it_can(self):
        mac = self.mac()
        db = mac.darkbloom
        db.hold_addon('io.darkbloom.sandbox', 600, lock=True)
        mac.run(20, step=5)
        self.assertIsNone(mac.ui_battery_pause(command='pause'))
        mac.run(20, step=5)
        card = self.card(mac)
        self.assertEqual(card['state'], 'waiting')
        self.assertEqual(
            card['detail'], 'Pause now is waiting. A Darkbloom add-on is holding the Mac already.'
        )
        self.assertEqual(hold_calls(db, 'hold'), [])
        del db.holds['io.darkbloom.sandbox']
        mac.run(60, step=5)
        self.assertEqual(self.stage(), 'paused')
        self.assertEqual(self.card(mac)['by'], 'user')


class PowerReadingTest(PauseTest):
    """The telemetry helper's power source, and pmset when it has none."""

    hold = True

    def test_without_the_helper_pmset_decides(self):
        mac = self.mac()
        mac.power_helper = False
        db = mac.darkbloom
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        self.plugin(mac, 60)
        self.assertIsNone(self.pause.memory['pause'])
        self.assertEqual(db.holds, {})

    def test_a_stale_helper_reading_is_not_trusted(self):
        mac = self.mac()
        self.on(mac)
        mac.power_helper = False
        self.pause.note_power('Battery Power', mac.clock.now - 3600)  # an hour old
        mac.darkbloom.battery = False
        mac.run(120, step=5)
        self.assertIsNone(self.pause.memory['pause'])

    def test_unknown_power_never_pauses_and_ends_a_pause_after_3_minutes(self):
        mac = self.mac()
        self.on(mac)
        self.unplug(mac, 90)
        self.assertEqual(self.stage(), 'paused')
        mac.power_helper = False
        mac.app.on_ac_power = lambda: None  # pmset fails
        mac.run(gp.UNKNOWN_RESUME - 30, step=5)
        self.assertEqual(self.stage(), 'paused')
        mac.run(90, step=5)
        self.assertIsNone(self.pause.memory['pause'])
        mac.run(10 * MINUTE, step=15)
        self.assertIsNone(self.pause.memory['pause'], 'paused on power it could not read')

    def test_a_ups_counts_as_power(self):
        mac = self.mac()
        self.on(mac)
        for _ in range(10):
            self.pause.note_power('UPS Power', mac.clock.now)
            mac.run(15, step=5)
        self.assertIsNone(self.pause.memory['pause'])


class ScopeTest(unittest.TestCase):
    """guardian_modes.decide with a pause: the Guardian's scope is 'stopped', in the pause's words."""

    def test_a_pause_holds_every_automatic_command_in_its_own_words(self):
        paused = {
            'reason': 'Paused on battery.',
            'log': 'x',
            'how': 'hold',
            'by': 'battery',
            'since': 1.0,
        }
        for settings in ({'mode': 'demand'}, {'mode': 'observe'}):
            s = guardian_modes.decide(settings, paused=paused)
            self.assertEqual((s['scope'], s['reason']), ('stopped', 'Paused on battery.'))
            self.assertEqual(s['paused']['by'], 'battery')
        self.assertNotEqual(guardian_modes.decide({'mode': 'demand'})['scope'], 'stopped')

    def test_without_words_it_says_the_standard_ones(self):
        s = guardian_modes.decide({'mode': 'demand'}, paused={'by': 'battery'})
        self.assertEqual(s['reason'], guardian_modes.TEXT['paused'])


def db_ready(mac):
    return mac.darkbloom.earning_ready(mac.clock.now)


def served(mac):
    """The models the running Darkbloom advertises, as one selection key."""
    return selection_key(mac.raw().get('advertised_models'))


if __name__ == '__main__':
    unittest.main()
