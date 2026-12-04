"""capacity_feed.py: the public capacity feed as this Mac reads it (load per warm provider, recent
windows, the usual level), this Mac's pay calibration and its paid work on a model.

Also the shared fixtures the switch-rules and cache tests read: every model on one pay curve
(calibration, paying), Gemma + Qwen3.8 candidate rows, and Sep 29 2026's real feed for gemma and
Qwen3.8 (spike_sep29_fixture.json, load_fixture). Beta 58: these were the demand-spike lane's tests
(test_spike_excursions.py) before the lane was deleted.
"""

import contextlib
import json
import pathlib
import unittest
from types import SimpleNamespace
from unittest import mock

import capacity_feed as cf
import pay_calibration as pc
import test_manager_excursions as tx
from history import History
from optimizer_store import OptimizerStore
from test_fixtures_demand import NOW

GEMMA = tx.GEMMA
Q38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
BONSAI = 'ternary-bonsai-2-27b'
NEMO = 'nvidia-nemotron-3.5-lightning'
FIXTURE = pathlib.Path(__file__).with_name('spike_sep29_fixture.json')
MINUTE = 60
# Sep 29 2026 on the real feed: Qwen3.8 went from ~0.15 to ~1.0-1.5 per warm Mac at 19:28 CDT.
SEP29_START = 1790719200  # 17:00 CDT
SEP29_SPIKE = SEP29_START + 2 * 3600 + 28 * MINUTE  # 19:28
SEP29_END = 1790733276  # the feed's last sample, 20:54:36


