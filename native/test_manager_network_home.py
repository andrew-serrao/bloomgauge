"""Macs like yours' figures the Manager still reads (the network home went with the home model in
1.66): NetworkEvidence.dedicated_table and class_data, load chances, and the last resort's ranking.
Flow is the end-to-end harness other tests build on."""

import copy
import unittest
from unittest.mock import Mock, patch

import manager
import test_manager as tm
from demand_targets import GEMMA
from network_evidence import NetworkEvidence
from optimizer import Optimizer
from test_fixtures_demand import NOW, decision as base_view
from test_network_evidence import GPT, HOUR, PRICING, Base

CELL = 'M5 Pro|48'
QWEN = 'qwen3.6-35b-a3b-vl-mtp-mxfp8'


def est(usd, low=None, providers=6, windows=288, hours=24, source='cell', dedicated=True):
    """A NetworkEvidence estimate as dedicated_table returns it (only the fields used)."""
    return {
        'usd_per_h': usd,
        'low': usd * 0.4 if low is None else low,
        'providers': providers,
        'windows': windows,
        'hours_seen': hours,
        'source': source,
        'dedicated_only': dedicated,
    }


def net(models, neighbours=None, updated=NOW - 120, cell=CELL):
    return {'cell': cell, 'updatedAt': updated, 'models': models, 'neighbours': neighbours or {}}


def own(model, rate, hours=10, end=NOW):
    return {model: {'minutes': tm.minutes(rate, hours, end)}}


# Sep 27-28 on an M5 Pro 48 (poll copy by day + this app's rows by night): dedicated gemma about
# $0.048/h over 24 h, a gpt-oss box about $0.011/h.
MODELS = {GEMMA: est(0.048, 0.010), GPT: est(0.011, 0.001, providers=5)}


class DedicatedTableTests(Base):
    def test_exact_cell_dedicated_boxes_only_with_neighbours_apart(self):
        now = HOUR + 1800
        self.network_row(HOUR)
        for hour in (HOUR - 3600, HOUR):
            self.put(hour, 'M5 Pro|48', GEMMA, providers=6, mean=300)
            self.put(hour, 'M5 Pro|48', GPT, providers=4, mean=500)  # too few here ...
            self.put(hour, 'M5 Pro|64', GPT, providers=3, mean=500)  # ... with the 64 GB boxes: 7
            self.put(hour, 'M5 Pro|48', QWEN, dedicated=0, providers=9, mean=900)  # mixed: never
        self.e.last_window = {'at': now - 60}
        t = self.e.dedicated_table([GEMMA, GPT, QWEN], 'M5 Pro|48', hours=24, now=now)
        self.assertEqual((t['cell'], t['hours'], t['updatedAt']), ('M5 Pro|48', 24, now - 60))
        self.assertEqual(list(t['models']), [GEMMA])
        g = t['models'][GEMMA]
        facts = (g['source'], g['dedicated_only'], g['providers'], g['hours_seen'])
        self.assertEqual(facts, ('cell', True, 6, 2))
        self.assertEqual(g['windows'], 24)
        self.assertEqual(list(t['neighbours']), [GPT])
        near = t['neighbours'][GPT]
        self.assertEqual((near['source'], near['providers']), ('neighbour', 7))
        same = self.e.estimate(GEMMA, 'M5 Pro|48', hours=24, now=now)
        self.assertEqual(g, {**same, 'hours_seen': 2})
        self.assertEqual(self.e.dedicated_table([GEMMA], None, now=now)['models'], {})  # no cell

    def test_class_data_counts_ten_minute_windows_with_three_boxes(self):
        import similar_class

        now = HOUR + 1800
        self.network_row(HOUR)
        for i in range(9):
            hour = HOUR - i * 3600
            self.put(hour, 'M5 Max|64', GEMMA, providers=6, mean=300)  # 12 windows, 6 a window
            self.put(hour, 'M4 Max|36', GEMMA, providers=2, mean=300)  # 2 a window: never counts
            self.put(hour, 'M4 Max|36', GPT, dedicated=0, providers=9, mean=300)  # mixed: never
        data = self.e.class_data(hours=24, now=now)
        self.assertEqual(data['M5 Max|64'][GEMMA]['windows'], 9 * 12 * 300 / 600)
        self.assertGreater(data['M5 Max|64'][GEMMA]['usdPerHour'], 0)
        self.assertEqual(data['M4 Max|36'][GEMMA]['windows'], 0)
        self.assertNotIn(GPT, data['M4 Max|36'])
        self.assertEqual(similar_class.with_data(data), ['M5 Max|64'])
        # Cached for CLASS_DATA_SECONDS.
        self.put(HOUR, 'M3 Max|64', GEMMA, providers=6, mean=300)
        self.assertNotIn('M3 Max|64', self.e.class_data(hours=24, now=now + 60))
        self.assertIn('M3 Max|64', self.e.class_data(hours=24, now=now + 901))


