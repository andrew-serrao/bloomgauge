"""Unpaid builds (unpaid_builds.py): a model Darkbloom paid nothing for across its whole network in
7 days is never run, recommended or tried by the Manager in Recommended mode; your pick stays
yours. Replays the tester's M4 Max 64 GB of Nov 8-9: the Manager held gemma-4-26b (loaded, no
requests) for 25 hours while Qwen 3.5 35B A3B sat downloaded, and came back to it after a trial."""

import unittest
from unittest.mock import Mock

import manager
import recommend
import test_manager as tm
import unpaid_builds as ub
from test_manager_fit_home import QWEN35, QWEN9, FitFlow
from test_fixtures_demand import NOW

GEMMA26 = 'gemma-4-26b'
QAT = 'gemma-4-26b-qat-4bit'
DAY = 86400


def stats(models, earnings, window='7d'):
    """A /v1/stats body: catalog `models` and 7-day earnings {model: micro USD}."""
    return {
        'models': [{'id': m, 'providers': 1} for m in models],
        'model_earnings': {
            'window': window,
            'models': [{'id': m, 'earnings_micro_usd': str(v)} for m, v in earnings.items()],
        },
    }


# Darkbloom's /v1/stats on Nov 17 04:02Z, trimmed: both full-size Gemma builds are in the catalog
# and absent from the 7-day earnings; the QAT build earned $1,404.
NOV17 = stats(
    [QWEN35, QAT, GEMMA26, 'gemma-4-26b-8bit', QWEN9],
    {QAT: 1403960696, QWEN9: 874115573, QWEN35: 250905496},
)


class History:
    def __init__(self):
        self.saved = {}

    def cache(self, key, value=None):
        if value is None:
            return self.saved.get(key)
        self.saved[key] = value


class UnpaidNowTests(unittest.TestCase):
    old = {m: NOW - 30 * DAY for m in (QWEN35, QAT, GEMMA26, 'gemma-4-26b-8bit', QWEN9)}

    def test_catalog_models_with_no_seven_day_earnings(self):
        self.assertEqual(ub.unpaid_now(NOV17, self.old, NOW), {GEMMA26, 'gemma-4-26b-8bit'})

    def test_a_model_new_to_this_app_is_never_unpaid_in_its_first_day(self):
        seen = dict(self.old, **{GEMMA26: NOW - DAY + 60})
        self.assertEqual(ub.unpaid_now(NOV17, seen, NOW), {'gemma-4-26b-8bit'})
        self.assertEqual(ub.unpaid_now(NOV17, {}, NOW), set())

    def test_any_doubt_flags_nothing(self):
        for body in (
            {'models': NOV17['models']},  # no earnings block
            stats([GEMMA26, QAT], {QAT: 5}, window='24h'),  # another window
            stats([GEMMA26, QAT], {}),  # an empty earnings list
            {'model_earnings': NOV17['model_earnings']},  # no catalog
            None,
        ):
            self.assertEqual(ub.unpaid_now(body, self.old, NOW), set(), body)

    def test_positive_or_unreadable_figures_count_as_paid(self):
        body = stats([GEMMA26, QAT, QWEN9], {QAT: 1})
        body['model_earnings']['models'].append({'id': GEMMA26, 'earnings_micro_usd': 'n/a'})
        body['model_earnings']['models'].append({'id': QWEN9, 'earnings_micro_usd': '0'})
        self.assertEqual(ub.unpaid_now(body, self.old, NOW), {QWEN9})


class TrackerTests(unittest.TestCase):
    def test_flags_from_a_day_after_first_seen_and_remembers_across_restarts(self):
        h = History()
        w = ub.UnpaidBuilds(h, clock=lambda: NOW)
        w.on_network('stats', NOV17, NOW)
        self.assertEqual(w.models(NOW), set())  # first seen now: new to this app
        w.on_network('capacity', {'models': []}, NOW + DAY)  # other fetches are not read
        w.on_network('stats', NOV17, NOW + DAY)
        self.assertEqual(w.models(NOW + DAY), {GEMMA26, 'gemma-4-26b-8bit'})
        again = ub.UnpaidBuilds(h)  # an app restart keeps when each model was first seen
        again.on_network('stats', NOV17, NOW + DAY + 60)
        self.assertEqual(again.models(NOW + DAY + 60), {GEMMA26, 'gemma-4-26b-8bit'})

    def test_paid_again_clears_it_at_once_and_a_stale_reading_flags_nothing(self):
        w = ub.UnpaidBuilds()
        w.on_network('stats', NOV17, NOW - 2 * DAY)
        w.on_network('stats', NOV17, NOW)
        self.assertIn(GEMMA26, w.models(NOW))
        self.assertEqual(w.models(NOW + ub.STALE_SECONDS + 60), set())
        paid = stats([GEMMA26, QAT], {QAT: 5, GEMMA26: 1})
        w.on_network('stats', paid, NOW + 60)
        self.assertEqual(w.models(NOW + 60), set())

    def test_of_never_raises(self):
        self.assertEqual(ub.of(object(), NOW), set())
        broken = Mock()
        broken.unpaid_builds.models.side_effect = RuntimeError
        self.assertEqual(ub.of(broken, NOW), set())