def flat(value, start, end, step=30, joining=None):
    """(at, pressure, joining) samples every `step` seconds in (start, end]: joining (the load
    this Mac would see once it joins) is the pressure unless given, as with many warm providers."""
    j = value if joining is None else joining
    return [(start + k * step, value, j) for k in range(1, int((end - start) // step) + 1)]


def calibration(at=NOW, home=GEMMA, models=(Q38, BONSAI, NEMO, tx.QWEN), factors=None, exponent=1.0):
    """A usable pay calibration at `at` (pay_calibration.calibration, fitted that day): home and
    `models` on one pay curve, $0.10 per warm hour x (load + 0.01) ** exponent, with R3 factors 1
    unless `factors` gives them. At exponent 1 a model earns (its joining load + 0.01) / (home's
    load + 0.01) x home's pay: at 1.2 per warm Mac against gemma's 0.2, about 5.8x."""
    every = (home, *(m for m in models if m != home))
    curve = {'level': 0.1, 'exponent': exponent, 'hours': 20.0, 'periods': 40}
    same = {'realized': 2.0, 'predicted': 2.0, 'hours': 20.0, 'periods': 40}
    cal = pc.calibration(
        None,
        None,
        at,
        home,
        fits={at - 3600: {m: dict(curve) for m in every}},
        scored={m: dict(same) for m in every},
    )
    for m, f in (factors or {}).items():
        cal['models'][m]['factor'] = f
    return cal


def paying(*models, **kw):
    """This Mac's PayCalibration (the manager's real path) patched to calibration(): home and
    `models` on one pay curve."""
    return mock.patch.object(
        pc.PayCalibration,
        'current',
        lambda self, account, device, home, now: calibration(now, home, models, **kw),
    )


def rows(selected=True, after=40, required=30):
    return [
        {**tx.row(GEMMA, required=22), 'name': 'Gemma 4 26B'},
        {**tx.row(Q38, after=after, required=required, selected=selected), 'name': 'Qwen 3.8 27B'},
    ]


def load_fixture():
    """Sep 29's feed: (data, model -> [(at, pressure, joining)], model -> [(at, active + queued)])."""
    data = json.loads(FIXTURE.read_text())
    models = data['models']
    samples = {m: [] for m in models}
    loads = {m: [] for m in models}
    for at, index, active, queued, warm, _ in data['rows']:
        samples[models[index]].append((at, cf.pressure(active, queued, warm), cf.joining(active, queued, warm)))
        loads[models[index]].append((at, active + queued))
    return data, samples, loads


class WordsTests(unittest.TestCase):
    def test_short_names_and_labels(self):
        self.assertEqual(cf.short(Q38), 'Qwen 3.8')
        self.assertEqual(cf.short(GEMMA), 'gemma')
        self.assertEqual(cf.short('openai/gpt-oss-20b'), 'gpt-oss')
        self.assertEqual(cf.label(Q38, {Q38: {'name': 'Qwen 3.8 27B'}}), 'Qwen 3.8 27B')
        # an id isn't a name; the fallback is the app's one name made from the id (serving_health)
        self.assertEqual(cf.label(Q38, {Q38: {'name': Q38}}), 'Qwen 3.8 27B MTP')
        self.assertEqual(cf.label(Q38), 'Qwen 3.8 27B MTP')
        self.assertEqual(cf.label(GEMMA), 'Gemma 4 26B')
        self.assertEqual(cf.label('qwen3.5-35b-a3b'), 'Qwen 3.5 35B A3B')

    def test_load_figures(self):
        self.assertEqual((cf.load(1.2), cf.load(0.05), cf.load(0.7), cf.load(None)), ('1.2', '0.05', '0.7', '?'))
        self.assertEqual(cf.per_mac(1.2), '1.2 requests per warm Mac')
        self.assertEqual(cf.per_mac(float('nan')), 'unknown load')

    def test_load_text_matches_the_overviews_on_every_shared_case(self):
        """lib/pay-zones.ts pressureText is the one text for Load; lib/load-text.test.mjs runs the
        same cases through it (the 1.63 consistency audit: 0.43 read 0.4 here, 0.43 there)."""
        import json, os

        cases = json.load(open(os.path.join(os.path.dirname(__file__), 'load_text_cases.json')))['cases']
        for value, text in cases:
            self.assertEqual(cf.load(value), text, value)

    def test_pressure_and_joining(self):
        self.assertEqual(cf.pressure(30, 10, 20), 2.0)
        self.assertEqual(cf.pressure(3, 0, 0), 3.0)  # no warm provider counts as one
        self.assertEqual(cf.joining(30, 10, 19), 2.0)  # one more warm provider: this Mac

    def test_windows_take_medians_and_need_enough_samples(self):
        now = NOW
        samples = flat(0.5, now - 1200, now - 600) + flat(1.0, now - 600, now, joining=0.9)
        w = cf.windows(samples, now, 600, 2, 10)
        self.assertEqual([x['pressure'] for x in w], [0.5, 1.0])
        self.assertEqual([x['joining'] for x in w], [0.5, 0.9])
        self.assertEqual([x['samples'] for x in w], [20, 20])
        thin = cf.windows(samples[-5:], now, 600, 1, 10)[0]
        self.assertEqual((thin['pressure'], thin['joining'], thin['samples']), (None, None, 5))
        # (at, pressure) pairs carry no joining load.
        pairs = [(at, p) for at, p, _ in samples]
        self.assertIsNone(cf.windows(pairs, now, 600, 1, 10)[0]['joining'])

    def test_pay_summary(self):
        self.assertIsNone(cf.pay_summary(None))
        cal = calibration(NOW)
        s = cf.pay_summary(cal)
        self.assertEqual((s['status'], s['at']), (cal['status'], cal['at']))


class FeedReaderTests(unittest.TestCase):
    """FeedReader reads the capacity feed, the usual level, this Mac's pay calibration (R4) and
    its paid work."""

    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.priced = []

        def current(account, device, home, now):
            self.priced.append((account, device, home, now))
            return calibration(now, home)

        self.o = SimpleNamespace(h=self.h, store=self.store, pay_calibration=SimpleNamespace(current=current))
        self.data = cf.FeedReader(self.o)

    def feed(self, model, start, end, active, warm, step=30):
        with self.h.lock:
            self.h.db.executemany(
                'INSERT OR IGNORE INTO opt_network VALUES(?,?,?,?,?,?)',
                [(int(at), model, active, 0, warm, warm) for at in range(int(start), int(end), step)],
            )
            self.h.db.commit()

    def test_samples_are_the_latest_per_30_seconds_with_the_joining_load(self):
        now = NOW
        self.feed(Q38, now - 1500, now, 120, 100)
        self.feed(GEMMA, now - 1500, now, 40, 200)
        s = self.data.samples([Q38, GEMMA], now - 600, now)
        self.assertEqual({p for _, p, _ in s[Q38]}, {1.2})
        # R4: the load this Mac would see once it joins, 120 / (100 + 1).
        self.assertEqual({round(j, 4) for _, _, j in s[Q38]}, {1.1881})
        self.assertEqual({p for _, p, _ in s[GEMMA]}, {0.2})
        self.assertEqual(len(s[Q38]), len([at for at in range(int(now) - 1500, int(now), 30) if at > now - 600]))
        self.assertEqual(cf.capacity_samples(self.h, [], now - 600, now), {})

    def test_usual_level_time_of_day_first_else_yesterday(self):
        now = NOW
        # Yesterday around this time (no 30-day time-of-day level yet): the fallback usual.
        self.feed(Q38, now - 86400 - 3600, now - 86400 + 3600, 19, 100)
        self.feed(GEMMA, now - 86400 - 3600, now - 86400 + 3600, 60, 200)
        usual = self.data.usual([GEMMA, Q38], now)
        self.assertEqual(usual[Q38], {'pressure': 0.19, 'scope': 'yesterday'})
        self.assertEqual(usual[GEMMA], {'pressure': 0.3, 'scope': 'yesterday'})

    def test_the_time_of_day_usual_level_comes_first(self):
        now = NOW
        for day in range(1, 8):  # a week of the same hours: demand_alerts.usual_levels
            self.feed(Q38, now - day * 86400 - 3 * 3600, now - day * 86400 + 3600, 15, 100)
            self.feed(GEMMA, now - day * 86400 - 3 * 3600, now - day * 86400 + 3600, 60, 200)
        self.assertEqual(self.data.usual([GEMMA, Q38], now)[Q38], {'pressure': 0.15, 'scope': 'time-of-day'})

    def test_this_macs_pay_calibration_and_without_one_a_status(self):
        cal = self.data.pay({'account': 'acct', 'device': 'mac'}, GEMMA, NOW)
        self.assertEqual((cal['status'], cal['home']), ('ok', GEMMA))
        self.assertEqual(self.priced, [('acct', 'mac', GEMMA, NOW)])

        def broken(account, device, home, now):
            raise OSError('busy')

        for name, calibrator, status in (
            ('none', None, 'unavailable'),
            ('raises', SimpleNamespace(current=broken), 'error'),
        ):
            with self.subTest(name):
                self.o.pay_calibration = calibrator
                with self.assertLogs('bloom.capacity_feed', 'ERROR') if calibrator else contextlib.nullcontext():
                    cal = self.data.pay({}, GEMMA, NOW)
                self.assertEqual((cal['status'], cal['home']), (status, GEMMA))

    def test_paid_work_from_ready_minutes_or_credits(self):
        now = NOW
        live = {'account': 'acct', 'device': 'mac'}
        self.assertEqual(self.data.paid(live, Q38, now - 1200, now), {'model': Q38, 'since': now - 1200, 'lastAt': None})
        self.assertIsNone(self.data.paid(live, Q38, None, now))
        with self.h.lock:
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', int((now - 600) // 60 * 60), Q38, 60, 2, 100, 10),
            )
            self.h.db.commit()
        # A ready minute with jobs counts at its end.
        self.assertEqual(self.data.paid(live, Q38, now - 1200, now)['lastAt'], int((now - 600) // 60 * 60) + 60)
        with self.h.lock:
            self.store.identity('mac', 'p')
            self.h.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)', ('acct', 1, 'p', now - 300, Q38, 500, 10)
            )
            self.h.db.commit()
        self.assertEqual(self.data.paid(live, Q38, now - 1200, now)['lastAt'], now - 300)
        # Work before the trip started doesn't count.
        self.assertIsNone(self.data.paid(live, Q38, now - 200, now)['lastAt'])


class Sep29FixtureTests(unittest.TestCase):
    def test_the_feed_holds_the_spike(self):
        data, samples, loads = load_fixture()
        home, model = data['models']
        self.assertEqual((home, model), (GEMMA, Q38))
        before = [p for at, p, _ in samples[model] if at < SEP29_SPIKE - 10 * MINUTE]
        after = [p for at, p, _ in samples[model] if SEP29_SPIKE + 10 * MINUTE <= at <= SEP29_END]
        self.assertLess(max(before), 0.5)
        self.assertGreater(min(after), 0.5)
        self.assertEqual(max(at for at, _ in loads[model]), SEP29_END)


if __name__ == '__main__':
    unittest.main()
