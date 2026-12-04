"""1.64: the Manager changes models with `darkbloom switch` (Darkbloom 0.9.10+) instead of
`darkbloom start --model`: the same process and coordinator session keep running (no restart, no
new attestation), provider.toml's enabled_models follows, and a switch that fails is repaired.

The danger (Darkbloom source, provider-swift cf3c4510): a drain that outlasts `--timeout` ends
`timedOut` with admission still CLOSED, and `--timeout 0` with a request unfinished does the same
at once. So BloomGauge never sends 0, repeats a timed-out switch once (Darkbloom's own reconcile),
and falls back to the restart path after that.

Run from native/: TZ=America/Chicago python3 test_live_switch.py
"""

import subprocess
import unittest
import uuid
from unittest import mock

import autopilot
import manager
import optimizer
from fake_darkbloom import GEMMA, QWEN
from test_bug_matrix import BUSY, Regression

HOUR = 3600


def commands(mac, since, *names):
    """BloomGauge's own darkbloom calls since `since`: [(seconds after, argv)] for `names`."""
    return [
        (round(at - since), argv)
        for at, argv in mac.darkbloom.bloomgauge_commands(since)
        if argv[0] in names
    ]


def trial_home(mac):
    """Your 1-hour trial of Qwen from Gemma (a `start --model`), then the Manager's way home
    (a model change by its own move) until the trial ends. Returns when the trial is over and
    the Manager's way home is about to go out: the clock is a minute before it."""
    o = mac.app
    assert mac.ui_on() is None
    assert mac.run(20 * 60, until=mac.holding)
    mac.refresh_ui()
    view = o.manual_snapshot()
    body = {
        'action': 'select',
        'requestId': str(uuid.uuid4()),
        'model': QWEN,
        'expectedProvider': view['providerControl'].get('version') or '',
        'expectedSession': view.get('session') or '',
        'verifyRuntime': False,
        'trialHours': 1,
    }
    trip = lambda: (o.state.get('manager') or {}).get('excursion')
    # The trial's start is a `start --model` here; your pick goes by switch too since 1.65
    # (test_manual_live_switch.py), which would leave the launch agent as it was.
    with mock.patch.object(optimizer, 'MANUAL_LIVE_SWITCH', False):
        assert mac.act('select', lambda: o.manual_action(body, 'mac')) is None
        assert mac.run(20 * 60, until=lambda: trip() is not None)
    mac.run(manager.trial_until(trip()) - mac.clock.now - 60)


