"""The Manager never keeps or chooses a home this Mac can never load (beta 53): model_fit's one rule
(Darkbloom v0.9.17's load rule) on every candidate it ranks, for home and for moves. Own proof
(resident now, served or earned here) beats the rule; unknown size or memory is never "never"; when
nothing that loads qualifies, the home is what it was before, said plainly. Replays on Darkbloom's
Oct 3 catalog: a 24 GB Mac with a 27B home, a 36 GB Mac with a 35B home, unknown weights."""

import copy
import unittest
from unittest.mock import Mock

import manager
import recommend
import model_fit as mf
import switch_rules as sr
import test_manager as tm
from demand_targets import GEMMA
from optimizer import Optimizer
from prewarm import WarmupError
from serving_health import label
from test_fixtures_demand import NOW, decision as base_view
from test_manager_network_home import est, net
from test_model_fit import ROW

GPT = 'gpt-oss-20b'
QWEN9 = 'Qwen3.5-9B'
BONSAI = 'ternary-bonsai-2-27b'  # 27B: need 16.1 GB on a 24 GB Mac whose ceiling is 16
QWEN35 = 'qwen3.5-35b-a3b'  # 35B: need 29.9 GB on a 36 GB Mac whose ceiling is 28


def big(model, memory):
    return mf.too_big_reason(model, mf.catalog_weights_gb(ROW[model]), memory)


def never(memory, *models):
    return {m: big(m, memory) for m in models}


GPT_24 = (
    'Too big for this Mac: loading it needs about 22 GB of free memory, and a 24 GB Mac never '
    'has that much free.'
)


class ChooseHomeTests(unittest.TestCase):
    """choose_home with ManagerControl.fit's `never` (pure). Since the home model went (1.66) it is
    your pick, else Recommended's target, else where a trip began, else the model serving, else the
    downloaded model that fits (LastResortTests); a saved home that isn't your pick is not kept."""

    def home(self, current, saved=None, allowed=(QWEN9, BONSAI, GPT), no=None, m=None, fitting=None):
        m = dict(m or {})
        if saved:
            m['home'] = saved
        return manager.choose_home(
            m, current, set(allowed), NOW,
            never=never(24, BONSAI, GPT) if no is None else no, fitting=fitting,
        )  # fmt: skip

    def test_the_reasons_are_model_fits_own(self):
        self.assertEqual(big(GPT, 24), GPT_24)
        self.assertIsNotNone(big(BONSAI, 24))
        self.assertIsNone(big(QWEN9, 24))
        self.assertIsNotNone(big(QWEN35, 36))
        self.assertIsNone(big(GEMMA, 36))

    def test_a_saved_27b_home_that_never_loads_is_not_kept(self):
        saved = {'model': BONSAI, 'source': 'current', 'at': NOW - 86400}
        home = self.home(QWEN9, saved)
        self.assertEqual((home['model'], home['source']), (QWEN9, 'current'))
        self.assertNotIn('neverLoads', home)

    def test_a_serving_model_that_never_loads_with_nothing_that_fits_downloaded_says_so(self):
        home = self.home(GPT)
        fit = home.pop('neverLoads')
        self.assertEqual(home, {'model': GPT, 'source': 'current', 'at': NOW})
        self.assertEqual(fit, {'model': GPT, 'reason': GPT_24, 'fits': 'download'})
        self.assertEqual(manager.never_home({**home, 'neverLoads': fit}), GPT_24)
        # Without the rule it is simply the model serving.
        self.assertEqual(self.home(GPT, no={}), {'model': GPT, 'source': 'current', 'at': NOW})
        # Nothing saved and nothing serving: no home.
        self.assertIsNone(self.home(None))

    def test_a_pin_is_yours_and_stays(self):
        for pick in (manager.pin(GPT, NOW), manager.chosen_home(GPT, NOW)):
            home = self.home(QWEN9, pick)
            self.assertEqual((home['model'], home['source']), (GPT, pick['source']))
            self.assertEqual(manager.never_home(home), GPT_24)

    def test_your_trial_never_goes_back_to_a_model_that_never_loads(self):
        trip = {'kind': manager.TRIAL_KIND, 'target': QWEN9, 'from': BONSAI}
        home = self.home(QWEN9, m={'excursion': trip}, allowed=(QWEN9, BONSAI), no=never(24, BONSAI))
        self.assertEqual((home['model'], home['source']), (QWEN9, 'current'))
        # A trip from a model that loads goes back to it.
        trip = {'kind': manager.TRIAL_KIND, 'target': BONSAI, 'from': QWEN9}
        home = self.home(BONSAI, m={'excursion': trip}, no={})
        self.assertEqual((home['model'], home['source']), (QWEN9, 'current'))

    def test_a_recommended_target_that_never_loads_gives_way_to_a_model_that_fits(self):
        """Recommended's target starts as what serves (recommend.follow); a cold gpt-oss-20b on a
        24 GB Mac never loads, so the downloaded Qwen 3.5 9B that fits is the model to run."""
        m = {'recommended': {'on': True, 'at': NOW, 'target': {'model': GPT, 'since': NOW}}}
        home = self.home(GPT, m=m, fitting={QWEN9: mf.catalog_weights_gb(ROW[QWEN9])})
        self.assertEqual((home['model'], home['source']), (QWEN9, 'fit'))


