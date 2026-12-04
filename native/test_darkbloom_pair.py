"""darkbloom_pair: notice a Darkbloom two-Mac pair and keep BloomGauge's hands off it."""

import json
import pathlib
import subprocess
import tempfile
import threading
import unittest

import darkbloom_pair as dp
import guardian_budget as gb
import test_guardian_budget as tgb

NOW = 1_800_000_000.0


def answer(state='serving', code=0, **changes):
    """`darkbloom cluster status --json` (schema 1) of a pair this Mac leads."""
    data = {
        'schema': 1,
        'paired': True,
        'role': 'leader',
        'this_mac': 'Studio',
        'other_mac': {'name': 'Apple M5 Max, 128 GB', 'answers': True},
        'model': {'id': 'EigenLabs/Qwen3.8-27B-4bit-mtp', 'name': 'Qwen 3.8 27B'},
        'mode': 'tensor parallel',
        'split': 'M3 Ultra 50% / M5 Max 50%',
        'serves': 'darkbloom',
        'state': state,
        'reason': None,
        'next': None,
        'lines': [],
        'service': {'running': True, 'starts_at_login': True},
        'exit_code': code,
    }
    data.update(changes)
    return json.dumps(data), code


class ParseTests(unittest.TestCase):
    def test_a_serving_pair(self):
        pair = dp.parse(*answer(), NOW)
        self.assertTrue(pair['paired'])
        self.assertEqual(
            (pair['state'], pair['role'], pair['serves']), ('serving', 'leader', 'darkbloom')
        )
        self.assertEqual(pair['otherMac'], 'Apple M5 Max, 128 GB')
        self.assertEqual(pair['model'], 'EigenLabs/Qwen3.8-27B-4bit-mtp')
        self.assertEqual(pair['checkedAt'], NOW)
        self.assertTrue(dp.holds(pair))

    def test_not_paired_holds_nothing(self):
        stdout, _ = answer('not_paired', 6, paired=False, role=None, other_mac=None, model=None)
        pair = dp.parse(stdout, 6, NOW)
        self.assertFalse(pair['paired'])
        self.assertFalse(dp.holds(pair))
        self.assertIsNone(dp.summary(pair))

    def test_an_unreadable_pairing_record_holds_as_darkbloom_does(self):
        stdout, _ = answer('pairing_unreadable', 7, paired=None, role=None, other_mac=None)
        pair = dp.parse(stdout, 7, NOW)
        self.assertIsNone(pair['paired'])
        self.assertTrue(dp.holds(pair))
        self.assertIn('may be in a two-Mac pair', dp.summary(pair))

    def test_exit_status_alone(self):
        self.assertFalse(dp.holds(dp.parse('', 6, NOW)))
        self.assertTrue(dp.holds(dp.parse('', 7, NOW)))
        # A Darkbloom without the command (64), a crash (1) or garbage: nothing known.
        for out, code in (('', 64), ('Error: unknown', 1), ('not json', 0), ('{"schema": 2}', 0)):
            self.assertIsNone(dp.parse(out, code, NOW))

    def test_every_paired_state_holds(self):
        for state, code in (
            ('loading', 3),
            ('not_serving', 3),
            ('stopped', 4),
            ('other_mac_away', 5),
            ('unknown', 3),
        ):
            self.assertTrue(dp.holds(dp.parse(*answer(state, code), NOW)), state)

    def test_odd_values_are_dropped(self):
        stdout, _ = answer(
            role='boss', serves='everyone', other_mac={'name': 7, 'answers': 'yes'}, model='x'
        )
        pair = dp.parse(stdout, 0, NOW)
        self.assertIsNone(pair['role'])
        self.assertIsNone(pair['serves'])
        self.assertIsNone(pair['otherMac'])
        self.assertIsNone(pair['otherMacAnswers'])
        self.assertIsNone(pair['model'])


