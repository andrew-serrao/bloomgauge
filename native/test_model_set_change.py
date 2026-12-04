"""JMe (M5 Ultra, Oct 3): Darkbloom moved from four models to a pair (Gemma + Qwen3.5 35B)
and restarted. Credits flowed, but statistics stayed paused and the chart kept the four models
(a new session's paused time plots nothing); they came back only with the four models again.

Darkbloom serves provider.toml's enabled_models. `darkbloom restart` and `darkbloom switch`
keep the start picker's four --model flags in the launch agent, which read_options refused, so
the pair's one warm-up check never ran (a set of 3+ needs none: provider_reporting).

The fake Darkbloom drives the real collector (sessions, readiness, aggregate reporting) with
the simulated Mac's Optimizer (fake_darkbloom.Mac) and its warm-up through the local endpoint.
"""

import unittest

from collector import Collector
from fake_darkbloom import GEMMA, GPT, QWEN, QWEN38, user_mac

FOUR = (GEMMA, QWEN, GPT, QWEN38)
PAIR = sorted([GEMMA, QWEN])


class ModelSetChangeTests(unittest.TestCase):
    def setUp(self):
        self.mac = user_mac(models=FOUR, memory_gb=256, chip='Apple M5 Ultra', version='0.9.17')
        self.addCleanup(self.mac.stop)
        self.db = self.mac.darkbloom
        o = self.mac.launch()
        c = self.c = Collector(home=self.mac.home)
        self.addCleanup(c.history.close)
        self.addCleanup(c.close)
        c.account = 'acct'
        c.optimizer = o
        c.network.fetch = self.mac.network.fetch
        c.network.snapshot = self.mac.network.snapshot
        c.sessions.probe = lambda p: None if not p else self.db.running(p['pid'])
        self.mac.collect = self.collect
        self.mac.run(600)
        self.assert_counting(sorted(FOUR))

    def collect(self, now):
        free = self.mac.memory_available()
        self.c.hardware = {
            'chip': self.mac.chip,
            'memoryTotalGB': self.mac.memory_gb,
            'memoryAvailableGB': free,
            'memoryUsedGB': self.mac.memory_gb - free,
            'cpuTemp': 50,
            'gpuTemp': 55,
            'thermal': 'Nominal',
        }
        self.c.hardware_at = now
        self.c.collect(now)

    def assert_counting(self, models):
        snap = self.c.snapshot
        session = snap['provider']['session']
        self.assertEqual(session['models'], models)
        self.assertEqual(snap['pulse']['models'], models)  # the chart's label
        self.assertEqual(session['status'], 'active')
        self.assertEqual(
            session['performance']['status'], 'counting', snap['provider']['tracking']['detail']
        )
        self.assertGreater(session['performance']['seconds'], 0)
        self.assertEqual(self.mac.errors, [])
        return session

    def plist_models(self):
        args = self.db.plist_args()
        return [args[i + 1] for i, a in enumerate(args) if a == '--model']

    def own_commands(self):
        return [argv for _, argv in self.db.bloomgauge_commands() if argv[:2] != ['models', 'list']]

    def to_pair_by_restart(self):
        table = self.db.read_config()
        table['backend']['enabled_models'] = [GEMMA, QWEN]
        self.db.write_config(table)
        self.assertEqual(self.db.user_run('restart').returncode, 0)

    def test_a_pair_after_a_restart_counts_under_its_own_label(self):
        before = self.c.snapshot['provider']['session']
        self.to_pair_by_restart()
        self.mac.run(300)
        session = self.assert_counting(PAIR)
        self.assertNotEqual(session['id'], before['id'])
        self.assertEqual(session['startReason'], 'service_restarted')
        # BloomGauge only read and warmed: the user's launch agent and choice are untouched.
        self.assertEqual(self.plist_models(), list(FOUR))
        self.assertEqual(self.own_commands(), [])

    def test_a_pair_switched_in_the_same_process_counts(self):
        pid = self.mac.raw()['pid']
        result = self.db.user_run('switch', '--model', GEMMA, '--model', QWEN)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.mac.run(300)
        self.assertEqual(self.mac.raw()['pid'], pid)
        self.assertEqual(self.assert_counting(PAIR)['startReason'], 'model_changed')
        self.assertEqual(self.own_commands(), [])

    def test_the_four_models_count_again_after_the_pair(self):
        self.to_pair_by_restart()
        self.mac.run(300)
        pair = self.assert_counting(PAIR)
        result = self.db.user_run('switch', *[a for m in FOUR for a in ('--model', m)])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.mac.run(120)
        self.assertNotEqual(self.assert_counting(sorted(FOUR))['id'], pair['id'])
        self.assertEqual(self.own_commands(), [])


if __name__ == '__main__':
    unittest.main()
