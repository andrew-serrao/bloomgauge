"""A brand-new Darkbloom model BloomGauge's code has never heard of, end to end: Thinking Machines'
Inkling 2 Mini as Darkbloom listed it (catalog, /v1/pricing, /v1/stats). Nothing in the app names
it, so every step must take it from the catalog and network data alone: whether this Mac may run
it (optimizer.candidates, model_fit), its expected pay (expected_pay tiers), whether Recommended
and the Manager move to it (recommend.pick / follow, explore), the unpaid-build rule
(unpaid_builds) and its name (serving_health.label; lib/model-label.test.mjs for the app's)."""

import sqlite3
import tempfile
import threading
import unittest
from unittest import mock
from unittest.mock import Mock

import expected_pay as ep
import explore
import model_fit
import recommend
import serving_health
import unpaid_builds as ub
from expected_pay import EPOCH, HOUR
from history import History
from optimizer import Optimizer, spaced_catalog
from test_expected_pay import feed, minutes

INKLING = 'thinkingmachines/Inkling-2-Mini'
GEMMA = 'gemma-4-26b-qat-4bit'
NAME = 'Thinking Machines: Inkling 2 Mini'
UNTIL = EPOCH + 30 * HOUR
DAY = 86400

# Darkbloom's /v1/models/catalog row for it, as listed.
CATALOG_ROW = {
    'id': INKLING,
    'display_name': NAME,
    'size_gb': 20.19,
    'total_size_bytes': 20191518946,
    'min_ram_gb': 64,
    'status': 'active',
    'active': True,
    'required_provider_capabilities': [],
}
GEMMA_ROW = {
    'id': GEMMA,
    'display_name': 'Gemma 4 26B',
    'size_gb': 15.6,
    'total_size_bytes': 15641239295,
    'min_ram_gb': 36,
    'status': 'beta',
    'active': True,
    'required_provider_capabilities': [],
}
# /v1/pricing (micro-USD per million tokens, as test_expected_pay's PRICING).
PRICING = {
    'prices': [
        {'model': INKLING, 'input_price': 26250, 'output_price': 105000},
        {'model': GEMMA, 'input_price': 80000, 'output_price': 130000},
    ]
}


def local(row):
    """`darkbloom models list --json`'s row for a downloaded catalog model (as fake_darkbloom's)."""
    return {
        'id': row['id'],
        'size_bytes': row['total_size_bytes'],
        'estimated_memory_gb': row['size_gb'],
        'template_render_ok': True,
    }


def hours(model, served=100, loaded=10, count=2):
    return [
        (model, UNTIL - k * HOUR, served, served, served * 1000, served * 500, loaded)
        for k in range(count, 0, -1)
    ]


def class_view(model, req=(40, 40)):
    """network_view's class rows for this Mac's class on `model` (it lists only hours with enough
    Macs of the class)."""
    return {
        'start': UNTIL - len(req) * HOUR,
        'models': [{'id': model, 'fits': True, 'reqH': list(req), 'usdH': [None] * len(req)}],
    }


def rows(*models):
    """The Manager's rows after its fit rule: available and downloaded."""
    return [{'id': m, 'available': True, 'downloaded': True, 'retired': False} for m in models]