class SummaryTests(unittest.TestCase):
    def test_leader_serving(self):
        text = dp.summary(dp.parse(*answer(), NOW))
        self.assertTrue(
            text.startswith(
                'This Mac leads a Darkbloom pair with Apple M5 Max, 128 GB on Qwen 3.8 27B: serving'
            )
        )
        self.assertIn('the Manager, Keep this Mac earning and automatic restarts wait', text)
        self.assertNotIn('..', text)

    def test_member_not_serving_says_darkbloom_reason(self):
        stdout, _ = answer(
            'not_serving', 3, role='member', reason='The other Mac doesn’t have enough free memory.'
        )
        text = dp.summary(dp.parse(stdout, 3, NOW))
        self.assertTrue(
            text.startswith('This Mac follows Apple M5 Max, 128 GB in a Darkbloom pair')
        )
        self.assertIn('not serving yet. The other Mac doesn’t have enough free memory.', text)
        self.assertNotIn('..', text)

    def test_local_only_pair(self):
        text = dp.summary(dp.parse(*answer(serves='local'), NOW))
        self.assertIn('only for you, not for Darkbloom', text)


class MaybePairedTests(unittest.TestCase):
    def test_launch_agent_or_cluster_folder(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            self.assertFalse(dp.maybe_paired(home))
            agents = home / 'Library/LaunchAgents'
            agents.mkdir(parents=True)
            (agents / 'io.darkbloom.provider.plist').write_text('')
            (agents / 'io.darkbloom.cluster-service.dev.0123456789ab.plist').write_text('')
            self.assertFalse(dp.maybe_paired(home))  # the DevNet app's
            (agents / 'io.darkbloom.cluster-service.0123456789ab.plist').write_text('')
            self.assertTrue(dp.maybe_paired(home))
        with tempfile.TemporaryDirectory() as d:
            (pathlib.Path(d) / '.darkbloom/cluster').mkdir(parents=True)
            self.assertTrue(dp.maybe_paired(d))


class Runner:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        if isinstance(self.result, Exception):
            raise self.result
        out, code = self.result
        return subprocess.CompletedProcess(argv, code, out, '')


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.dir.name)
        self.binary = self.home / '.darkbloom/bin/darkbloom'
        self.binary.parent.mkdir(parents=True)
        self.binary.write_text('')
        self.run = Runner(answer())
        self.watch = dp.PairWatch(self.home, self.binary, run=self.run, clock=lambda: NOW)

    def tearDown(self):
        self.dir.cleanup()

    def pair(self):
        (self.home / '.darkbloom/cluster').mkdir(exist_ok=True)

    def test_never_runs_without_a_sign_of_a_pair(self):
        self.assertIsNone(self.watch.refresh(NOW))
        self.assertEqual(self.run.calls, [])
        self.assertFalse(self.watch.holds(NOW))

    def test_runs_cluster_status_at_most_once_a_minute(self):
        self.pair()
        self.assertTrue(dp.holds(self.watch.refresh(NOW)))
        self.watch.refresh(NOW + 30)
        self.assertEqual(len(self.run.calls), 1)
        self.assertEqual(self.run.calls[0][1:], ['cluster', 'status', '--json'])
        self.watch.refresh(NOW + dp.CHECK_SECONDS)
        self.assertEqual(len(self.run.calls), 2)

    def test_a_failed_check_keeps_the_last_reading_until_stale(self):
        self.pair()
        self.watch.refresh(NOW)
        self.run.result = subprocess.TimeoutExpired('darkbloom', 20)
        later = NOW + dp.CHECK_SECONDS
        self.assertTrue(dp.holds(self.watch.refresh(later)))
        self.run.result = ('', 64)  # e.g. an older Darkbloom after a rollback
        self.assertTrue(self.watch.holds(later + dp.CHECK_SECONDS))
        self.assertFalse(self.watch.holds(NOW + dp.STALE_SECONDS))

    def test_unpairing_lets_go_at_the_next_check(self):
        self.pair()
        self.watch.refresh(NOW)
        self.run.result = answer('not_paired', 6, paired=False)
        self.assertFalse(dp.holds(self.watch.refresh(NOW + dp.CHECK_SECONDS)))
        (self.home / '.darkbloom/cluster').rmdir()
        self.assertIsNone(self.watch.refresh(NOW + 2 * dp.CHECK_SECONDS))

    def test_no_binary_no_run(self):
        self.pair()
        self.binary.unlink()
        self.assertIsNone(self.watch.refresh(NOW))
        self.assertEqual(self.run.calls, [])


