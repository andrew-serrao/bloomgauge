"""A stalled Mac that holds two models at once (Nov 9 bug hunt). The ladder's restart is the
guarded restart of ONE model (Optimizer.dispatch_stall_restart refuses anything else). For a pair
it used to refuse silently, so the ladder asked for the same restart every tick for good: no
restart, no reason, no next step. It now counts as a restart that couldn't start, once."""

import threading
import types
import unittest
from unittest import mock

import optimizer
import serving_health
import stall_control
import stall_recovery as sr
import test_stall_recovery as t
from model_combinations import selection_key

PAIR = selection_key(['gemma', 'qwen'])
T0 = t.T0


class LadderTests(unittest.TestCase):
    """stall_recovery.assess with what the app has for a pair: its warm minutes under the pair's
    key, no load readings under that key, and Macs like it serving one of its models."""

    def assess(self, now, attempts=()):
        rows = t.flow(PAIR, 30, 12) + t.silent(PAIR, minutes=90)
        peers = t.peer_windows(T0, T0 + 3600)
        return sr.assess(
            [m for m in rows if m['at'] + 60 <= now], {}, list(attempts), [], T0 - 30, now,
            peers=[w for w in peers if w['at'] <= now],
        )  # fmt: skip

    def test_a_pair_reaches_the_restart_step_and_moves_on_once_it_could_not_start(self):
        probe = [{'at': T0 + 660, 'step': 'probe', 'model': PAIR}]
        r = self.assess(T0 + 1260, probe)
        self.assertEqual((r['step'], r['model']), ('restart', PAIR))
        told = probe + [{'at': T0 + 1260, 'step': 'unstarted', 'model': PAIR}]
        self.assertNotEqual(self.assess(T0 + 1275, told)['step'], 'restart')
        self.assertNotEqual(self.assess(T0 + 4000, told)['step'], 'restart')


class TickTests(unittest.TestCase):
    """StallControl.tick and the real dispatch_stall_restart, the rest stubbed."""

    def control(self, current):
        o = mock.MagicMock()
        o.lock = threading.RLock()
        o.state = {'mode': 'demand'}
        o.update_guard.active.return_value = False
        o.detail = None
        o.tracking.return_value = {'counting': True}
        o.network_health = o.serving_health = o.catalog = None
        o.guardian_check.return_value = 'The restart budget holds it.'  # a solo restart is asked
        o.dispatch_stall_restart = types.MethodType(optimizer.Optimizer.dispatch_stall_restart, o)
        sc = stall_control.StallControl.__new__(stall_control.StallControl)
        sc.o, sc.lock = o, threading.RLock()
        sc.status, sc.status_at, sc.restart_tries, sc.asked = {}, 0, {}, None
        recorded = []
        result = {
            'step': 'restart', 'status': 'stalled', 'trigger': 'peers', 'model': current,
            'reason': 'Restarting the provider on the same model for a fresh session.',
            'episodeStart': 1000.0, 'taken': ['probe'], 'silenceSeconds': 1800,
        }  # fmt: skip
        sc.mode_quiet = lambda *a: False
        # As the real ladder does: once the restart counts as not started, it is not asked again.
        sc.evaluate = lambda *a, **k: (
            {**result, 'step': None}
            if any(s == 'unstarted' for _, s, _ in recorded)
            else dict(result)
        )
        for name in ('asked_for', 'stuck_probe', 'serving_hold', 'starved'):
            setattr(sc, name, lambda *a, **k: None)
        sc.served_lately = lambda *a: False
        sc.record = lambda account, device, now, step, r: recorded.append((now, step, r['reason']))
        return sc, o, recorded

    def run_ticks(self, sc, current, ticks=40):
        settings = {'mode': 'demand', 'demandPolicy': 'manager'}
        same = lambda r, *a, **k: r  # noqa: E731
        with (
            mock.patch.object(stall_control, 'stall_wait', same),
            mock.patch.object(serving_health, 'stall_wait', same),
            mock.patch.object(stall_control.manager, 'active', lambda s: True),
        ):
            for i in range(ticks):
                sc.tick(
                    2000.0 + 15 * i, settings, {'account': 'a', 'device': 'd'}, {}, current, [], {}
                )

    def test_a_pair_is_told_once_that_no_restart_was_sent(self):
        sc, o, recorded = self.control(PAIR)
        self.run_ticks(sc, PAIR)
        self.assertEqual([(now, step) for now, step, _ in recorded], [(2000.0, 'unstarted')])
        self.assertIn('one model at a time', recorded[0][2])
        o.guardian_check.assert_not_called()  # nothing was asked of the restart budget

    def test_one_model_still_goes_to_the_guarded_restart(self):
        sc, o, recorded = self.control('gemma')
        self.run_ticks(sc, 'gemma', ticks=4)
        self.assertEqual(recorded, [])
        self.assertTrue(o.guardian_check.called)


if __name__ == '__main__':
    unittest.main()