class LastResortTests(unittest.TestCase):
    """The last-resort model (BK Main, Oct 3): with what serves unable to load and no pick, the
    downloaded model that fits, moved to at once on the fast lane (its notice and Keep current went
    with the home model in 1.66)."""

    QWEN9_GB = mf.catalog_weights_gb(ROW[QWEN9])

    def home(self, current=GPT, saved=None, fitting=None, m=None, network=None, estimates=None):
        m = dict(m or {})
        if saved:
            m['home'] = saved
        return manager.choose_home(
            m, current, {QWEN9, BONSAI, GPT}, NOW, network=network,
            never=never(24, BONSAI, GPT),
            fitting={QWEN9: self.QWEN9_GB} if fitting is None else fitting,
            estimates=estimates,
        )  # fmt: skip

    def test_the_model_that_fits_is_chosen(self):
        saved = {'model': GPT, 'source': 'current', 'at': NOW - 86400}
        home = self.home(saved=saved)
        self.assertEqual(
            {k: home[k] for k in ('model', 'source', 'basis', 'at')},
            {'model': QWEN9, 'source': 'fit', 'basis': 'size', 'at': NOW},
        )
        self.assertNotIn('neverLoads', home)
        # The network table may be a function, read only when there is a pool to rank.
        table = Mock(return_value=net({QWEN9: est(0.02, 0.005)}))
        self.assertEqual(self.home(network=table)['basis'], 'network')
        table.assert_called_once()

    def test_ranked_by_macs_like_yours_then_starting_estimates_then_size(self):
        fitting = {QWEN9: 6.8, 'small': 3.0, 'mid': 5.0}
        pick = lambda network=None, estimates=None: manager.fitting_pick(fitting, network, estimates, NOW)
        self.assertEqual(pick(), (QWEN9, 'size'))
        self.assertEqual(pick(estimates=lambda: {'small': 0.05, 'mid': 0.02, GPT: 9}), ('small', 'estimate'))
        table = net({'mid': est(0.01, 0.002), GPT: est(0.5, 0.3)})
        self.assertEqual(pick(table, lambda: {'small': 0.05}), ('mid', 'network'))
        stale = net({'mid': est(0.01, 0.002)}, updated=NOW - 3601)
        self.assertEqual(pick(stale, lambda: {'small': 0.05}), ('small', 'estimate'))
        neighbours_only = net({}, neighbours={'mid': est(0.01, 0.002)})
        self.assertEqual(pick(neighbours_only), (QWEN9, 'size'))
        self.assertEqual(pick(estimates=Mock(side_effect=RuntimeError('no file'))), (QWEN9, 'size'))
        self.assertEqual(
            manager.fit_sentence('it', 'network'),
            'it fits this Mac and pays best of your downloaded models on Macs like yours.',
        )
        self.assertEqual(
            manager.fit_sentence('it', 'estimate'),
            'it fits this Mac and has the best starting estimate of your downloaded models.',
        )

    def test_never_during_a_pick_or_a_trial(self):
        self.assertEqual(self.home(saved=manager.pin(GPT, NOW))['source'], 'manual')
        trial = {'kind': manager.TRIAL_KIND, 'target': GPT, 'from': QWEN9}
        self.assertEqual(self.home(m={'excursion': trial})['source'], 'current')  # back to Qwen 9B
        self.assertEqual(self.home(m={'excursion': trial})['model'], QWEN9)
        # Nothing serving reported (stopped, drained): nothing to rescue, the fit pick runs.
        self.assertEqual(self.home(current=None)['source'], 'fit')
        # A serving model that loads is what runs; nothing to rescue.
        self.assertEqual(self.home(current=QWEN9)['model'], QWEN9)
        # A model that failed to load lately is not picked; it is downloaded, so no "isn't".
        blocked = self.home(m={'blocked': {QWEN9: NOW + 3600}})
        self.assertEqual(blocked['model'], GPT)
        self.assertNotIn('fits', blocked['neverLoads'])

    def test_nothing_that_fits_downloaded_is_said(self):
        home = self.home(fitting={})
        self.assertEqual(home['neverLoads'], {'model': GPT, 'reason': GPT_24, 'fits': 'download'})
        self.assertEqual(
            manager.never_line(home),
            ' No other model can run here yet, and GPT-OSS 20B is too big for this Mac: '
            'loading it needs about 22 GB of free memory, and a 24 GB Mac never has that much '
            'free. A smaller model that fits isn’t downloaded yet.',
        )
        # Nothing in Darkbloom's list fits: said so too.
        none = manager.choose_home(
            {}, GPT, {GPT}, NOW, never=never(24, GPT), fitting={}, obtainable=False,
        )  # fmt: skip
        self.assertEqual(none['neverLoads']['fits'], 'none')