class ChooseHomeTests(unittest.TestCase):
    fitting = {QWEN35: 19.0, QWEN9: 6.0}

    def home(self, current, m=None, unpaid=frozenset({GEMMA26}), network=None):
        return manager.choose_home(
            dict(m or {}), current, {GEMMA26, QWEN35, QWEN9}, NOW,
            network=network, fitting=dict(self.fitting), unpaid=unpaid,
        )  # fmt: skip

    def test_a_serving_unpaid_build_gives_way_to_the_model_that_fits(self):
        home = self.home(GEMMA26)
        self.assertEqual(
            (home['model'], home['source'], home['instead'], home['insteadWhy']),
            (QWEN35, 'fit', GEMMA26, 'unpaid'),
        )
        self.assertEqual(self.home(GEMMA26, unpaid=frozenset())['model'], GEMMA26)  # as before

    def test_never_recommendeds_target_or_a_trips_way_back(self):
        # Both give way to what serves (it pays), never a move back to the unpaid build.
        rec = {'recommended': {'target': {'model': GEMMA26, 'since': NOW - DAY}}}
        self.assertEqual(self.home(QWEN9, rec)['model'], QWEN9)
        self.assertEqual(self.home(QWEN9, rec, unpaid=frozenset())['model'], GEMMA26)  # as before
        trip = {'excursion': {'from': GEMMA26, 'target': QWEN9, 'startedAt': NOW - 600}}
        self.assertEqual(self.home(QWEN9, trip)['model'], QWEN9)
        self.assertEqual(self.home(QWEN9, trip, unpaid=frozenset())['model'], GEMMA26)

    def test_your_pick_stays_yours(self):
        pick = {'home': manager.pin(GEMMA26, NOW - 3600)}
        self.assertEqual(self.home(GEMMA26, pick)['model'], GEMMA26)

    def test_nothing_else_fits_keeps_it(self):
        self.fitting = {}
        self.assertEqual(self.home(GEMMA26)['model'], GEMMA26)

    def test_the_switch_for_real_pay_only(self):
        """UNPAID_MOVE_ON_ROUGH False: it stays unless a model that fits has Macs like yours'
        real pay (fitting_pick's 'network' basis)."""
        old = manager.UNPAID_MOVE_ON_ROUGH
        manager.UNPAID_MOVE_ON_ROUGH = False
        try:
            self.assertEqual(self.home(GEMMA26)['model'], GEMMA26)
            table = {
                'updatedAt': NOW,
                'models': {QWEN9: {'source': 'cell', 'usd_per_h': 0.004, 'low': 0.002}},
            }
            self.assertEqual(self.home(GEMMA26, network=table)['model'], QWEN9)
        finally:
            manager.UNPAID_MOVE_ON_ROUGH = old


class RecommenderTests(unittest.TestCase):
    def test_never_named_or_tried(self):
        rows = [
            {'id': m, 'available': True, 'downloaded': True} for m in (GEMMA26, QWEN35, QWEN9)
        ]
        e = lambda usd, tier='own': {'usdPerHour': usd, 'tier': tier, 'switchable': True}
        figures = {GEMMA26: e(0.05), QWEN35: e(0.02), QWEN9: e(0.003, 'network')}
        old = recommend.gather
        recommend.gather = lambda *a: dict(figures)
        try:
            r = recommend.Recommender()
            r.advise = Mock()
            r.sense = Mock()
            o = Mock(state={})
            found = r.look(o, 'a', 'd', rows, QWEN9, None, (), None, NOW, unpaid={GEMMA26})
            self.assertEqual(found['model'], QWEN35)
            self.assertNotIn(GEMMA26, [x['model'] for x in found['ranked']])
            self.assertNotIn(GEMMA26, [x.get('model', x) for x in found.get('unproven') or ()])
            r = recommend.Recommender()
            r.advise, r.sense = Mock(), Mock()
            self.assertIsNone(
                r.look(o, 'a', 'd', rows, GEMMA26, None, (), None, NOW, unpaid={GEMMA26})
            )
        finally:
            recommend.gather = old


class UnpaidFlowTests(tm.Harness):
    """The live path on the tester's Mac: M4 Max 64 GB serving gemma-4-26b, loaded and idle."""

    mac, serve, saved, decide = FitFlow.mac, FitFlow.serve, FitFlow.saved, FitFlow.decide

    def setUp(self):
        super().setUp()
        self.mac(64, (GEMMA26, QWEN35), chip='Apple M4 Max')
        self.serve(GEMMA26)
        self.saved(GEMMA26)
        # Room for Qwen 3.5 35B A3B once gemma-4-26b unloads (BloomGauge's own check).
        self.o.live['hardware'].update(memoryAvailableGB=40)
        self.o.unpaid_builds = Mock()
        self.o.unpaid_builds.models.return_value = frozenset({GEMMA26})

    def test_today_it_stays_on_the_unpaid_build(self):
        self.o.unpaid_builds.models.return_value = frozenset()
        d = self.decide()
        self.assertEqual((d['manager']['home']['model'], d['target']), (GEMMA26, None))

    def test_it_moves_to_the_model_that_fits_with_every_check(self):
        d = self.decide()
        self.assertEqual((d['target'], d['kind']), (QWEN35, recommend.KIND))
        self.assertIn(
            'Moving to Qwen 3.5 35B A3B: Gemma 4 26B earned nothing anywhere on the Darkbloom '
            'network in the last 7 days.',
            d['reason'],
        )

    def test_waits_like_any_move_when_it_doesnt_fit_yet(self):
        self.o.live['hardware'].update(memoryAvailableGB=20)
        d = self.decide()
        self.assertIsNone(d['target'])
        self.assertIn('Waiting to move to the model that fits Qwen 3.5 35B A3B', d['reason'])

    def test_your_pick_stays_yours(self):
        self.o.state['manager']['home'] = manager.pin(GEMMA26, self.now - 3600)
        d = self.decide()
        self.assertEqual((d['manager']['home']['model'], d['target']), (GEMMA26, None))


if __name__ == '__main__':
    unittest.main()
