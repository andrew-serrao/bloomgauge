"""The auto Force restart end to end on a compressed clock (Andrew's Mac).

Oct 21, the drain case: one Qwen 3.5 9B request keeps running; BloomGauge starts a switch to Gemma
a minute in; Darkbloom's 10-minute drain times out and admission stays closed.
Oct 23, the runaway case: a request loops with admission open, no drain at all, and nothing
finishes. Every 15 seconds the real ServingNow, the real Manager (drain owner and repairable) and
the real Optimizer.auto_force_tick see the same daemon-state a Mac would write. Only the restart
itself is a mock, so the test says when `restart --force` would go out. Time is a number: no
sleeping."""

import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import serving_now as sn
from history import History
from optimizer import Optimizer
from test_serving_now import MIN, OPEN, PID, SWITCHED, TIMED_OUT, _Inline, daemon

DRAINING = {'outcome': 'draining', 'remaining': 1}
STEP = 15


class Mac:
    """A Mac whose one request began at t0. `model`: the model Darkbloom is running (the daemon's
    current_model; unset, daemon()'s default). `gpu`: what the graphics chip reads, {pid: percent}
    (busy, 95%, unless given), or a function of the minutes since the request began."""

    def __init__(self, test, t0=1_800_000_000, other_jobs_every=None, model=None, gpu=None):
        self.t0 = t0
        self.model = model
        self.gpu = {PID: 95.0} if gpu is None else gpu
        self.other_jobs_every = other_jobs_every  # seconds between other (paid) requests finishing
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.history = History(':memory:')
        test.addCleanup(self.history.close)
        net = Mock()
        net.snapshot.return_value = {}
        self.o = Optimizer(self.history, net, tmp.name, threading.Event(), Mock())
        self.o.serving_now = sn.ServingNow()
        self.o.restart_service = Mock()
        self.o.autopilot_state = Mock(return_value={})
        self.fired = []

    def raw(self, at):
        started = self.t0 - 9000
        after = at - self.t0
        lifecycle = {}
        if 60 <= after < 11 * MIN:
            lifecycle = DRAINING
        elif after >= 11 * MIN:
            lifecycle = TIMED_OUT
        served = 7 + (after // self.other_jobs_every if self.other_jobs_every else 0)
        named = {'current_model': self.model} if self.model else {}
        return {**daemon(at, lifecycle=lifecycle, served=served, **named), 'started_at': started}

    def start_switch(self, at, action='start'):
        """BloomGauge (or a person, via `action`) sends the command that starts the drain."""
        self.o.state['providerCommand'] = {'at': at, 'action': action, 'model': 'gemma'}
        if action == 'start':
            self.o.state['pending'] = {'requestId': 'r1', 'kind': 'switch'}

    def run(self, minutes, command=None, quit_at=None, fresh_tracker=False, asleep=None):
        """Observe every STEP seconds up to `minutes` after t0; returns minutes of each restart.
        `fresh_tracker`: the app restart at quit_at also starts a new ServingNow that restores the
        saved spell, as the collector does. `asleep`: (from, to) minutes with no reading at all."""
        for at in range(self.t0, self.t0 + minutes * MIN + 1, STEP):
            after = at - self.t0
            if asleep and asleep[0] * MIN < after < asleep[1] * MIN:
                continue
            if command and after == 60:
                self.start_switch(at, command)
            if after == 11 * MIN + STEP and self.o.state.get('pending'):
                self.o.state.pop('pending')  # the switch gave up; the marker is cleared
            if quit_at is not None and after == quit_at * MIN:
                self.o.manager.drain = None  # the app restarted: its memory of the drain is gone
                self.o.manager.watching_since = at
                self.o.auto_force_sent = 0
                self.o.auto_force_sent_for = None
                if fresh_tracker:
                    saved = self.o.serving_now.export()
                    self.o.serving_now = sn.ServingNow()
                    self.o.serving_now.restore(saved)
            raw = self.raw(at)
            chip = self.gpu(after / MIN) if callable(self.gpu) else self.gpu
            self.o.serving_now.observe(raw, chip, at)
            self.o.manager.note_drain(raw, at, self.o.state)
            with patch('optimizer.threading.Thread', _Inline):
                if self.o.auto_force_tick(at, raw):
                    self.fired.append((at - self.t0) / MIN)
        return self.fired


class RunawayMac(Mac):
    """Oct 23: Darkbloom keeps taking work the whole time (no drain, no switch, no Stop)."""

    def raw(self, at):
        after = at - self.t0
        served = 7 + (after // self.other_jobs_every if self.other_jobs_every else 0)
        return {
            **daemon(at, lifecycle=OPEN, model_switch=SWITCHED, served=served),
            'started_at': self.t0 - 9000,
        }


class AutoForceSimulation(unittest.TestCase):
    def test_bloomgauges_own_timed_out_drain_is_restarted_at_20_minutes_once(self):
        mac = Mac(self)
        self.assertEqual(mac.run(60, command='start'), [20.0])
        mac.o.restart_service.assert_called_once()
        self.assertTrue(mac.o.restart_service.call_args.kwargs['force'])

    def test_other_jobs_finishing_beside_the_request_do_not_hide_it(self):
        """Oct 21 (the live test): paid jobs kept finishing on Qwen while one local request looped,
        and each finish restarted the request clock. With the drain shut, only older requests
        finish, so the clock holds."""
        mac = Mac(self, other_jobs_every=150)
        self.assertEqual(mac.run(60, command='start'), [20.0])

    def test_it_says_when_from_the_moment_the_drain_times_out(self):
        mac = Mac(self)
        mac.run(12, command='start')
        self.assertEqual(mac.o.auto_force['at'], mac.o.auto_force['since'] + 20 * MIN)
        self.assertEqual(mac.fired, [])

    def test_nothing_while_the_drain_is_still_waiting(self):
        mac = Mac(self)
        self.assertEqual(mac.run(10, command='start'), [])
        self.assertIsNone(mac.o.auto_force)

    def test_a_stop_you_pressed_is_never_undone(self):
        mac = Mac(self)
        self.assertEqual(mac.run(90, command='stop'), [])
        mac.o.restart_service.assert_not_called()

    def test_a_stop_in_terminal_is_never_undone(self):
        mac = Mac(self)
        self.assertEqual(mac.run(90), [])
        mac.o.restart_service.assert_not_called()

    def test_an_app_restart_mid_drain_keeps_the_20_minutes(self):
        mac = Mac(self)
        self.assertEqual(mac.run(40, command='start', quit_at=14, fresh_tracker=True), [20.0])

    def test_known_gap_a_late_app_restart_loses_the_drain_owner(self):
        """If the app restarts more than 16 minutes after its own command, the drain's owner can
        no longer be told from a Terminal stop, so nothing is restarted. A person's Force restart
        and Restart now still work."""
        mac = Mac(self)
        self.assertEqual(mac.run(60, command='start', quit_at=18), [])


class AutoForceByModelSimulation(unittest.TestCase):
    """Andrew, Oct 25: the automatic restart "should adjust per model running based on how long we
    expect their longest requests to be". Qwen 3.8 27B's normal full-length answer takes about 21
    minutes at the slow end, so a request still writing at 20 minutes is not ended until 26 (still
    inside the Manager's 30-minute repair cap). One the chip proves hung (nothing finished, quiet for
    10 minutes) keeps the 20 on every model."""

    def test_qwen_3_8_27b_is_restarted_at_26_minutes_once(self):
        mac = Mac(self, model='Qwen3.8-27B')
        self.assertEqual(mac.run(60, command='start'), [26.0])
        mac.o.restart_service.assert_called_once()
        self.assertTrue(mac.o.restart_service.call_args.kwargs['force'])

    def test_qwen_3_8_27b_says_26_minutes_from_the_moment_the_drain_times_out(self):
        mac = Mac(self, model='Qwen3.8-27B')
        mac.run(12, command='start')
        self.assertEqual(mac.o.auto_force['at'], mac.o.auto_force['since'] + 26 * MIN)
        self.assertEqual(mac.fired, [])

    def test_a_chip_that_cannot_be_read_does_not_shorten_it(self):
        mac = Mac(self, model='Qwen3.8-27B', gpu={})
        self.assertEqual(mac.run(60, command='start'), [26.0])

    def test_a_hung_qwen_3_8_27b_is_restarted_at_20_minutes(self):
        mac = Mac(self, model='Qwen3.8-27B', gpu={PID: 0.0})
        self.assertEqual(mac.run(60, command='start'), [20.0])

    def test_a_27b_whose_chip_goes_quiet_goes_as_soon_as_it_looks_hung(self):
        """Busy for 13 minutes, then quiet. Ten minutes of nothing finishing with a quiet chip is
        a hung request, so the 20-minute time applies: already past, it goes at the first reading
        that proves the hang, not at 26."""
        mac = Mac(self, model='Qwen3.8-27B', gpu=lambda minutes: {PID: 95.0 if minutes < 13 else 0.0})
        fired = mac.run(60, command='start')
        self.assertEqual(len(fired), 1)
        self.assertTrue(20.0 <= fired[0] < 26.0, fired)

    def test_an_app_restart_mid_drain_keeps_the_26_minutes(self):
        mac = Mac(self, model='Qwen3.8-27B')
        self.assertEqual(mac.run(60, command='start', quit_at=14, fresh_tracker=True), [26.0])

    def test_known_gap_a_late_app_restart_leaves_a_wider_window_on_qwen_3_8_27b(self):
        """The known gap above, wider where the restart comes later: an app restart more than 16
        minutes after BloomGauge's own command loses the drain's owner, so nothing is restarted,
        and with the restart at minute 26 that is minute 17 to 26, not 17 to 20. A person's Force
        restart and Restart now still work."""
        for quit_at, want in ((17, [26.0]), (18, []), (25, [])):
            mac = Mac(self, model='Qwen3.8-27B')
            self.assertEqual(mac.run(60, command='start', quit_at=quit_at, fresh_tracker=True), want, quit_at)

    def test_every_other_model_keeps_20_minutes(self):
        for model in ('gemma-3-27b-it', 'Qwen3.5-9B', 'gpt-oss-20b'):
            mac = Mac(self, model=model)
            self.assertEqual(mac.run(60, command='start'), [20.0], model)


class RunawaySimulation(unittest.TestCase):
    """Oct 23, 10:44 to 11:16 PM CDT: four Qwen 3.5 9B requests at once, none finished, nothing
    paid, admission open, and a restart had to be typed by hand."""

    def test_the_oct_23_night_is_restarted_once_at_the_limit(self):
        mac = RunawayMac(self)
        self.assertEqual(mac.run(120), [sn.RUNAWAY_FORCE_SECONDS / MIN])
        mac.o.restart_service.assert_called_once()
        self.assertTrue(mac.o.restart_service.call_args.kwargs['force'])
        self.assertIsNone(mac.o.auto_force)  # nothing on screen says a drain is why

    def test_a_busy_mac_where_requests_keep_finishing_is_left_alone(self):
        """Healthy concurrent traffic: each finish restarts the clock, however long one request runs."""
        mac = RunawayMac(self, other_jobs_every=10 * MIN)
        self.assertEqual(mac.run(180), [])
        mac.o.restart_service.assert_not_called()

    def test_an_app_restart_mid_run_starts_the_30_minutes_again(self):
        """A new app has watched nothing yet, so the limit counts from its first reading: the
        restart goes 30 minutes after the app came back, at most 30 minutes later than without it."""
        mac = RunawayMac(self)
        want = [12 + sn.RUNAWAY_FORCE_SECONDS / MIN]
        self.assertEqual(mac.run(90, quit_at=12, fresh_tracker=True), want)

    def test_a_sleep_mid_run_does_not_count_and_does_not_fire_on_waking(self):
        """The Mac sleeps from minute 10 to 8 hours later; the flag still says work is in flight and
        nothing finished. Asleep is not time spent on it: the restart goes 30 minutes after waking."""
        mac = RunawayMac(self)
        woke = 8 * 60
        self.assertEqual(mac.run(woke + 45, asleep=(10, woke)), [woke + sn.RUNAWAY_FORCE_SECONDS / MIN])

    def test_a_failed_restart_is_not_repeated_for_the_same_request(self):
        """`restart_service` is a mock that changes nothing, so the request is still there at 3
        hours; BloomGauge asked once and does not keep asking."""
        mac = RunawayMac(self)
        self.assertEqual(len(mac.run(180)), 1)


if __name__ == '__main__':
    unittest.main()