class FitInputsTests(unittest.TestCase):
    """model_fit.fit_inputs / never_here: the one verdict, this Mac's own proof first."""

    def setUp(self):
        import threading

        self.o = Mock(spec=['lock', 'catalog', 'served_here'])
        self.o.lock = threading.RLock()
        self.o.catalog = [ROW[m] for m in (GPT, QWEN9, BONSAI, QWEN35)]
        self.o.served_here = Mock(return_value=False)
        self.live = {'account': 'acct', 'device': 'mac', 'hardware': {'memoryTotalGB': 24}}

    def verdict(self, models=(GPT, QWEN9, BONSAI), raw=None, live=None, rows=(), **kw):
        fit = mf.fit_inputs(self.o, live or self.live, raw or {}, list(rows), list(models), NOW, **kw)
        by_id = {r['id']: r for r in rows}
        return {m: mf.never_here(m, by_id.get(m), fit) for m in models}

    def test_24_gb_never_loads_gpt_oss_or_the_27b_but_loads_qwen_9b(self):
        v = self.verdict()
        self.assertEqual((v[GPT], v[QWEN9]), (GPT_24, None))
        self.assertIsNotNone(v[BONSAI])
        # Only a model the rule says never loads is asked about.
        self.assertEqual(sorted(c.args[1] for c in self.o.served_here.call_args_list), [GPT, BONSAI])

    def test_resident_earned_or_served_here_is_never_left_out(self):
        self.assertIsNone(self.verdict(raw={'warm_models': [GPT]})[GPT])
        self.assertIsNone(self.verdict(earned={GPT: {'minutes': []}})[GPT])
        pair = manager.selection_key([GPT, QWEN9])
        self.assertIsNone(self.verdict(earned={pair: {}})[GPT])  # served in a pair
        self.o.served_here.return_value = True
        self.assertIsNone(self.verdict()[GPT])
        # A check that fails counts as proof.
        self.o.served_here.side_effect = RuntimeError('history unavailable')
        self.assertIsNone(self.verdict()[GPT])

    def test_advertised_is_not_proof_for_the_manager(self):
        """24 GB Macs advertise gpt-oss-20b and never load it; only a caller's `serving` counts."""
        raw = {'advertised_models': [GPT], 'current_model': GPT}
        self.assertEqual(self.verdict(raw=raw)[GPT], GPT_24)
        self.assertIsNone(self.verdict(raw=raw, serving=[GPT])[GPT])

    def test_unknown_weights_or_memory_never_hide_a_model(self):
        self.o.catalog = [{'id': BONSAI}]  # no size in the catalog and none on the row
        self.assertIsNone(self.verdict(models=[BONSAI])[BONSAI])
        # The row's own estimate (the local list's) stands in for the catalog's.
        rows = [{'id': BONSAI, 'memoryGB': mf.catalog_weights_gb(ROW[BONSAI])}]
        self.assertEqual(self.verdict(models=[BONSAI], rows=rows)[BONSAI], big(BONSAI, 24))
        self.o.catalog = [ROW[GPT]]
        self.assertIsNone(self.verdict(models=[GPT], live={'hardware': {}})[GPT])
        # Darkbloom's own memory figure when the hardware reading is missing.
        raw = {'capacity': {'total_memory_gb': 24}}
        self.assertEqual(self.verdict(models=[GPT], live={'hardware': {}}, raw=raw)[GPT], GPT_24)

    def test_a_pair_never_loads_when_one_of_its_models_never_does(self):
        pair = manager.selection_key([GPT, QWEN9])
        fit = mf.fit_inputs(self.o, self.live, {}, [], [pair], NOW)
        self.assertEqual(mf.never_here(pair, None, fit), GPT_24)
        self.assertEqual(manager.never_reason(pair, {GPT: GPT_24}), GPT_24)
        self.assertIsNone(manager.never_reason(QWEN9, {GPT: GPT_24}))


