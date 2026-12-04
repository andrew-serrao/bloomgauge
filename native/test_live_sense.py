"""live_sense.py: the shadow Manager that scales expected pay by live load. It only logs."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import bloom_events
import live_sense as ls
from history import History
from optimizer_store import OptimizerStore
from test_recommend import GEMMA, NOW, QWEN9, QWEN36, ROWS, est


class FactorTests(unittest.TestCase):
    def test_scales_by_load_now_over_last_hour(self):
        self.assertAlmostEqual(ls.factor(1.5, 1.0), 1.5)
        self.assertAlmostEqual(ls.factor(0.5, 1.0), 0.5)

    def test_clamped(self):
        self.assertEqual(ls.factor(100, 1), ls.FACTOR_MAX)
        self.assertEqual(ls.factor(0.001, 1), ls.FACTOR_MIN)

    def test_missing_or_bad_reading_is_one(self):
        for now_load, base in ((None, 1), (1, None), (float('nan'), 1), (-1, 1), (True, 1)):
            self.assertEqual(ls.factor(now_load, base), 1.0)

    def test_quiet_hour(self):
        self.assertEqual(ls.factor(0, 0), 1.0)
        self.assertEqual(ls.factor(0.2, 0), ls.FACTOR_MAX)

    def test_fast_keeps_estimates_without_pay(self):
        out = ls.fast({GEMMA: est(0.01), QWEN9: None}, {GEMMA: (2.0, 1.0)})
        self.assertAlmostEqual(out[GEMMA]['usdPerHour'], 0.02)
        self.assertEqual(out[GEMMA]['factor'], 2.0)
        self.assertIsNone(out[QWEN9])


class ExploreTests(unittest.TestCase):
    def test_unproven_by_rising_load_never_the_serving_one(self):
        scaled = {
            GEMMA: {**est(0.01, 'network'), 'factor': 3.0},  # serving: never a trial
            QWEN9: {**est(0.02, 'class'), 'factor': 1.2},  # list-priced class: unproven
            QWEN36: {**est(0.001, 'network'), 'factor': 2.0},
        }
        self.assertEqual(ls.explore(scaled, ROWS, GEMMA, ()), [QWEN36, QWEN9])

    def test_own_and_shared_pay_are_proven(self):
        shared = {**est(0.02, 'class'), 'basis': {'source': 'shared'}, 'factor': 4.0}
        scaled = {QWEN9: {**est(0.02), 'factor': 4.0}, QWEN36: shared}
        self.assertEqual(ls.explore(scaled, ROWS, GEMMA, ()), [])


def ranked(*pairs):
    return {'model': pairs[0][0], 'ranked': [{'model': m, 'usdPerHour': u} for m, u in pairs]}


def mem(**gb):
    return [{'id': m, 'memoryGB': g} for m, g in gb.items()]


class TieTests(unittest.TestCase):
    def test_no_tie_outside_five_percent(self):
        self.assertIsNone(ls.tie_break(ranked(('a', 1.0), ('b', 0.94)), mem(a=30, b=10), set()))

    def test_smaller_memory_breaks_the_tie(self):
        out = ls.tie_break(ranked(('a', 1.0), ('b', 0.96)), mem(a=30, b=10), {'a'})
        self.assertEqual((out['model'], out['by'], out['shadow']), ('b', 'ram', 'a'))

    def test_needs_machines_when_memory_is_equal_or_missing(self):
        for rows in (mem(a=20, b=20), mem(a=20), []):
            out = ls.tie_break(ranked(('a', 1.0), ('b', 0.97)), rows, {'b'})
            self.assertEqual((out['model'], out['by']), ('b', 'needs'))

    def test_nothing_between_them_keeps_the_pick(self):
        out = ls.tie_break(ranked(('a', 1.0), ('b', 0.97)), mem(a=20, b=20), set())
        self.assertEqual((out['model'], out['by'], out['tied']), ('a', None, ['a', 'b']))

    def test_bad_input_is_no_tie(self):
        self.assertIsNone(ls.tie_break(None, [], set()))
        self.assertIsNone(ls.tie_break({'model': 'a', 'ranked': []}, [], set()))


class SensorTieTests(unittest.TestCase):
    def test_off_by_default(self):
        with mock.patch.dict(os.environ, clear=False):
            os.environ.pop(ls.TIE_ENV, None)
            self.assertFalse(ls.tie_enabled())


class SensorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        bloom_events.reset(log_dir=self.dir, clock=lambda: NOW)
        self.addCleanup(bloom_events.reset)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        OptimizerStore(self.h)  # makes opt_network
        self.o = SimpleNamespace(h=self.h)

    def feed(self, model, start, end, active, warm):
        with self.h.lock:
            self.h.db.executemany(
                'INSERT OR IGNORE INTO opt_network VALUES(?,?,?,?,?,?)',
                [(at, model, active, 0, warm, warm) for at in range(int(start), int(end) + 1, 30)],
            )
            self.h.db.commit()

    def lines(self):
        path = Path(self.dir) / 'events.log'
        return path.read_text().splitlines() if path.exists() else []

    def observe(self, sensor, estimates, now=NOW, current=GEMMA, found=None):
        sensor.observe(self.o, estimates, ROWS, current, GEMMA, (), None, found, now)

    def test_rising_load_flips_the_shadow_pick_and_moves_nothing(self):
        # Qwen 9B: 10 busy of 100 warm for the hour, then 40 in the last 5 minutes.
        self.feed(QWEN9, NOW - 3600, NOW - 300, 10, 100)
        self.feed(QWEN9, NOW - 299, NOW, 40, 100)
        self.feed(GEMMA, NOW - 3600, NOW, 20, 100)
        estimates = {GEMMA: est(0.010), QWEN9: est(0.008)}
        before = {k: dict(v) for k, v in estimates.items()}
        s = ls.Sensor()
        self.observe(s, estimates, found={'model': GEMMA})
        self.assertEqual(estimates, before)  # the Manager's figures are untouched
        self.assertEqual((s.last['model'], s.last['recommended']), (QWEN9, GEMMA))
        line = next(l for l in s.last['lines'] if l['model'] == QWEN9)
        self.assertAlmostEqual(line['load'], 0.4)
        self.assertGreater(line['factor'], 2)
        text = self.lines()
        self.assertTrue(any(' sense.shadow model=Qwen3.5-9B current=gemma' in l and 'agree=no' in l for l in text))
        self.assertEqual(sum(' sense.model ' in l for l in text), 2)
        self.assertEqual(text[1].split(' sense.model ')[1].split()[0], 'model=' + GEMMA)  # serving first

    def test_flat_load_agrees_with_recommended(self):
        for m in (GEMMA, QWEN9):
            self.feed(m, NOW - 3600, NOW, 20, 100)
        s = ls.Sensor()
        self.observe(s, {GEMMA: est(0.010), QWEN9: est(0.008)}, found={'model': GEMMA})
        self.assertEqual(s.last['model'], GEMMA)
        self.assertTrue(any('agree=yes' in l for l in self.lines()))

    def test_once_per_five_minutes(self):
        self.feed(GEMMA, NOW - 3600, NOW + 600, 20, 100)
        s = ls.Sensor()
        self.observe(s, {GEMMA: est(0.01)})
        self.observe(s, {GEMMA: est(0.01)}, now=NOW + 60)
        self.observe(s, {GEMMA: est(0.01)}, now=NOW + 295)
        self.assertEqual(sum(' sense.shadow ' in l for l in self.lines()), 2)

    def test_without_history_or_feed_it_is_quiet(self):
        s = ls.Sensor()
        s.observe(SimpleNamespace(), {GEMMA: est(0.01)}, ROWS, GEMMA, GEMMA, (), None, None, NOW)
        self.assertIsNone(s.last)
        self.observe(s, {GEMMA: est(0.01)})  # no feed: factor 1, still logs the shadow
        self.assertEqual(s.last['lines'][0]['factor'], 1.0)

    def test_tie_is_logged_only_when_on_and_moves_nothing(self):
        for m in (GEMMA, QWEN9):
            self.feed(m, NOW - 3600, NOW, 20, 100)
        rows = [{**r, 'memoryGB': 30 if r['id'] == GEMMA else 10} for r in ROWS]
        estimates = {GEMMA: est(0.0100), QWEN9: est(0.0098)}
        before = {k: dict(v) for k, v in estimates.items()}
        off, on = ls.Sensor(), ls.Sensor()
        with mock.patch.dict(os.environ, {ls.TIE_ENV: '0'}):
            off.observe(self.o, estimates, rows, GEMMA, GEMMA, (), None, None, NOW)
        self.assertIsNone(off.last['tie'])
        with mock.patch.dict(os.environ, {ls.TIE_ENV: '1'}):
            on.observe(self.o, estimates, rows, GEMMA, GEMMA, (), None, None, NOW)
        self.assertEqual((on.last['tie']['model'], on.last['tie']['by']), (QWEN9, 'ram'))
        self.assertEqual(on.last['model'], GEMMA)  # the plain shadow pick is unchanged
        self.assertEqual(estimates, before)

    def test_never_raises(self):
        s = ls.Sensor()
        broken = SimpleNamespace(h=SimpleNamespace(db=None, lock=None))
        s.observe(broken, {GEMMA: est(0.01)}, ROWS, GEMMA, GEMMA, (), None, None, NOW)
        self.assertIsNone(s.last)


if __name__ == '__main__':
    unittest.main()