class Flow(tm.Harness):
    """The whole path on a Mac whose cell has Macs-like-yours figures for 'a' and 'b'."""

    def setUp(self):
        super().setUp()
        self.o.state['manager'] = {}  # a new user: nothing learned yet
        self.o.state['models'] = ['a', 'b']
        self.ne = NetworkEvidence(
            self.h, lambda: set(), lambda: {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48.0}
        )
        self.ne.set_pricing(PRICING)  # a and b at the fallback list price
        self.o.network_evidence = self.ne
        hour0 = int(self.now // 3600) * 3600
        with self.h.lock:
            for hour in range(hour0 - 23 * 3600, hour0 + 3600, 3600):
                for model, mean in (('a', 50.0), ('b', 500.0)):
                    self.h.db.execute(
                        'INSERT INTO network_cell_rates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                        (hour, CELL, model, 1, 6, 12, 72, mean, mean, mean / 10, 0.0, None, 100.0),
                    )
                self.h.db.execute(
                    'INSERT INTO network_cell_rates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (hour, '*', '*', 0, 500, 12, 12, 1e5, 1e5, 0.0, 0.0, 2000.0, 150.0),
                )
            self.h.db.commit()
        self.ne.last_window = {'at': self.now - 60}
        legacy = base_view()
        legacy['currentModel'] = 'a'
        self.o.demand_auto.evaluate = Mock(return_value=legacy)
        self.o.demand_auto.evidence = Mock(return_value=(own('a', 0.004, 10, self.now), {}))
        self.provider_status = 'running'
        self.o.provider_control.inspect = Mock(side_effect=self.provider)
        self.control = self.o.automatic_control

    def provider(self):
        model, options, environment = self.o.read_options()
        return {
            'status': self.provider_status,
            'version': '0.9.10',
            'model': model,
            'options': options,
            'environment': environment,
            'raw': copy.deepcopy(self.o.raw),
            'disabled': False,
        }

    def decide(self, offset=0):
        now = self.now + offset
        d = Optimizer.demand_decision(self.o, now)
        self.o.last_demand_decision = copy.deepcopy(d)
        self.o.manager.remember(d, now)
        return d


def chance(e, share):
    return {**e, 'loadChance': share}


class LoadChanceTests(unittest.TestCase):
    """b53 load chance (BK Strategy Lab, Oct 3): a model Macs like yours earn well on while it's
    loaded, but that Macs of this class load only part of the time, counts at what a switch here
    can expect: $/h and its lower bound times that chance."""

    def test_tables_carry_the_chance_and_bad_ones_are_ignored(self):
        table = net({GEMMA: est(0.048), GPT: est(0.011)}, {QWEN: est(0.09, source='neighbour')})
        got = manager.with_load_chances(table, {GEMMA: 0.5, QWEN: 0.2})
        self.assertEqual(got['models'][GEMMA]['loadChance'], 0.5)
        self.assertNotIn('loadChance', got['models'][GPT])
        self.assertEqual(got['neighbours'][QWEN]['loadChance'], 0.2)
        self.assertNotIn('loadChance', table['models'][GEMMA])  # a copy
        self.assertIs(manager.with_load_chances(table, {}), table)
        self.assertIsNone(manager.with_load_chances(None, {GEMMA: 0.5}))
        for bad in (None, 'x', -0.1, 1.5, float('nan'), True):
            self.assertEqual(manager.load_chance({'loadChance': bad}), 1.0, bad)
        self.assertIs(manager.expected(MODELS[GEMMA]), MODELS[GEMMA])

    def test_manager_control_reads_this_macs_class_and_checks_the_answer(self):
        class Evidence:
            def own_cell(self):
                return CELL

            def dedicated_table(self, models, hours, now, basis):
                return net({k: est(0.048) for k in models})

        asked = []

        class View:
            answer = {GEMMA: 0.4, GPT: 2, 'other': 0.5}

            def load_chances(self, cell, models, now):
                asked.append((cell, sorted(models)))
                return self.answer

        control = manager.ManagerControl.__new__(manager.ManagerControl)
        control.o = Mock(network_evidence=Evidence(), network_view=View())
        control.network_cache = (None, None)
        got = control.network_evidence({GEMMA, GPT}, NOW)
        self.assertEqual(asked, [(CELL, [GEMMA, GPT])])
        self.assertEqual(got['models'][GEMMA]['loadChance'], 0.4)
        self.assertNotIn('loadChance', got['models'][GPT])  # 2 is no chance
        View.answer = Mock()
        self.assertEqual(control.load_chances([GEMMA], NOW), {})
        View.answer = None
        self.assertEqual(control.load_chances([GEMMA], NOW), {})
        control.o = Mock(network_evidence=Evidence(), network_view=None)
        self.assertEqual(control.load_chances([GEMMA], NOW), {})

    def test_the_last_resort_ranks_downloaded_models_the_same_way(self):
        fitting = {GEMMA: 15, QWEN: 20}
        models = {GEMMA: est(0.048, 0.010), QWEN: est(0.03, 0.008)}
        self.assertEqual(manager.fitting_pick(fitting, net(models), None, NOW), (GEMMA, 'network'))
        models[GEMMA] = chance(models[GEMMA], 0.2)
        self.assertEqual(manager.fitting_pick(fitting, net(models), None, NOW), (QWEN, 'network'))


class WaveReadingTests(unittest.TestCase):
    """Small-request waves are read with or without a model to run (Oct 29 review): with none
    (a new Mac, nothing serving), Recommended's wave check still needs them."""

    WAVES = {'models': {QWEN: {'on': True, 'completion': 312, 'usual': 2400}}}

    def control(self):
        test = self

        class Evidence:
            def own_cell(self):
                return CELL

        class View:
            def waves(self, cell, now):
                test.assertEqual(cell, CELL)
                return test.WAVES

        control = manager.ManagerControl.__new__(manager.ManagerControl)
        control.o = Mock(
            network_evidence=Evidence(), network_view=View(), ceiling_check=None, catalog=[]
        )
        return control

    def test_the_class_comes_from_the_evidence_else_this_mac(self):
        control = self.control()
        self.assertEqual(control.waves(None, NOW), self.WAVES)
        self.assertEqual(control.waves({'cell': CELL}, NOW), self.WAVES)
        control.o.network_view = None
        self.assertIsNone(control.waves(None, NOW))

    def test_with_no_model_to_run_the_decision_still_sees_the_waves(self):
        control = self.control()
        control.fit = lambda settings, live, raw, rows, current, now: (rows, set())
        control.home = lambda *a: None
        control.watchdog_view = lambda *a: None
        control.recommender = Mock(look=Mock(return_value=None))
        control.follow = lambda m, home, *a: home
        seen = []
        with patch.object(manager, 'decide', side_effect=lambda d, s, c, n: seen.append(c) or {}), \
                patch.object(manager, 'note_decision', create=True):  # fmt: skip
            control.decide({'currentModel': None}, {'manager': {}}, {}, None, [], NOW)
        self.assertIsNone(seen[0]['home'])
        self.assertEqual(seen[0]['waves'], self.WAVES)
        asked = control.recommender.look.call_args.kwargs
        if 'waves' in asked:  # Recommended's own wave check (#173)
            self.assertEqual(asked['waves'], self.WAVES)


if __name__ == '__main__':
    unittest.main()