class GateTests(unittest.TestCase):
    def test_a_pair_holds_every_automatic_action(self):
        pair = dp.parse(*answer(), NOW)
        for kind in ('voluntary', 'recovery'):
            for action in ('start', 'restart', 'switch', 'bootstrap'):
                code, reason = gb.gate(kind, {}, NOW, action=action, pair=pair)
                self.assertEqual(code, 'paired')
                self.assertIn('two-Mac pair', reason)
        self.assertIsNone(
            gb.gate('manual', {}, NOW, pair=pair)
        )  # your own action is recorded, never blocked

    def test_no_pair_changes_nothing(self):
        for pair in (None, dp.parse('', 6, NOW), {'paired': False, 'state': 'not_paired'}):
            self.assertNotEqual((gb.gate('voluntary', {}, NOW, pair=pair) or ('',))[0], 'paired')


class BudgetTests(tgb.Case):
    def test_the_budget_reads_the_optimizers_watch(self):
        """Integration: RestartBudget.check reads Optimizer.darkbloom_pair; a person's restart from
        Why not earning? waits too, the user's own manual action never does."""
        pair = dp.parse(*answer(), tgb.NOW)
        self.o.darkbloom_pair = type('W', (), {'current': lambda self, now=None: pair})()
        decision = self.budget.check('manager.watchdog', 'recovery', now=tgb.NOW, down=True)
        self.assertEqual(decision['code'], 'paired')
        self.assertFalse(decision['allowed'])
        asked = self.budget.check('stall.ask-restart', 'manual', now=tgb.NOW, person=True)
        self.assertEqual(asked['code'], 'paired')
        self.assertTrue(self.budget.check('manual.start', 'manual', now=tgb.NOW)['allowed'])
        self.o.darkbloom_pair = type('W', (), {'current': lambda self, now=None: None})()
        self.assertTrue(
            self.budget.check('manager.watchdog', 'recovery', now=tgb.NOW, down=True)['allowed']
        )


class OptimizerTests(unittest.TestCase):
    def setUp(self):
        import optimizer

        self.optimizer = optimizer

    def stub(self, pair):
        o = type('O', (), {})()
        o.lock = threading.RLock()
        o.status, o.detail = 'optimizing', ''
        o.darkbloom_pair = type(
            'W',
            (),
            {'refresh': lambda self, now=None: pair, 'current': lambda self, now=None: pair},
        )()
        return o

    def test_a_pair_holds_the_tick_and_says_why(self):
        o = self.stub(dp.parse(*answer(), NOW))
        self.assertTrue(self.optimizer.Optimizer.held_by_pair(o, NOW))
        self.assertEqual(o.status, 'waiting')
        self.assertIn('Darkbloom pair', o.detail)
        view = self.optimizer.Optimizer.pair_view(o, NOW)
        self.assertEqual((view['role'], view['state']), ('leader', 'serving'))
        self.assertIn('Darkbloom pair', view['summary'])

    def test_no_pair_or_a_failed_check_never_holds(self):
        o = self.stub(None)
        self.assertFalse(self.optimizer.Optimizer.held_by_pair(o, NOW))
        self.assertEqual(o.status, 'optimizing')
        self.assertIsNone(self.optimizer.Optimizer.pair_view(o, NOW))
        broken = self.stub(None)
        broken.darkbloom_pair.refresh = lambda now=None: 1 / 0
        self.assertFalse(self.optimizer.Optimizer.held_by_pair(broken, NOW))


if __name__ == '__main__':
    unittest.main()