class CandidateTests(unittest.TestCase):
    """The catalog x the local list: a model no code names is offered on memory alone."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.o = Optimizer(History(':memory:'), Mock(), tmp.name, threading.Event(), Mock())
        self.o.catalog = spaced_catalog([GEMMA_ROW, CATALOG_ROW])
        self.o.local = [local(GEMMA_ROW), local(CATALOG_ROW)]

    def row(self, memory_gb):
        live = {'provider': {'model': GEMMA}, 'hardware': {'memoryTotalGB': memory_gb}}
        found = self.o.candidates({}, {}, live, {'models': []})
        return next(r for r in found if r['id'] == INKLING)

    def test_a_128_gb_mac_may_run_it(self):
        r = self.row(128)
        self.assertTrue(r['available'], r['reason'])
        self.assertIsNone(r['reason'])
        self.assertEqual(r['name'], NAME)
        self.assertTrue(r['downloaded'])
        self.assertFalse(r['retired'])
        self.assertEqual(r['memoryGB'], 20.19)
        self.assertFalse(r['requiresRuntimeVerification'])
        self.assertFalse(model_fit.row_never_loads(CATALOG_ROW, 128))

    def test_a_48_gb_mac_is_held_out_by_the_catalogs_min_ram(self):
        r = self.row(48)
        self.assertFalse(r['available'])
        self.assertEqual(r['reason'], 'Exceeds this Mac’s memory eligibility')
        # The catalog's min_ram_gb 64 is the gate: Darkbloom's load rule alone would fit it.
        self.assertFalse(model_fit.row_never_loads(CATALOG_ROW, 48))
        self.assertTrue(self.row(64)['available'])


class EstimateTests(unittest.TestCase):
    """Its expected pay comes only from network data, and only a switchable tier moves the Mac."""

    def setUp(self):
        patcher = mock.patch.object(ep.bloom_events, 'emit_throttled')
        patcher.start()
        self.addCleanup(patcher.stop)
        # Gemma serves here and has its own pay: 0.6¢ an hour for the last two hours.
        self.own = {GEMMA: {'minutes': minutes(UNTIL - 2 * HOUR, UNTIL, 0.0001)}}

    def gather(self, db, view):
        return ep.gather(db, 'a', 'd', [GEMMA, INKLING], self.own, UNTIL, PRICING, view)

    def pick(self, estimates, previous=None):
        return recommend.pick(
            estimates, rows(GEMMA, INKLING), GEMMA, GEMMA, (), previous, None, UNTIL
        )

    def test_a_price_without_file_hours_or_own_hours_is_no_estimate_and_no_move(self):
        out = self.gather(feed(hours(GEMMA)), class_view(GEMMA))
        self.assertEqual(out[GEMMA]['tier'], 'own')
        self.assertIsNone(out[INKLING])
        r = self.pick(out)
        self.assertEqual(r['model'], GEMMA)
        self.assertNotIn(INKLING, [x['model'] for x in r['ranked']])
        s, moved = recommend.follow({}, r, GEMMA, {GEMMA, INKLING}, UNTIL)
        self.assertFalse(moved)
        self.assertEqual(recommend.target_of(s), GEMMA)
        # Exploration has nothing to try without an estimate either.
        self.assertEqual(explore.candidates(out, {GEMMA, INKLING}, GEMMA), [])

    def test_file_hours_without_its_class_are_rough_and_never_a_move(self):
        busy = hours(INKLING, served=1000, loaded=1)
        out = self.gather(feed(hours(GEMMA) + busy), class_view(GEMMA))
        e = out[INKLING]
        self.assertEqual(e['tier'], 'network')
        self.assertFalse(e['switchable'])
        self.assertGreater(e['usdPerHour'], out[GEMMA]['usdPerHour'])  # pays more, still Rough
        r = self.pick(out)
        self.assertEqual(r['model'], GEMMA)
        self.assertEqual([(x['model'], x['why']) for x in r['skipped']], [(INKLING, 'rough')])
        s, moved = recommend.follow({}, r, GEMMA, {GEMMA, INKLING}, UNTIL)
        self.assertFalse(moved)
        self.assertEqual(recommend.target_of(s), GEMMA)

    def test_class_rows_give_it_a_class_estimate_and_it_competes_like_any_model(self):
        view = class_view(INKLING, req=(400, 400))
        view['models'].append(class_view(GEMMA)['models'][0])
        out = self.gather(feed(hours(GEMMA) + hours(INKLING)), view)
        e = out[INKLING]
        self.assertEqual(e['tier'], 'class')
        self.assertTrue(e['switchable'])
        self.assertEqual(e['label'], 'Macs like yours')
        # 400 requests a Mac-hour of 1000 prompt and 500 output tokens at its own list price, x
        # this Mac's factor (from its own Gemma pay against Gemma's class).
        per_request = (1000 * 26250 + 500 * 105000) / 1e12
        self.assertAlmostEqual(e['basis']['usdPerRequest'], per_request)
        self.assertEqual(e['basis']['requestsPerMacHour'], 400)
        factor = e['basis']['ownFactor']
        self.assertAlmostEqual(e['usdPerHour'], 400 * per_request * ep.REALIZE_PRIOR * factor)
        self.assertGreater(e['usdPerHour'], 2 * out[GEMMA]['usdPerHour'])
        r = self.pick(out)
        self.assertEqual(r['model'], INKLING)
        self.assertFalse(r['agrees'])
        # The Manager moves only once Recommended has named it for LEAD_SECONDS (the hold rules).
        s, moved = recommend.follow({}, r, GEMMA, {GEMMA, INKLING}, UNTIL)
        self.assertFalse(moved)
        s, moved = recommend.follow(s, r, GEMMA, {GEMMA, INKLING}, UNTIL + recommend.LEAD_SECONDS)
        self.assertTrue(moved)
        self.assertEqual(recommend.target_of(s), INKLING)
        # Paying less than the serving model, it is not chosen.
        low = dict(out, **{INKLING: dict(e, usdPerHour=out[GEMMA]['usdPerHour'] / 2)})
        self.assertEqual(self.pick(low)['model'], GEMMA)

    def test_an_empty_network_file_is_still_no_estimate(self):
        out = self.gather(sqlite3.connect(':memory:'), class_view(INKLING))
        self.assertIsNone(out[INKLING])


def stats(earnings):
    """Darkbloom's /v1/stats with both models in the catalog and 7-day earnings {model: micro USD}."""
    return {
        'models': [{'id': m, 'providers': 1} for m in (GEMMA, INKLING)],
        'model_earnings': {
            'window': '7d',
            'models': [{'id': m, 'earnings_micro_usd': str(v)} for m, v in earnings.items()],
        },
    }