class FitFlow(tm.Harness):
    """The live path: Optimizer.demand_decision -> ManagerControl.fit -> home -> decide -> remember,
    on Darkbloom's Oct 3 catalog."""

    def setUp(self):
        super().setUp()
        self.mac(24, (QWEN9, BONSAI, GPT))

    def mac(self, memory, models, local=None, chip=None):
        """A Mac of `memory` GB (and `chip`; the fixture's is an M5 Pro) with Darkbloom's catalog
        rows for `models`, of which `local` (default: all) are downloaded."""
        o = self.o
        o.live['hardware']['memoryTotalGB'] = memory
        if chip:
            o.live['hardware']['chip'] = chip
        o.catalog = [dict(ROW[m]) for m in models]
        models = models if local is None else local
        o.local = [
            {
                'id': m,
                'estimated_memory_gb': mf.catalog_weights_gb(ROW[m]),  # Darkbloom's scanner
                'size_bytes': ROW[m]['total_size_bytes'],
                'template_render_ok': True,
            }
            for m in models
        ]
        o.state['models'] = list(models)
        o.state['manager'] = {}
        self.earned = {}
        o.demand_auto.evidence = Mock(side_effect=lambda *a: (self.earned, {}))
        self.serve(models[0])

    def serve(self, model, warm=True):
        o = self.o
        o.raw.update(
            advertised_models=[model], current_model=model, warm_models=[model] if warm else []
        )
        o.live['provider']['model'] = model
        o.state['expectedModel'] = model
        o.read_options = Mock(return_value=(model, ['--local-endpoint', '--port', '8000'], {}))
        legacy = base_view()
        legacy['currentModel'] = model
        o.demand_auto.evaluate = Mock(return_value=legacy)

    def saved(self, model, source='current'):
        self.o.state['manager'] = {'home': {'model': model, 'source': source, 'at': self.now - 86400}}

    def decide(self, offset=0):
        now = self.now + offset
        d = Optimizer.demand_decision(self.o, now)
        self.o.last_demand_decision = copy.deepcopy(d)
        self.o.manager.remember(d, now)
        return d

    def test_24_gb_a_27b_home_that_never_loads_is_not_kept(self):
        self.saved(BONSAI)
        d = self.decide()
        self.assertEqual(d['manager']['home']['model'], QWEN9)
        self.assertEqual(d['reason'], 'Running the recommended model %s.' % label(QWEN9))
        self.assertIsNone(d['target'])  # never a move back to it
        self.assertEqual(self.o.state['manager']['home']['model'], QWEN9)
        # Every lane reads it as unavailable, in model_fit's words.
        rows = {r['id']: r for r in self.o.manager.fit(self.o.state, self.o.live, self.o.raw,
                                                        self.o.candidates({}, {}, self.o.live, self.o.state),
                                                        QWEN9, self.now)[0]}  # fmt: skip
        self.assertEqual((rows[BONSAI]['available'], rows[BONSAI]['reason']), (False, big(BONSAI, 24)))
        self.assertTrue(rows[BONSAI]['neverLoads'] and rows[GPT]['neverLoads'])
        self.assertTrue(rows[QWEN9]['available'])
        # The model list and manual controls are untouched: candidates() itself is as before.
        listed = {r['id']: r for r in self.o.candidates({}, {}, self.o.live, self.o.state)}
        self.assertTrue(listed[BONSAI]['available'])

    def test_24_gb_a_27b_resident_or_served_here_is_kept(self):
        self.serve(BONSAI)  # loaded now: it obviously loads (a lean Mac, 0.1 GB over the line)
        self.saved(BONSAI)
        d = self.decide()
        self.assertEqual(d['manager']['home']['model'], BONSAI)
        self.assertNotIn('neverLoads', d['manager']['home'])
        self.assertEqual(d['reason'], 'Running the recommended model %s.' % label(BONSAI))
        # Unloaded since, but it earned here: still kept.
        self.serve(BONSAI, warm=False)
        self.earned = {BONSAI: {'minutes': tm.minutes(0.01, 2, self.now)}}
        self.assertNotIn('neverLoads', self.decide(60)['manager']['home'])
        # Or served here (the runtime proof / the fit hold's records).
        self.earned = {}
        self.o.served_here = Mock(return_value=True)
        self.assertNotIn('neverLoads', self.decide(120)['manager']['home'])

    def test_24_gb_gpt_oss_moves_to_qwen_9b(self):
        """The last resort (BK Main, Oct 3: "24 GB -> 9B"): no evidence anywhere, gpt-oss-20b
        advertised and cold, Qwen3.5-9B downloaded: moved, through the usual return home."""
        self.serve(GPT, warm=False)
        self.saved(GPT)
        d = self.decide()
        self.assertEqual((d['target'], d['kind']), (QWEN9, 'home'))
        self.assertEqual(
            d['reason'],
            'Moving to %s: it is the largest of your downloaded models that fits this Mac.'
            % label(QWEN9),
        )
        saved = self.o.state['manager']['home']
        self.assertEqual((saved['model'], saved['source'], saved['basis']), (QWEN9, 'fit', 'size'))
        # Once it serves: Recommended's target.
        self.serve(QWEN9)
        d = self.decide(60)
        self.assertEqual((d['target'], d['reason']), (None, 'Running the recommended model %s.' % label(QWEN9)))

    def test_a_dark_24_gb_mac_gets_the_move_from_the_watchdog(self):
        """The real tick: gpt-oss-20b advertised and never loaded is dark, so only the watchdog
        runs (remember() needs a ready model). It restores the model that fits, never gpt-oss."""
        self.serve(GPT, warm=False)
        self.saved(GPT)
        self.dark()
        for offset in range(0, 1200, 60):
            self.at(offset)
            if self.restores():
                break
        self.assertEqual((self.restores(), self.loads()), ([QWEN9], []))
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN9, 'fit'))
        # Darkbloom restarted on it (the fake command doesn't) and it loaded: still the home.
        self.serve(QWEN9)
        self.ticks(offset + 60, offset + 300)
        home = self.o.state['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN9, 'fit'))
        self.assertEqual(self.restores(), [QWEN9])

    def on_into_a_dark_spell(self, local):
        """A 24 GB Mac dark on gpt-oss-20b for 4 minutes when you turn the Manager On (G2's
        case), `local` downloaded; the ticks that follow, each with the status line it left."""
        self.mac(24, (GPT, BONSAI, QWEN9), local=local)
        self.serve(GPT, warm=False)
        self.saved(GPT)
        self.o.manager.observed_since = self.now - 3600
        self.dark()
        self.ticks(0, 240)
        with self.o.lock:
            self.o.manager.user_started(self.now + 240)
        lines = []
        for offset in range(300, 541, 60):
            self.at(offset)
            lines.append(self.o.detail)
        return lines

    def test_on_into_a_dark_spell_keeps_the_fit_story_for_a_home_that_never_loads(self):
        """G2 hurries a restore that can go. A home this Mac can never load has none: the
        watchdog's status line keeps saying why (nothing that fits downloaded) through the whole
        wait, as it did before On, and nothing is restored."""
        lines = self.on_into_a_dark_spell((GPT, BONSAI))
        self.assertEqual(self.restores() + self.loads(), [])
        for line in lines:
            self.assertIn('If it is still not ready at', line)
            self.assertTrue(line.endswith('A smaller model that fits isn’t downloaded yet.'), line)

    def test_24_gb_nothing_that_fits_downloaded_keeps_gpt_oss_and_says_so(self):
        self.mac(24, (GPT, BONSAI, QWEN9), local=(GPT, BONSAI))
        self.serve(GPT, warm=False)
        self.saved(GPT)
        d = self.decide()
        self.assertEqual(d['manager']['home']['model'], GPT)  # as before this rule
        self.assertEqual(
            d['reason'],
            'Running GPT-OSS 20B until a model is recommended. No other model can run here yet, '
            'and GPT-OSS 20B is too big for this Mac: loading it needs about 22 GB of free memory, '
            'and a 24 GB Mac never has that much free. A smaller model that fits isn’t '
            'downloaded yet.',
        )
        self.assertIsNone(d['target'])
        self.assertIsNone(self.decide(3600)['target'])

    # --- not only M5 Macs (Andrew, Oct 3): memory and this Mac's own cell, never the chip name ---

    def test_m2_24_gb_gpt_oss_home_moves_to_qwen_9b(self):
        self.mac(24, (QWEN9, BONSAI, GPT), chip='Apple M2')
        self.serve(GPT, warm=False)
        self.saved(GPT)
        # Macs like yours (an M2 24 GB cell) rank it.
        table = net({QWEN9: est(0.01, 0.002, providers=2)}, updated=self.now - 120, cell='M2|24')
        self.o.manager.network_evidence = Mock(return_value=table)
        d = self.decide()
        self.assertEqual((d['target'], d['kind'], d['manager']['home']['basis']), (QWEN9, 'home', 'network'))
        self.assertEqual(
            d['reason'],
            'Moving to %s: it fits this Mac and pays best of your downloaded models on Macs like '
            'yours.' % label(QWEN9),
        )

    def test_m1_pro_16_gb_nothing_offered_fits_and_says_so(self):
        """16 GB: even Qwen3.5-9B needs about 17 GB free (and Darkbloom asks 24 GB for it)."""
        self.mac(16, (GPT, QWEN9), chip='Apple M1 Pro')
        self.serve(GPT, warm=False)
        self.saved(GPT)
        d = self.decide()
        self.assertEqual((d['manager']['home']['model'], d['target']), (GPT, None))
        self.assertTrue(d['reason'].endswith(
            'GPT-OSS 20B is too big for this Mac: loading it needs about 22 GB of free memory, and '
            'a 16 GB Mac never has that much free. No model Darkbloom offers fits this Mac.'
        ), d['reason'])  # fmt: skip
        self.assertIsNone(self.decide(3600)['target'])

    def test_m2_max_32_gb_a_35b_home_moves_to_a_27b_and_a_27b_home_stays(self):
        QWEN36 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8'  # needs 30.3 GB; a 32 GB Mac's ceiling is 24
        self.mac(32, (QWEN36, BONSAI), chip='Apple M2 Max')
        self.serve(QWEN36, warm=False)
        self.saved(QWEN36)
        d = self.decide()
        self.assertEqual((d['target'], d['kind'], d['manager']['home']['basis']), (BONSAI, 'home', 'size'))
        # The 27B itself fits 32 GB (16.1 of 24): a 27B home there is kept, cold or not.
        self.mac(32, (QWEN36, BONSAI), chip='Apple M2 Max')
        self.serve(BONSAI, warm=False)
        self.saved(BONSAI)
        d = self.decide(3600)
        self.assertEqual((d['manager']['home']['model'], d['target']), (BONSAI, None))
        self.assertNotIn('neverLoads', d['manager']['home'])

    def test_the_same_mac_on_any_chip_gets_the_same_choice(self):
        homes = set()
        for chip in ('Apple M1', 'Apple M2 Pro', 'Apple M3 Max', 'Apple M4', 'Apple M5 Pro'):
            self.mac(24, (QWEN9, BONSAI, GPT), chip=chip)
            self.serve(GPT, warm=False)
            self.saved(GPT)
            home = self.decide()['manager']['home']
            homes.add((home['model'], home.get('basis')))
        self.assertEqual(homes, {(QWEN9, 'size')})

    def test_36_gb_a_35b_home_moves_to_a_downloaded_27b_that_fits(self):
        self.mac(36, (QWEN35, BONSAI))
        self.serve(QWEN35, warm=False)
        self.saved(QWEN35)
        d = self.decide()
        self.assertEqual((d['target'], d['kind'], d['manager']['home']['basis']), (BONSAI, 'home', 'size'))

    def test_36_gb_a_35b_home_that_never_loads_is_not_kept_and_resident_it_is(self):
        self.mac(36, (GEMMA, QWEN35, QWEN9))
        self.saved(QWEN35, 'network')
        d = self.decide()
        self.assertEqual(d['manager']['home']['model'], GEMMA)
        self.serve(QWEN35)
        self.saved(QWEN35)
        d = self.decide(60)
        self.assertEqual(d['manager']['home']['model'], QWEN35)
        self.assertNotIn('neverLoads', d['manager']['home'])

    def test_36_gb_ranks_by_size_then_this_classs_starting_estimates(self):
        self.mac(36, (QWEN35, BONSAI, GEMMA, QWEN9))
        self.serve(QWEN35, warm=False)
        self.saved(QWEN35)
        home = self.decide()['manager']['home']
        self.assertEqual((home['model'], home['basis']), (GEMMA, 'size'))  # 17.5 GB of weights
        # This Mac's class's starting estimates (setup's default-pick ranking) come before size.
        import darkbloom_setup

        self.mac(36, (QWEN35, BONSAI, GEMMA, QWEN9))
        self.serve(QWEN35, warm=False)
        self.saved(QWEN35)
        self.o.hardware_class = lambda: 'M4 Pro|33-64'
        figures = {QWEN9: {'usdPerHour': 0.05, 'days': 5}, BONSAI: {'usdPerHour': 0.01, 'days': 5}}
        with unittest.mock.patch.object(darkbloom_setup, 'typical_figures', return_value=figures) as typical:
            d = self.decide(60)
            self.decide(120)
        home = d['manager']['home']
        self.assertEqual((home['model'], home['basis']), (QWEN9, 'estimate'))
        self.assertEqual(typical.call_args.args[1:], ('M4 Pro|33-64', self.now + 60))
        self.assertEqual(typical.call_count, 1)  # cached for ten minutes
        self.assertEqual(
            d['reason'],
            'Moving to %s: it fits this Mac and has the best starting estimate of your downloaded '
            'models.' % label(QWEN9),
        )

    def test_unknown_weights_or_memory_leave_everything_as_before(self):
        self.saved(BONSAI, 'chosen')  # your pick: kept either way, flagged only when it never loads
        for row in self.o.catalog:
            row.pop('total_size_bytes')
            row.pop('size_gb')
        for row in self.o.local:
            row.pop('estimated_memory_gb')
        self.o.local = [{**r, 'estimated_memory_gb': 0.0} for r in self.o.local]  # candidates' check
        home = self.decide()['manager']['home']
        self.assertEqual(home['model'], BONSAI)
        self.assertNotIn('neverLoads', home)
        self.mac(24, (QWEN9, BONSAI, GPT))
        self.saved(BONSAI)
        self.o.live['hardware'].pop('memoryTotalGB')
        self.o.raw.pop('capacity', None)
        self.assertEqual(self.o.manager.fit(self.o.state, self.o.live, self.o.raw, [], QWEN9, self.now)[1], {})

    def test_a_failed_check_leaves_nothing_out(self):
        self.saved(BONSAI)
        self.o.catalog = None  # unreadable
        with unittest.mock.patch.object(mf, 'fit_inputs', side_effect=RuntimeError('boom')):
            rows, out = self.o.manager.fit(self.o.state, self.o.live, self.o.raw, [{'id': BONSAI, 'available': True}], QWEN9, self.now)
        self.assertEqual((rows, out), ([{'id': BONSAI, 'available': True}], {}))


class MoveTests(unittest.TestCase):
    """Moves: every lane's target goes through the same rows (proposal_error -> admission)."""

    def test_an_excursion_to_a_model_that_never_loads_is_refused_in_model_fits_words(self):
        rows = manager.fit_rows([tm.row('a'), tm.row(GPT)], {GPT: GPT_24})
        ctx = tm.context('a', rows=rows)
        proposal = {'target': GPT, 'reason': 'evidence', 'predictedUsdPerHour': 1.0}
        self.assertEqual(manager.proposal_error(proposal, ctx, NOW), GPT_24)
        self.assertIsNone(manager.proposal_error({**proposal, 'target': 'a'}, {**ctx, 'home': {'model': 'b'}}, NOW))
        # Rows unavailable for another reason keep it; the rest are untouched copies.
        other = {**tm.row('b', available=False)}
        self.assertEqual(manager.fit_rows([other], {'b': GPT_24}), [other])

    def test_a_switch_rule_to_it_says_too_big_not_unavailable(self):
        import test_switch_rules as tsr

        s = tsr.state({GPT: tsr.rule()})
        ctx = tsr.gpt_context(NOW, memory=32)  # its own check passes: only the Manager's says no
        ctx['rows'] = {k: (manager.fit_rows([r], {GPT: GPT_24})[0]) for k, r in ctx['rows'].items()}
        r = tsr.row_of(tsr.decide(s, ctx), GPT)
        self.assertEqual((r['why'], r['whyText'], r['eligible']), ('too big', GPT_24, False))
        self.assertEqual(sr.too_big(GPT, {}, {'memoryGB': 24, 'weights': {GPT: 13.5}}, 'x'), GPT_24)


class EventNameTests(unittest.TestCase):
    """Beta 57 (BK Main): Manager events and status lines name models by display name; a leading
    "Loading <id>" stays raw (day_detail and guardian_report match on it)."""

    def test_events_use_display_names_but_keep_the_loading_prefix(self):
        o = Mock()
        o.catalog = [{'id': QWEN9, 'display_name': 'Qwen3.5 9B'}]
        o.state = {'manager': {'home': {'model': GPT}}}
        self.assertEqual(
            manager.event_text(o, 'Restoring %s after %s failed.' % (GPT, QWEN9)),
            'Restoring GPT-OSS 20B after Qwen 3.5 9B failed.',
        )
        self.assertEqual(
            manager.event_text(o, 'Loading %s again is waiting: %s is busy.' % (GPT, GPT)),
            'Loading %s again is waiting: GPT-OSS 20B is busy.' % GPT,
        )
        manager.log_event(o, 'a', 'd', NOW, 'manager', BONSAI, 'Holding %s.' % BONSAI)
        o.store.event.assert_called_once_with(
            'a', 'd', NOW, 'manager', BONSAI, 'Holding %s.' % label(BONSAI)
        )

    def test_the_too_big_line_names_the_model(self):
        self.assertTrue(manager.too_big_text(GPT, GPT_24).startswith('GPT-OSS 20B is too big'))


if __name__ == '__main__':
    unittest.main()


class FailedLoadHomeTests(tm.Harness):
    """A tester's M4 Max Studio, 64 GB (Slack, Nov 11; Nov 12 18:23-19:33Z): the
    Manager on, Recommended's target what Darkbloom advertised, gemma-4-26b, which Darkbloom could
    not cold-load ("No selected model fits live memory": 37.7 GB needed, 36.6 usable). Each
    restore failed and held it back, yet the watchdog started gemma-4-26b again 3-5 minutes later,
    four times; and while Darkbloom itself waits for memory to load it (0.10.12's
    selected_model_recovery), the restore waited without end ("Not enough free memory to restore
    it yet"). Qwen 3.5 35B A3B, downloaded and fitting, never got a try. A model that can't load
    now gives way to one that fits, as one that never loads here does; your pick stays yours."""

    GEMMA26 = 'gemma-4-26b'
    mac, serve, saved, decide = FitFlow.mac, FitFlow.serve, FitFlow.saved, FitFlow.decide

    def setUp(self):
        super().setUp()
        self.mac(64, (self.GEMMA26, QWEN35), chip='Apple M4 Max')
        # About 40 GB free once nothing is loaded: Qwen 3.5 35B A3B fits (36.3 by BloomGauge's
        # check), gemma-4-26b doesn't (44.2), as on that Mac by Darkbloom's own figures.
        self.o.live['hardware'].update(memoryAvailableGB=30)
        self.serve(self.GEMMA26, warm=False)
        self.saved(self.GEMMA26, recommend.SOURCE)  # it ran before (remember saved it)
        self.target(self.GEMMA26)
        self.dark()
        # A restart: Darkbloom serves the model that fits, never gemma-4-26b (it doesn't).
        self.o.command.side_effect = lambda target, *a, **k: self.serve(
            target, warm=target != self.GEMMA26
        )

    def tried(self):
        """Every model a restore went to: a restart on it, or a load of the cold one in place."""
        return self.loads() + self.restores()

    def waiting(self, model=None, loading=False):
        """Darkbloom 0.10.12+ waits for memory to load `model` (daemon-state)."""
        self.o.raw['selected_model_recovery'] = [
            {
                'model': model or self.GEMMA26,
                'waiting_since': self.now - 600,
                'next_check_at': self.now + 60,
                'checks': 3,
                'blocker': 'needs 37.7 GB; 36.6 GB usable',
                'loading': loading,
            }
        ]

    def test_darkbloom_waiting_for_memory_runs_a_model_that_fits_instead(self):
        self.waiting()
        self.ticks(0, 1800)
        self.assertEqual(self.tried(), [QWEN35])
        m = self.o.state['manager']
        self.assertEqual((m['home']['model'], m['home']['source']), (QWEN35, 'fit'))
        # Recommended lets go of it: following starts again from what serves (no move back).
        self.assertNotIn('target', m['recommended'])
        self.assertFalse(manager.blocked(m, self.GEMMA26, self.now + 1800))  # nothing failed
        self.assertIn(
            'Running Qwen 3.5 35B A3B: Gemma 4 26B needs more free memory than this Mac has now. '
            'It is the largest of your downloaded models that fits this Mac.',
            self.events('manager'),
        )

    def test_darkbloom_counting_less_free_memory_keeps_waiting(self):
        """Darkbloom's own refusal says 15.5 GB free (memory it doesn't count, as in the purge
        replay): Qwen 3.5 35B A3B, which BloomGauge's check says fits, would be refused too, so
        nothing else is started and the restore waits as before."""
        self.waiting()
        self.o.raw['last_model_load_error'] = {
            'model': self.GEMMA26,
            'message': 'Insufficient memory (15.5 GB free, need 37.7 GB)',
        }
        self.ticks(0, 1800)
        self.assertNotIn(QWEN35, self.tried())
        self.assertNotEqual(self.o.state['manager'].get('home', {}).get('model'), QWEN35)

    def test_failed_loads_are_retried_then_a_model_that_fits_runs(self):
        """BloomGauge's check passes but Darkbloom refuses the load (that Mac, Nov 12: four starts
        of gemma-4-26b in 40 minutes, then hours more). Without Darkbloom's own memory word
        (older providers): the watchdog's usual steps on it (a load in place, a restart, one more
        load), then the model that fits, 26 minutes in; gemma-4-26b is not tried again."""
        self.o.live['hardware'].update(memoryAvailableGB=40)
        self.o.perform_prewarm.side_effect = WarmupError(
            'Insufficient memory (36.6 GB free, need 37.7 GB)'
        )
        self.ticks(0, 1500)
        self.assertEqual(self.restores(), [self.GEMMA26])
        self.ticks(1560, 3600)
        self.assertEqual(
            (self.loads(), self.restores()),
            ([self.GEMMA26, self.GEMMA26], [self.GEMMA26, QWEN35]),
        )
        m = self.o.state['manager']
        self.assertTrue(manager.blocked(m, self.GEMMA26, self.now + 3600))
        self.assertEqual((m['home']['model'], m['home']['source']), (QWEN35, 'fit'))
        self.assertIn(
            'Running Qwen 3.5 35B A3B: Gemma 4 26B didn’t load here (its last load failed), so '
            'BloomGauge holds it back for now. It is the largest of your downloaded models that '
            'fits this Mac.',
            self.events('manager'),
        )

    def test_once_it_serves_the_model_that_fits_stays_and_is_followed(self):
        self.waiting()
        self.ticks(0, 1800)
        self.ticks(1860, 2400)  # it loaded: the watchdog has nothing more to do
        self.assertEqual(self.tried(), [QWEN35])
        # The Manager's decision (a ready Mac): it runs what serves, no move back to gemma-4-26b,
        # and Recommended follows from it.
        d = self.decide(2460)
        self.assertEqual((d['manager']['home']['model'], d['target']), (QWEN35, None))
        self.assertEqual(recommend.target_of(self.o.state['manager']['recommended']), QWEN35)

    def test_bloomgauges_own_estimate_alone_waits_as_before(self):
        """Without Darkbloom's word (older providers) or a failed load, nothing changes: the
        restore's file-cache cleanup and wait handle a short estimate, as on main."""
        self.ticks(0, 1800)
        self.assertEqual(self.tried(), [])
        self.assertIn('Not enough free memory to restore Gemma 4 26B yet', self.o.detail)

    def test_darkbloom_loading_it_now_is_left_alone(self):
        self.waiting(loading=True)
        self.assertIsNone(
            self.o.manager.cant_load_now(
                self.o.state, self.o.live, self.o.raw, self.GEMMA26, self.now
            )
        )
        self.waiting(model=QWEN35)  # another model's wait says nothing about this one
        self.assertIsNone(
            self.o.manager.cant_load_now(
                self.o.state, self.o.live, self.o.raw, self.GEMMA26, self.now
            )
        )

    def test_nothing_else_fits_keeps_waiting_as_before(self):
        self.waiting()
        self.o.live['hardware'].update(memoryAvailableGB=10)
        self.ticks(0, 1800)
        self.assertEqual(self.tried(), [])
        self.assertIn('Not enough free memory to restore Gemma 4 26B yet', self.o.detail)

    def test_your_pick_stays_yours(self):
        self.waiting()
        self.o.state['manager']['home'] = manager.pin(self.GEMMA26, self.now - 3600)
        self.ticks(0, 1800)
        self.assertNotIn(QWEN35, self.tried())

    def test_a_loaded_model_is_never_replaced(self):
        self.waiting()
        self.serve(self.GEMMA26)  # warm: it loaded, whatever the memory check says now
        self.assertIsNone(
            self.o.manager.cant_load_now(
                self.o.state, self.o.live, self.o.raw, self.GEMMA26, self.now
            )
        )