class LiveSwitchTests(Regression):
    def home(self, mac):
        return lambda: mac.raw().get('advertised_models') == [GEMMA] and mac.serving()

    def test_the_way_home_is_one_live_switch_in_the_same_session(self):
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        trial_home(mac)
        session = (mac.raw()['started_at'], mac.raw()['pid'])
        starts, restarts = len(db.starts), len(db.restarts)
        since = mac.clock.now
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        sent = commands(mac, since, 'start', 'switch', 'restart', 'stop')
        self.assertEqual(
            [argv for _, argv in sent], [['switch', '--model', GEMMA, '--timeout', '300']]
        )
        self.assertEqual((len(db.starts), len(db.restarts)), (starts, restarts))
        raw = mac.raw()
        self.assertEqual((raw['started_at'], raw['pid']), session)  # nothing restarted
        self.assertEqual(raw['advertised_models'], [GEMMA])
        self.assertEqual(db.read_config(None)['backend']['enabled_models'], [GEMMA])
        self.assertEqual(mac.events(('failed',)), [])
        self.assertNotIn('lastSwitchFailure', o.state)
        self.assertEqual(o.state['lastSwitchResult']['outcome'], 'switched')
        self.assertFalse(any('--force' in argv or '--timeout' in argv and argv[-1] == '0'
                             for _, argv in db.bloomgauge_commands(since)))  # fmt: skip
        # the one test request every move gets so Darkbloom measures the Mac, worded for a switch
        mac.run(600)
        probes = [e for e in mac.events(('switch-probe',)) if e[0] >= since]
        self.assertEqual(len(probes), 1, probes)
        self.assertTrue(probes[0][3].startswith('Switched to Gemma'), probes[0][3])
        words = [e[3] for e in mac.events(('switching',)) if e[0] >= since]
        self.assertTrue(any('without restarting Darkbloom' in w for w in words), words)
        self.assertEqual(mac.errors, [])

    def test_a_live_move_is_recorded_as_one_and_is_no_restart_in_the_budget(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        trial_home(mac)
        budget = getattr(o, 'guardian_budget', None)
        if budget is None:
            self.skipTest('no restart budget in this build')
        before = len(budget.state['attempts'])
        since = mac.clock.now
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        live = [a for a in budget.state['attempts'] if a.get('live') and a['at'] >= since]
        self.assertEqual(len(live), 1, budget.state['attempts'][before:])
        self.assertEqual(live[0]['action'], 'switch')
        view = budget.view(mac.clock.now)
        self.assertEqual(view['hour'], sum(1 for a in budget.state['attempts']
                                           if a['at'] > mac.clock.now - 3600 and not a.get('live')
                                           and a.get('kind') != 'manual'))  # fmt: skip
        self.assertFalse(budget.state['backoff'].get('retryAt', 0) > mac.clock.now)

    def test_the_switch_readout_has_no_restart_to_report(self):
        mac = self.mac(version='0.9.16')
        trial_home(mac)
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        view = mac.app.switch_readout_view(mac.raw(), mac.clock.now)
        rows = {row['id']: row for row in view['rows']}
        self.assertEqual((rows['cmd']['state'], rows['cmd']['detail'][:11]), ('ok', 'Switched in'))
        self.assertEqual(
            (rows['sess']['state'], rows['sess']['detail']), ('na', 'No restart needed')
        )
        self.assertEqual(
            [rows[r]['state'] for r in ('load', 'trust', 'roster', 'decode', 'done')], ['ok'] * 5
        )

    def switch_rows(self, mac):
        mac.refresh_ui()
        mac.run(120)
        mac.refresh_ui()
        return {r['id']: r for r in mac.app.manual_snapshot()['models']}

    def test_after_a_live_switch_the_launch_agent_is_stale_and_the_served_model_is_the_truth(self):
        # `darkbloom switch` rewrites provider.toml and leaves the launch agent's --model alone, so
        # the agent still names Qwen while Darkbloom (and provider.toml) serve Gemma. Andrew's Mac,
        # Oct 23: Manager off and every manual pick said "Waiting for fresh readings".
        mac = self.mac(version='0.9.16')
        o = mac.app
        trial_home(mac)
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        agent = o.read_agent()['ProgramArguments']
        self.assertEqual(agent[agent.index('--model') + 1], QWEN)  # the launch agent kept Qwen
        mac.run(120)
        self.assertEqual(o.provider_control.inspect()['model'], GEMMA)
        rows = self.switch_rows(mac)
        for model in (QWEN, 'gpt-oss-20b'):
            self.assertTrue(rows[model]['canSwitch'], (model, rows[model]['switchReason']))
        self.assertIsNone(mac.ui_off())
        self.assertEqual(o.manual_snapshot()['mode'], 'observe')  # Manager off
        self.assertEqual(mac.errors, [])

    def test_a_pick_after_a_live_switch_goes_through(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        trial_home(mac)
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        view = o.manual_snapshot()
        body = {
            'action': 'select',
            'requestId': str(uuid.uuid4()),
            'model': QWEN,
            'expectedProvider': view['providerControl'].get('version') or '',
            'expectedSession': view.get('session') or '',
            'verifyRuntime': False,
        }
        self.assertIsNone(mac.act('select', lambda: o.manual_action(body, 'mac')))
        self.assertTrue(
            mac.run(HOUR, until=lambda: mac.raw().get('advertised_models') == [QWEN] and mac.serving())
        )

    def test_a_real_mismatch_says_what_is_wrong_not_that_it_waits_for_readings(self):
        # Darkbloom serves Gemma, the launch agent names Qwen and provider.toml names a third
        # model: nothing says which is right, and waiting will not change that.
        mac = self.mac(version='0.9.16')
        db = mac.darkbloom
        trial_home(mac)
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        table = db.read_config(None)
        table['backend']['enabled_models'] = ['gpt-oss-20b']
        db.write_config(table, db.config_path(None))
        mac.run(120)
        reasons = {r['switchReason'] for r in self.switch_rows(mac).values()}
        self.assertEqual(len(reasons), 1, reasons)
        (reason,) = reasons
        self.assertIn('different model', reason)
        self.assertNotIn('fresh readings', reason)

    def test_with_live_switch_off_the_way_home_is_a_start_as_before_1_64(self):
        mac = self.mac(version='0.9.16')
        optimizer.LIVE_SWITCH, saved = False, optimizer.LIVE_SWITCH
        self.addCleanup(setattr, optimizer, 'LIVE_SWITCH', saved)
        trial_home(mac)
        since = mac.clock.now
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        names = [argv[0] for _, argv in commands(mac, since, 'start', 'switch', 'restart')]
        self.assertEqual(names, ['start'])
        self.assertEqual(mac.darkbloom.switches, [])

    def test_a_provider_without_live_switch_is_started_and_not_asked_again_for_an_hour(self):
        mac = self.mac(version='0.9.16', live_switch=False)
        db, o = mac.darkbloom, mac.app
        trial_home(mac)
        since = mac.clock.now
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        names = [argv[0] for _, argv in commands(mac, since, 'start', 'switch', 'restart')]
        self.assertEqual(names, ['switch', 'start'])  # refused at once, nothing changed, then start
        self.assertEqual(db.switches, [])  # refused before anything reached the provider
        self.assertEqual(mac.events(('failed',)), [])
        self.assertNotIn('lastSwitchFailure', o.state)
        self.assertGreater(o.state['liveSwitch']['offUntil'], mac.clock.now)
        self.assertIsNone(
            o.live_switch_why_not(mac.raw(), GEMMA, QWEN, now=o.state['liveSwitch']['offUntil'] + 1)
        )
        self.assertIn('off until', o.live_switch_why_not(mac.raw(), GEMMA, QWEN))
        self.assertEqual(mac.errors, [])

    def test_the_start_after_an_unavailable_switch_is_counted_as_a_restart(self):
        mac = self.mac(version='0.9.16', live_switch=False)
        o = mac.app
        trial_home(mac)
        budget = getattr(o, 'guardian_budget', None)
        if budget is None:
            self.skipTest('no restart budget in this build')
        since = mac.clock.now
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        moves = [a for a in budget.state['attempts'] if a['at'] >= since and a.get('kind') == 'voluntary']
        self.assertEqual([(a['action'], bool(a.get('live'))) for a in moves], [('switch', False)])

    def test_the_start_after_an_unavailable_switch_obeys_the_restart_cap(self):
        mac = self.mac(version='0.9.16', live_switch=False)
        o = mac.app
        trial_home(mac)
        budget = getattr(o, 'guardian_budget', None)
        if budget is None:
            self.skipTest('no restart budget in this build')
        now = mac.clock.now
        with budget.lock:
            for i in range(3):  # the hour's three restarts are used
                budget.state['attempts'].append(
                    {'at': now - 600 + i, 'who': 'x', 'kind': 'voluntary', 'action': 'restart',
                     'target': GEMMA, 'down': False, 'bypass': False, 'outcome': 'paid'}
                )  # fmt: skip
            budget.state['backoff'] = {'count': 0}
        since = now
        mac.run(10 * 60)
        names = [argv[0] for _, argv in commands(mac, since, 'start', 'switch', 'restart')]
        self.assertNotIn('start', names, names)  # held by the cap, nothing restarted
        self.assertEqual(mac.events(('failed',)), [])

    def test_a_held_update_lock_is_nothing_sent(self):
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        trial_home(mac)
        db.hold_update_lock('provider-model-switch', seconds=130)
        since = mac.clock.now
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        tries = commands(mac, since, 'start', 'switch')
        self.assertTrue(all(argv[0] == 'switch' for _, argv in tries), tries)
        # 1, 2, 4 minutes after the move first went out, as for any nothing-sent refusal
        self.assertEqual([at for at, _ in tries][:3], [60, 120, 240][: len(tries)])
        self.assertGreaterEqual(len(db.lock_refusals), 1)
        self.assertEqual(mac.events(('failed',)), [])
        self.assertNotIn('lastSwitchFailure', o.state)
        details = [d[2] for at, kind, d in mac.log if kind == 'status' and at >= since]
        self.assertTrue(any(BUSY % 'a model switch' in d for d in details), details)
        self.assertEqual(mac.errors, [])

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
        trial_home(mac)
        sent = self.long_request(mac, 400)  # past the 5-minute wait, gone before the second ends
        since = mac.clock.now
        self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        tries = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv[0] for _, argv in tries], ['switch', 'switch'])
        self.assertTrue(
            all(argv == ['switch', '--model', GEMMA, '--timeout', '300'] for _, argv in tries)
        )
        self.assertEqual(len(sent), 2)
        self.assertGreaterEqual(sent[1] - sent[0], 300)  # the first drained its whole wait
        self.assertEqual((len(db.starts), len(db.restarts)), (len(db.starts), 0))
        raw = mac.raw()
        self.assertEqual(raw['advertised_models'], [GEMMA])
        self.assertEqual(raw['model_switch']['outcome'], 'committed')
        self.assertEqual(len(o.state['liveSwitch']['strikes']), 1)
        self.assertEqual(o.state['lastSwitchResult']['outcome'], 'switched')
        self.assertEqual(mac.events(('failed',)), [])
        self.assertEqual(mac.errors, [])

    def test_two_timeouts_leave_a_closed_provider_that_the_restore_reopens(self):
        mac = self.mac(version='0.9.16')
        db, o = mac.darkbloom, mac.app
        trial_home(mac)
        sent = self.long_request(mac, 900)  # outlasts both waits, ends inside the restore’s
        since = mac.clock.now
        self.assertTrue(mac.run(2 * HOUR, until=self.home(mac)))
        tries = commands(mac, since, 'start', 'switch', 'restart')
        names = [argv[0] for _, argv in tries]
        # two waits of 5 minutes, then the restore (a start of the model that was serving, which
        # waits for the request too); the move home goes out again once the request is gone
        self.assertEqual(names[:3], ['switch', 'switch', 'start'])
        self.assertEqual(tries[1][0] - tries[0][0], 310)  # the second goes out as the first returns
        self.assertEqual(sent[:2], [since + tries[0][0], since + tries[1][0]])
        self.assertFalse(any('--force' in argv for _, argv in db.bloomgauge_commands(since)))
        raw = mac.raw()
        self.assertTrue(mac.serving())
        self.assertNotIn(raw.get('model_switch', {}).get('outcome'), ('timedOut', 'draining'))
        self.assertEqual(raw['advertised_models'], [GEMMA])
        failed = mac.events(('failed',))
        self.assertEqual(len(failed), 1)
        self.assertIn('outlasted Darkbloom’s 5-minute wait', failed[0][3])
        self.assertGreater(
            o.state['liveSwitch']['offUntil'], mac.clock.now
        )  # two timeouts: a day off
        self.assertEqual(mac.errors, [])

    def test_a_busy_mac_waits_for_the_next_tick(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        trial_home(mac)
        waits = []

        def busy(owner, raw, now=None, **_):
            waits.append(mac.clock.time())
            return 'Darkbloom is working on a request.' if len(waits) < 3 else None

        with mock.patch.object(optimizer.serving_now, 'live_switch_wait', busy):
            since = mac.clock.now
            self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        self.assertGreaterEqual(len(waits), 3)
        sent = commands(mac, since, 'start', 'switch', 'restart')
        self.assertEqual([argv[0] for _, argv in sent], ['switch'])  # one, after the waits
        self.assertGreaterEqual(sent[0][0], round(waits[2] - since))
        self.assertEqual(mac.events(('failed',)), [])
        self.assertNotIn('liveSwitch', o.state)  # a wait is no strike
        self.assertEqual(mac.errors, [])

    def test_a_held_move_retries_at_its_next_try_without_confirming_again(self):
        """Nov 4: each retry of a held live switch confirmed the move for 5 more minutes first, so
        nothing happened at the card's "next try". A retry now goes at its next try (1, 2, 4
        minutes after the holds), the Manager's other checks unchanged."""
        mac = self.mac(version='0.9.16')
        trial_home(mac)
        waits = []

        def busy(owner, raw, now=None, **_):
            waits.append(mac.clock.time())
            return 'Darkbloom is working on a request.' if len(waits) < 4 else None

        with mock.patch.object(optimizer.serving_now, 'live_switch_wait', busy):
            self.assertTrue(mac.run(HOUR, until=self.home(mac)))
        self.assertEqual(len(waits), 4)
        gaps = [round(b - a) for a, b in zip(waits, waits[1:])]
        for gap, retry in zip(gaps, (60, 120, 240)):
            self.assertGreaterEqual(gap, retry)
            self.assertLess(gap, retry + 60, gaps)  # the retry, not 5 more minutes of confirming
        self.assertEqual(mac.errors, [])

    def test_timeout_0_is_never_sent(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        original = optimizer.LIVE_SWITCH_DRAIN_SECONDS
        optimizer.LIVE_SWITCH_DRAIN_SECONDS = 0
        self.addCleanup(setattr, optimizer, 'LIVE_SWITCH_DRAIN_SECONDS', original)
        since = mac.clock.now
        with self.assertRaises(ValueError):
            o.command_switch([QWEN], *o.read_options()[1:], QWEN)
        self.assertEqual(commands(mac, since, 'switch'), [])


class EligibilityTests(Regression):
    def test_only_a_change_of_models_on_a_provider_that_can_switch(self):
        mac = self.mac(version='0.9.16')
        o, raw = mac.app, mac.raw()
        self.assertIsNone(o.live_switch_why_not(raw, GEMMA, QWEN))
        self.assertEqual(o.live_switch_why_not(raw, GEMMA, GEMMA), 'same models')
        self.assertIn(
            'no live switch', o.live_switch_why_not({**raw, 'version': '0.9.9'}, GEMMA, QWEN)
        )
        self.assertIn(
            'no live switch', o.live_switch_why_not({**raw, 'version': None}, GEMMA, QWEN)
        )
        self.assertIn(
            'take commands', o.live_switch_why_not({**raw, 'version': '0.9.15'}, GEMMA, QWEN)
        )
        optimizer.LIVE_SWITCH, saved = False, optimizer.LIVE_SWITCH
        self.addCleanup(setattr, optimizer, 'LIVE_SWITCH', saved)
        self.assertEqual(o.live_switch_why_not(raw, GEMMA, QWEN), 'off')

    def test_two_timeouts_in_a_day_turn_it_off_for_a_day(self):
        mac = self.mac(version='0.9.16')
        o, raw, now = mac.app, mac.raw(), mac.clock.now
        o.live_switch_note('timeout', now)
        self.assertIsNone(o.live_switch_why_not(raw, GEMMA, QWEN, now + 1))
        o.live_switch_note('timeout', now + 600)
        self.assertIn('off until', o.live_switch_why_not(raw, GEMMA, QWEN, now + 700))
        self.assertIsNone(
            o.live_switch_why_not(
                raw, GEMMA, QWEN, now + 600 + optimizer.LIVE_SWITCH_OFF_SECONDS + 1
            )
        )


class ResultTests(Regression):
    """What `darkbloom switch` printed and exited with, as BloomGauge reads it (switch_once)."""

    def result(self, code, stderr='', stdout=''):
        mac = self.mac(version='0.9.16')
        o = mac.app
        o.runner = lambda argv, **kw: subprocess.CompletedProcess(argv, code, stdout, stderr)
        st = o.autopilot_state()
        return o.switch_once(['darkbloom', 'switch'], {}, GEMMA, st)

    def test_exit_0_is_done(self):
        out = 'Hosted models switched (provider process and coordinator session unchanged):\n  x\n'
        self.assertEqual(self.result(0, '', out), 'done')

    def test_a_validation_error_was_refused_before_anything_was_sent(self):
        error = 'Error: %s'
        got = self.result(
            64, error % 'Autopilot owns model selection. Use darkbloom autopilot models.'
        )
        self.assertIsInstance(got, autopilot.AutopilotOwns)
        got = self.result(64, error % 'A model switch is already in progress.')
        self.assertIsInstance(got, autopilot.DarkbloomBusy)
        self.assertEqual(got.operation, 'provider-model-switch')
        got = self.result(
            64, error % 'No fresh live provider identity is available. Nothing was changed.'
        )
        self.assertIsInstance(got, optimizer.LiveSwitchUnavailable)
        got = self.result(
            64, error % 'Selection rejected; missing or unsupported local model(s): x.'
        )
        self.assertIsInstance(got, optimizer.LiveSwitchUnavailable)  # `start` then says the same

    def test_a_held_update_lock_is_busy_with_its_holder(self):
        err = 'Error: lockBusy(reason: "another update operation owns the lock (pid 812, background-auto-update)")'
        got = self.result(1, err)
        self.assertIsInstance(got, autopilot.DarkbloomBusy)
        self.assertEqual(got.operation, 'background-auto-update')

    def test_a_timed_out_drain_is_its_own_outcome(self):
        self.assertEqual(
            self.result(1, 'Error: Switch timedOut; 1 request(s) unfinished.'), 'timedOut'
        )
        self.assertEqual(self.result(1, 'Error: the switch timed out waiting.'), 'timedOut')

    def test_darkbloom_0_10_0_timeout_exits_64_without_the_word_timedout(self):
        # From the Mac test (Oct 23): exit 64 after the drain, "timedOut" only in daemon-state.
        # Taken for a refusal it would start the model instead and leave admission closed.
        err = (
            'Error: Model-switch drain deadline expired; no accepted request was cancelled. '
            'Admission remains closed; repeat darkbloom switch to reconcile, or use darkbloom '
            'restart.'
        )
        self.assertEqual(self.result(64, err), 'timedOut')

    def test_exit_64_with_unknown_words_is_a_timeout_when_daemon_state_says_so(self):
        mac = self.mac(version='0.9.16')
        o = mac.app
        o.runner = lambda argv, **kw: subprocess.CompletedProcess(argv, 64, '', 'Error: stopped.')
        argv = ['darkbloom', 'switch']
        got = o.switch_once(argv, {}, QWEN, o.autopilot_state())
        self.assertIsInstance(got, optimizer.LiveSwitchUnavailable)  # nothing failed: a refusal
        db = mac.darkbloom

        def times_out(argv, **kw):  # the command's own drain failed, in other words
            db.proc.model_switch = {'outcome': 'timedOut', 'remaining': 1}
            db.write_state()
            return subprocess.CompletedProcess(argv, 64, '', 'Error: stopped.')

        o.runner = times_out
        self.assertEqual(o.switch_once(argv, {}, QWEN, o.autopilot_state()), 'timedOut')

    def test_a_result_nobody_can_read_is_decided_by_daemon_state(self):
        err = 'Error: The target provider exited. Switch success is unconfirmed.'
        mac = self.mac(version='0.9.16')
        o = mac.app
        o.runner = lambda argv, **kw: subprocess.CompletedProcess(argv, 1, '', err)
        optimizer.LIVE_SWITCH_SETTLE_SECONDS, saved = 1, optimizer.LIVE_SWITCH_SETTLE_SECONDS
        self.addCleanup(setattr, optimizer, 'LIVE_SWITCH_SETTLE_SECONDS', saved)
        got = o.switch_once(
            ['darkbloom', 'switch'], {}, QWEN, o.autopilot_state()
        )  # still on Gemma
        self.assertIsInstance(got, subprocess.CalledProcessError)
        self.assertEqual(
            o.switch_once(['darkbloom', 'switch'], {}, GEMMA, o.autopilot_state()), 'done'
        )


if __name__ == '__main__':
    unittest.main()