class UnpaidTests(unittest.TestCase):
    NOW = 1795000000

    def test_positive_network_pay_is_never_unpaid(self):
        w = ub.UnpaidBuilds()
        body = stats({GEMMA: 1403960696, INKLING: 250905496})
        w.on_network('stats', body, self.NOW)
        w.on_network('stats', body, self.NOW + 2 * DAY)
        self.assertEqual(w.models(self.NOW + 2 * DAY), set())
        self.assertIn(INKLING, w.paid_models(self.NOW + 2 * DAY))

    def test_no_network_pay_is_unpaid_only_after_its_first_day(self):
        w = ub.UnpaidBuilds()
        body = stats({GEMMA: 1403960696, INKLING: 0})
        w.on_network('stats', body, self.NOW)
        self.assertEqual(w.models(self.NOW), set())  # new to this app
        w.on_network('stats', body, self.NOW + ub.NEW_SECONDS - 60)
        self.assertEqual(w.models(self.NOW + ub.NEW_SECONDS - 60), set())
        w.on_network('stats', body, self.NOW + ub.NEW_SECONDS)
        self.assertEqual(w.models(self.NOW + ub.NEW_SECONDS), {INKLING})
        # Absent from model_earnings counts as $0 too.
        later = stats({GEMMA: 1403960696})
        w.on_network('stats', later, self.NOW + 2 * DAY)
        self.assertEqual(w.models(self.NOW + 2 * DAY), {INKLING})


class LabelTests(unittest.TestCase):
    def test_the_catalog_name_else_one_made_from_the_id(self):
        catalog = spaced_catalog([CATALOG_ROW])
        self.assertEqual(serving_health.label(INKLING, catalog), NAME)
        self.assertEqual(serving_health.label(INKLING), 'Inkling 2 Mini')


if __name__ == '__main__':
    unittest.main()
