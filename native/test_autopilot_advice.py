"""Which downloaded models pay on this Mac under Darkbloom Autopilot (autopilot_advice, facts
only): the zones port, BK Strategy Lab's order on Andrew's Mac and their classes, the view and
the read-only endpoint."""

import json
import math
import pathlib
import re
import unittest
from unittest.mock import patch

import autopilot_advice as aa

NATIVE = pathlib.Path(__file__).resolve().parent
FIXTURE = json.loads((NATIVE / 'autopilot_advice_fixture.json').read_text())
# The Oct 1-Oct 20 table the scenario tests below were written against, pinned so the rules
# (stand-ins, guards, wording) are tested on fixed rows and not on whichever table ships.
OCT20_TABLE = json.loads((NATIVE / 'autopilot_advice_table_fixture.json').read_text())
GB = 1e9

CATALOG = [
    {'id': 'gpt-oss-20b', 'size_gb': 12.1, 'min_ram_gb': 24, 'active': True, 'status': 'active'},
    {'id': 'Qwen3.5-9B', 'size_gb': 6.1, 'min_ram_gb': 24, 'active': True, 'status': 'active'},
    {'id': 'ternary-bonsai-2-27b', 'size_gb': 8.6, 'min_ram_gb': 24, 'active': True, 'status': 'active'},
    {'id': 'qwen3.6-35b-a3b-vl-mtp-mxfp8', 'size_gb': 21.3, 'min_ram_gb': 32, 'active': True,
     'status': 'active'},
    {'id': 'EigenLabs/Qwen3.8-27B-4bit-mtp', 'size_gb': 16.3, 'min_ram_gb': 36, 'active': True,
     'status': 'active', 'required_provider_capabilities': ['apple_m5', 'mlx_nax']},
    {'id': 'gemma-4-26b', 'size_gb': 28.0, 'min_ram_gb': 36, 'active': True, 'status': 'active'},
    {'id': 'gemma-4-26b-qat-4bit', 'size_gb': 15.6, 'min_ram_gb': 36, 'active': True, 'status': 'beta',
     'display_name': 'Gemma 4 26B'},
    {'id': 'qwen3.5-35b-a3b', 'size_gb': 20.9, 'min_ram_gb': 36, 'active': True, 'status': 'beta'},
    {'id': 'nvidia-nemotron-3.5-lightning', 'size_gb': 18.5, 'min_ram_gb': 48, 'active': True,
     'status': 'beta'},
    {'id': 'gemma-4-26b-8bit', 'size_gb': 28.0, 'min_ram_gb': 64, 'active': True, 'status': 'beta'},
    {'id': 'mimo-v2.6-flash-mopd', 'size_gb': 172.9, 'min_ram_gb': 256, 'active': True,
     'status': 'active'},
]  # fmt: skip
# Andrew's Mac, Oct 1 2026 19:18 CT: its nine downloads (sizes from the model folders).
ANDREW_LOCAL = [
    {'id': m, 'size_bytes': gb * GB}
    for m, gb in (
        ('EigenLabs/Qwen3.8-27B-4bit-mtp', 15), ('Qwen3.5-9B', 5.7), ('gemma-4-26b-qat-4bit', 29),
        ('gpt-oss-20b', 11), ('nvidia-nemotron-3.5-lightning', 35), ('qwen3-vl-30b-a3b-instruct', 17),
        ('qwen3.5-35b-a3b', 39), ('qwen3.6-35b-a3b-vl-mtp-mxfp8', 20), ('ternary-bonsai-2-27b', 16),
    )
]  # fmt: skip
GEMMA = 'gemma-4-26b-qat-4bit'


def close(a, b):
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-6)
    return a == b


def andrew(**changes):
    ctx = {
        'cell': 'M5 Pro|48',
        'chip': 'Apple M5 Pro',
        'memoryGB': 48,
        'catalog': CATALOG,
        'local': ANDREW_LOCAL,
        'payCurves': FIXTURE['payCurves'],
        'reference': FIXTURE['reference'],
        'classZones': None,
        'homes': [GEMMA],
        'state': {'enrolled': False, 'selected': []},
    }
    ctx.update(changes)
    return ctx


class Oct20Table(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(aa, '_table', OCT20_TABLE)
        patcher.start()
        self.addCleanup(patcher.stop)


def verdicts(advice):
    return {r['model']: r['verdict'] for r in advice['rows']}


def facts(advice):
    return {r['model']: r['fact'] for r in advice['rows']}


class ZonePortTests(unittest.TestCase):
    """The port answers what lib/pay-zones.ts zonesFor answers (same fixture in node)."""

    def test_zones_match_the_cards_on_the_shared_fixture(self):
        base = aa.static_table()['classes']
        table = aa.zone_table(aa.read_live_zones(FIXTURE['classZones']), base)
        curves = aa.read_curves(FIXTURE['payCurves'])
        for case, want in zip(FIXTURE['cases'], FIXTURE['expected']):
            reference = None if case.get('noCurves') else FIXTURE['reference']
            typical, _ = aa.reference_typical(reference, case['cell'], table)
            zones = aa.zones_for(case['model'], None if case.get('noCurves') else curves, typical,
                                 case['cell'], table)  # fmt: skip
            with self.subTest(**case):
                self.assertTrue(close(typical, want['typical']), (typical, want['typical']))
                for key in ('kind', 'fair', 'good', 'great', 'top', 'source', 'cell', 'for', 'from'):
                    self.assertTrue(close(zones.get(key), want.get(key)), (key, zones.get(key), want.get(key)))

    def test_static_table_is_the_cards_table(self):
        table = aa.static_table()
        self.assertEqual(table['edges'], [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2])
        row = table['classes']['M5 Pro|48']
        self.assertEqual(row['typical'], 0.00581)  # the Oct 25-Oct 26 rebuild (tools/pay-zone-from-network.mjs)
        self.assertEqual(row['models']['gemma']['good'], 0.1)
        self.assertEqual(row['models']['gemma']['great'], 0.25)

    def test_pressure_text_matches_the_card(self):
        for p, text in ((0.4257, '0.43'), (0.5, '0.5'), (1.84, '1.8'), (0.031, '0.03'), (2.0, '2'), (0, '0')):
            self.assertEqual(aa.pressure_text(p), text)


class AdviceTests(Oct20Table):
    def test_andrews_mac(self):
        """Andrew's M5 Pro 48 GB on Oct 1, information only, in BK Strategy Lab's order: own pay
        first (Qwen3.8 rarely pays here although the class pays from 0.5: this Mac's own 19 hours
        never reached Gemma's rate, R3 factor 0.39), then the class zone (Qwen3.6: with only Macs
        that have it loaded counted, Oct 1-Oct 20, it pays Gemma's rate from 0.25), then for a model
        the class has no row on, its stand-in's (Bonsai: M4 Pro 48 GB Macs, labelled)."""
        advice = aa.advise(andrew())
        self.assertEqual(facts(advice), {
            GEMMA: 'The Manager’s model',
            'qwen3.5-35b-a3b': 'Pays as well as Gemma on this Mac when demand is high',
            'ternary-bonsai-2-27b': 'Macs most like yours rarely earn on it',
            'EigenLabs/Qwen3.8-27B-4bit-mtp': 'Rarely pays on this Mac',
            'gpt-oss-20b': 'Rarely pays on this Mac',
            'nvidia-nemotron-3.5-lightning': 'Rarely pays on this Mac',
            'Qwen3.5-9B': 'Rarely pays on this Mac',
            'qwen3.6-35b-a3b-vl-mtp-mxfp8': 'Pays well on Macs most like yours',
            'qwen3-vl-30b-a3b-instruct': 'Autopilot doesn’t offer it',
        })  # fmt: skip
        rows = {r['model']: r for r in advice['rows']}
        self.assertEqual(rows['EigenLabs/Qwen3.8-27B-4bit-mtp']['detail'],
                         '19 h never reached Gemma’s rate; half of it from 1.3 requests per warm Mac')  # fmt: skip
        self.assertEqual(rows['gpt-oss-20b']['detail'], '36 h, low pay at any demand')
        self.assertIn('from 0.56 requests per warm Mac; this Mac’s own pay, 20 h', rows['qwen3.5-35b-a3b']['detail'])
        self.assertEqual(rows['qwen3.6-35b-a3b-vl-mtp-mxfp8']['evidence'], 'similar')
        self.assertEqual(rows['ternary-bonsai-2-27b']['detail'], 'Estimated from M4 Pro 48 GB Macs (no '
                         'public data yet for M5 Pro 48 GB Macs on this model); Oct 1–Oct 20')
        self.assertEqual(rows['qwen3-vl-30b-a3b-instruct']['detail'], 'not in Darkbloom’s catalog')
        self.assertEqual(rows[GEMMA]['name'], 'Gemma 4 26B')
        self.assertEqual([r['verdict'] for r in advice['rows']],
                         ['home', 'pays', 'pays', 'rarely', 'rarely', 'rarely', 'rarely', 'rarely', 'not-offered'])  # fmt: skip
        self.assertNotIn('download', verdicts(advice).values())  # gemma-4-26b: no data; 8-bit, MiMo don't fit
        self.assertIsNotNone(advice['sharingNote'])
        self.assertEqual(advice['limitNote'], 'While Autopilot is testing, your Mac serves only the models you '
                         'chose. When Darkbloom turns Autopilot on, it can choose from any model you’ve '
                         'downloaded; these are the ones that pay on this Mac.')  # fmt: skip
        self.assertEqual(len(advice['offered']), 8)
        for row in advice['rows']:  # facts only: no advice to act on
            for word in ('Remove', 'remove', 'Keep', 'keep', 'delete'):
                self.assertNotIn(word, row['fact'] + (row['detail'] or ''))

    def class_only(self, cell, memory, chip, local):
        return aa.advise(andrew(cell=cell, memoryGB=memory, chip=chip, payCurves=None, reference=None,
                                local=[{'id': m, 'size_bytes': 10 * GB} for m in local]))  # fmt: skip

    def test_strategy_lab_classes(self):
        """AUTOPILOT.md §2 rows from class data alone (no own history), with Strategy Lab's Oct 1
        answers: never reaching Fair on the class is "rarely earn"; no data is "No data yet"."""
        m5pro64 = self.class_only('M5 Pro|64', 64, 'Apple M5 Pro', [
            GEMMA, 'EigenLabs/Qwen3.8-27B-4bit-mtp', 'qwen3.6-35b-a3b-vl-mtp-mxfp8', 'gpt-oss-20b',
            'ternary-bonsai-2-27b', 'Qwen3.5-9B'])  # fmt: skip
        self.assertEqual(facts(m5pro64), {
            GEMMA: 'The Manager’s model',
            'EigenLabs/Qwen3.8-27B-4bit-mtp': 'Pays well on Macs like yours',
            'qwen3.6-35b-a3b-vl-mtp-mxfp8': 'Pays well on Macs most like yours',
            'ternary-bonsai-2-27b': 'No data yet',
            'Qwen3.5-9B': 'No data yet',
            'gpt-oss-20b': 'Macs like yours rarely earn on it',
        })  # fmt: skip
        gpt = next(r for r in m5pro64['rows'] if r['model'] == 'gpt-oss-20b')
        self.assertEqual(gpt['detail'], 'Oct 1–Oct 20')
        m4max128 = self.class_only('M4 Max|128', 128, 'Apple M4 Max', [
            GEMMA, 'qwen3.5-35b-a3b', 'qwen3.6-35b-a3b-vl-mtp-mxfp8', 'gpt-oss-20b', 'Qwen3.5-9B'])
        # Loaded Macs only (Sep 30-Oct 3): qwen3.6 never reaches Gemma's rate on this class, and
        # gpt-oss and Qwen3.5-9B have no row on it any more.
        self.assertEqual(verdicts(m4max128), {GEMMA: 'home', 'qwen3.5-35b-a3b': 'pays',
                                             'qwen3.6-35b-a3b-vl-mtp-mxfp8': 'rarely', 'gpt-oss-20b': 'unknown',
                                             'Qwen3.5-9B': 'unknown'})  # fmt: skip
        ultra = self.class_only('M3 Ultra|256', 256, 'Apple M3 Ultra', [
            GEMMA, 'mimo-v2.6-flash-mopd', 'qwen3.6-35b-a3b-vl-mtp-mxfp8'])
        mimo = next(r for r in ultra['rows'] if r['model'] == 'mimo-v2.6-flash-mopd')
        self.assertEqual((mimo['verdict'], mimo['evidence']), ('pays', 'darkbloom'))
        self.assertEqual(mimo['fact'], 'Darkbloom’s advice, Oct 1: 256 GB Macs do best on MiMo for now.')
        self.assertEqual(verdicts(ultra)['qwen3.6-35b-a3b-vl-mtp-mxfp8'], 'pays')  # good from 0.25 since Oct 1-Oct 20
        # Not on a 512 GB Mac's disk: named, as Darkbloom's advice.
        big = self.class_only('M3 Ultra|512', 512, 'Apple M3 Ultra', [GEMMA])
        self.assertEqual(verdicts(big).get('mimo-v2.6-flash-mopd'), 'download')

    def test_a_class_without_data_reads_its_stand_in_and_says_so(self):
        """M3 Max 64 GB: no row of its own; M4 Max 64 GB Macs stand in (similar_class.py), never
        M1/M2 Max 64 GB while a newer Max 64 GB class has data."""
        m3 = self.class_only('M3 Max|64', 64, 'Apple M3 Max', [GEMMA, 'qwen3.6-35b-a3b-vl-mtp-mxfp8', 'gpt-oss-20b'])
        rows = {r['model']: r for r in m3['rows']}
        q = rows['qwen3.6-35b-a3b-vl-mtp-mxfp8']
        self.assertEqual((q['evidence'], q['zones']['cell'], q['zones']['for']), ('similar', 'M4 Max|64', 'M3 Max|64'))
        self.assertIn('Macs most like yours', q['fact'])
        self.assertTrue(q['detail'].endswith(
            'Estimated from M4 Max 64 GB Macs (no public data yet for M3 Max 64 GB Macs on this model); '
            'Oct 1–Oct 20'), q['detail'])
        for row in m3['rows']:
            self.assertNotIn('M1 Max', row['detail'] or '')
            self.assertNotIn('M2 Max', row['detail'] or '')
        # A 24 GB Mac never gets a stand-in: cautious starting zones only, "No data yet".
        small = self.class_only('M5 Pro|24', 24, 'Apple M5 Pro', ['gpt-oss-20b'])
        gpt = small['rows'][0]
        self.assertEqual((gpt['fact'], gpt['evidence'], gpt['zones']['for']), ('No data yet', 'generic', None))

    BINS = [[40, 0.02], [40, 0.05], [40, 0.09], [40, 0.12], [40, 0.15], [40, 0.18], [40, 0.2], [40, 0.22]]

    def network_row(self, model, methods):
        """Andrew's Mac on class rows only, the network view sending 8 bins for `model`."""
        zones = {'generatedAt': 1, 'classes': {'M5 Pro|48': {'typical': None, 'typicalWindows': 0,
                                                               'models': {model: self.BINS}}}}  # fmt: skip
        if methods is not None:
            zones['classes']['M5 Pro|48']['methods'] = methods
        advice = aa.advise(andrew(payCurves=None, reference=None, classZones=zones))
        row = next(r for r in advice['rows'] if r['model'] == model)
        self.assertEqual(row['evidence'], 'class')
        return row['zones']['from'], row['zones']['method'], row['detail']

    def test_a_legacy_network_row_never_replaces_the_loaded_only_table(self):
        """Loaded Macs only (Andrew, Oct 3): the static table counts only Macs with the model
        loaded, so a network row the site still counts the older way (zones_method 'legacy') never
        replaces its row; once the site counts the row the loaded way, the network row takes over
        (as lib/pay-zones.ts zoneTable). A file without the field: the bin rule as before."""
        q36 = 'Qwen3.5-9B'  # the table has a row on M5 Pro 48 GB (since 0.9.22; Qwen3.6 has none now)
        older = self.network_row(q36, {q36: 'legacy'})
        self.assertEqual(older[:2], ('table', None))
        self.assertTrue(older[2].endswith('; Oct 1–Oct 20'), older[2])
        self.assertEqual(self.network_row(q36, {q36: 'loaded'}), (
            'network', 'loaded', 'Gemma’s usual rate from 0.1 requests per warm Mac; up to 31 days'))  # fmt: skip
        for odd in (None, {}, {q36: 'later'}, 'x'):
            self.assertEqual(self.network_row(q36, odd)[:2], ('network', None), odd)
            self.assertTrue(self.network_row(q36, odd)[2].endswith('; up to 31 days'), odd)

    def test_a_legacy_network_row_is_never_used_even_without_a_table_row(self):
        """Earnings figures count only Macs with the model loaded (Andrew, Oct 6, after a 'legacy'
        Qwen 3.5 9B row read ~$0.19/hr, 10x Gemma): a 'legacy' network row is not used even where
        the table has no row (Nemotron on M5 Pro 48 GB, nor a stand-in; gpt-oss has a table row there
        since Oct 1-Oct 20); the loaded row is, as before."""
        model = 'nvidia-nemotron-3.5-lightning'
        self.assertNotIn('nemotron', aa.static_table()['classes']['M5 Pro|48']['models'])
        zones = {'generatedAt': 1, 'classes': {'M5 Pro|48': {'typical': None, 'typicalWindows': 0,
                 'models': {model: self.BINS}, 'methods': {model: 'legacy'}}}}  # fmt: skip
        advice = aa.advise(andrew(payCurves=None, reference=None, classZones=zones))
        row = next(r for r in advice['rows'] if r['model'] == model)
        self.assertNotEqual(row['zones'].get('from'), 'network')
        self.assertNotIn('without the model loaded', row['detail'] or '')
        self.assertEqual(self.network_row(model, {model: 'loaded'})[2],
                         'Gemma’s usual rate from 0.1 requests per warm Mac; up to 31 days')  # fmt: skip

    def test_darkbloom_advice_is_isolated(self):
        """Without the entry (after Strategy Lab's Oct 8 recheck), MiMo follows the class zone;
        this Mac's own pay comes before Darkbloom's advice."""
        with patch.dict(aa.DARKBLOOM_ADVICE, clear=True):
            ultra = self.class_only('M3 Ultra|256', 256, 'Apple M3 Ultra', [GEMMA, 'mimo-v2.6-flash-mopd'])
        mimo = next(r for r in ultra['rows'] if r['model'] == 'mimo-v2.6-flash-mopd')
        self.assertEqual((mimo['verdict'], mimo['evidence']), ('rarely', 'class'))
        curves = {'saturation': 2.0, 'floor': 0.01, 'models': {'mimo-v2.6-flash-mopd': {
            'level': 0.01, 'exponent': 0.5, 'periods': 20, 'hours': 40, 'maxPressure': 2.0}}}  # fmt: skip
        own = aa.advise(andrew(cell='M3 Ultra|256', memoryGB=256, chip='Apple M3 Ultra', payCurves=curves,
                               local=[{'id': 'mimo-v2.6-flash-mopd', 'size_bytes': 173 * GB}]))  # fmt: skip
        self.assertEqual(own['rows'][0]['fact'], 'Rarely pays on this Mac')

    def test_thin_low_pay_says_not_enough_data_as_model_demand_does(self):
        """59.1 (Release's review): Model demand says "Not enough data" for low pay on under 30 h
        (lib/pay-zones.ts unsureLowPay); the advice no longer says "Rarely pays" for it."""
        model = 'mimo-v2.6-flash-mopd'
        mac = dict(cell='M3 Ultra|256', memoryGB=256, chip='Apple M3 Ultra',
                   local=[{'id': model, 'size_bytes': 173 * GB}])  # fmt: skip
        thin = {'saturation': 2.0, 'floor': 0.01, 'models': {model: {
            'level': 0.01, 'exponent': 0.5, 'periods': 20, 'hours': 10, 'maxPressure': 2.0}}}  # fmt: skip
        with patch.dict(aa.DARKBLOOM_ADVICE, clear=True):
            row = aa.advise(andrew(payCurves=thin, **mac))['rows'][0]
        self.assertEqual((row['verdict'], row['fact']), ('unknown', aa.NOT_ENOUGH))
        # The same rule on a class row: under 30 hours behind a low-pay row is not enough data.
        zones = {'kind': 'zones', 'fair': None, 'good': None, 'source': 'class', 'hours': 12}
        self.assertEqual(aa.unsure_low_pay(zones, None, None, 0.1)['unsure'], 'thin')
        self.assertNotIn('unsure', aa.unsure_low_pay({**zones, 'hours': 300}, None, None, 0.1))
        self.assertEqual(aa.judge(model, {**zones, 'unsure': 'thin'}, None, 256)[2], aa.NOT_ENOUGH)
        # This Mac's own curve pays at least half Gemma's at its top load: not "rarely" either.
        own = {'saturation': 2.0, 'floor': 0.01, 'models': {model: {
            'level': 0.2, 'exponent': 0.5, 'periods': 20, 'hours': 100, 'maxPressure': 2.0}}}  # fmt: skip
        zones = {'kind': 'zones', 'fair': None, 'good': None, 'source': 'own'}
        self.assertEqual(aa.unsure_low_pay(zones, own['models'][model], own, 0.2)['unsure'], 'own')

    def test_models_not_on_this_mac_are_named_only_on_real_evidence(self):
        advice = self.class_only('M5 Pro|64', 64, 'Apple M5 Pro', [GEMMA])
        named = [r for r in advice['rows'] if r['verdict'] == 'download']
        # Oct 1-Oct 20, loaded Macs only: Qwen3.8 pays Gemma's rate on M5 Pro 64 GB from 0.25 (its
        # M5 rows count only the days since Darkbloom 0.9.22); Qwen3.6 has no M5 row, so M4 Pro 64
        # GB Macs stand in, labelled.
        self.assertEqual([r['model'] for r in named],
                         ['EigenLabs/Qwen3.8-27B-4bit-mtp', 'qwen3.6-35b-a3b-vl-mtp-mxfp8'])  # fmt: skip
        self.assertFalse(named[0]['downloaded'])
        self.assertEqual(named[0]['fact'], 'Pays well on Macs like yours')
        self.assertEqual(
            named[0]['detail'], 'Gemma’s usual rate from 0.25 requests per warm Mac; Oct 1–Oct 20'
        )
        self.assertEqual(named[1]['fact'], 'Pays well on Macs most like yours')
        self.assertEqual(
            named[1]['detail'], 'Gemma’s usual rate from 0.25 requests per warm Mac; Estimated from '
            'M4 Pro 64 GB Macs (no public data yet for M5 Pro 64 GB Macs on this model); Oct 1–Oct 20'
        )  # fmt: skip
        # M3 Pro 36: only cautious starting zones (not data), so nothing is named.
        self.assertEqual([r for r in self.class_only('M3 Pro|36', 36, 'Apple M3 Pro', [GEMMA])['rows']
                          if r['verdict'] == 'download'], [])  # fmt: skip
        # M4 Max 64: Qwen3.8 needs an M5 (doesn't fit); qwen3.6, qwen3.5-35b and Qwen3.5-9B pay there.
        m4 = self.class_only('M4 Max|64', 64, 'Apple M4 Max', [GEMMA])
        self.assertEqual([r['model'] for r in m4['rows'] if r['verdict'] == 'download'],
                         ['qwen3.5-35b-a3b', 'Qwen3.5-9B', 'qwen3.6-35b-a3b-vl-mtp-mxfp8'])  # fmt: skip

    def test_models_autopilot_leaves_out_anyway(self):
        catalog = [dict(r) for r in CATALOG]
        next(r for r in catalog if r['id'] == 'gpt-oss-20b')['active'] = False
        advice = aa.advise(andrew(catalog=catalog))
        rows = {r['model']: r for r in advice['rows']}
        self.assertEqual((rows['gpt-oss-20b']['verdict'], rows['gpt-oss-20b']['detail']),
                         ('not-offered', 'Darkbloom no longer serves it'))  # fmt: skip
        self.assertNotIn('gpt-oss-20b', advice['offered'])
        small = aa.advise(andrew(memoryGB=24, local=[{'id': 'gemma-4-26b-8bit', 'size_bytes': 28 * GB}]))
        self.assertEqual(small['rows'][0]['detail'], 'too big for this Mac')  # Darkbloom serves <= RAM - 4 GB

    def test_nothing_before_the_catalog_and_no_fit_test_before_the_hardware(self):
        self.assertEqual(aa.advise(andrew(catalog=[]))['rows'], [])
        unsized = aa.advise(andrew(memoryGB=None))
        self.assertEqual(verdicts(unsized)['nvidia-nemotron-3.5-lightning'], 'rarely')  # not "too big"
        self.assertNotIn('download', verdicts(unsized).values())

    def test_sharing_note_only_with_gemma_and_another_model(self):
        only = aa.advise(andrew(local=[{'id': GEMMA, 'size_bytes': GB}]))
        self.assertIsNone(only['sharingNote'])
        self.assertIn('about half', aa.advise(andrew())['sharingNote'])

    def test_pinned_home_says_autopilot_wont_unload_it(self):
        advice = aa.advise(andrew(homes=[GEMMA, 'gpt-oss-20b'], state={'enrolled': True}))
        rows = {r['model']: r for r in advice['rows']}
        self.assertEqual((rows['gpt-oss-20b']['fact'], rows['gpt-oss-20b']['detail']),
                         ('The Manager’s model', 'pinned, so Autopilot won’t unload it'))  # fmt: skip


class DownloadGuardTests(Oct20Table):
    """Models not on this Mac are named only on real evidence (BK Main from BK Strategy Lab,
    Oct 8): never from thin evidence; with the network view's zones, only when the good
    zone is reached in >= 25% of the class's windows or the typical demand's $/h beats Gemma's
    typical; without them, never on a class whose typical gemma is under $0.02/h."""

    Q38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
    # Qwen3.8 on M5 Pro 64 GB in this test's table: good from 0.75 against a $0.10/h typical.
    USD = [0.01, 0.02, 0.05, 0.08, 0.12, 0.15, 0.2, 0.25]
    TABLE = {'M5 Pro|64': {'typical': 0.1, 'models': {'qwen3.8': {
        'fair': 0.25, 'good': 0.75, 'great': None, 'top': None, 'usd': USD}}}}  # fmt: skip

    def named(self, **changes):
        ctx = andrew(cell='M5 Pro|64', memoryGB=64, payCurves=None, reference=None, table=self.TABLE,
                     local=[{'id': GEMMA, 'size_bytes': 10 * GB}])  # fmt: skip
        ctx.update(changes)
        return [r['model'] for r in aa.advise(ctx)['rows'] if r['verdict'] == 'download']

    def live(self, windows, usd=None, method=None):
        bins = [[w, v] for w, v in zip(windows, usd or self.USD)]
        c = {'typical': None, 'typicalWindows': 0, 'models': {self.Q38: bins}}
        if method:
            c['methods'] = {self.Q38: method}
        return {'generatedAt': 1, 'classes': {'M5 Pro|64': c}}

    def test_without_windows_the_table_row_names_it(self):
        self.assertEqual(self.named(), [self.Q38])

    def test_a_thin_row_is_never_named_and_reads_not_enough_data(self):
        table = json.loads(json.dumps(self.TABLE))
        table['M5 Pro|64']['models']['qwen3.8']['thin'] = True
        self.assertEqual(self.named(table=table), [])
        # On this Mac's disk: no verdict either way.
        on_disk = aa.advise(andrew(cell='M5 Pro|64', memoryGB=64, payCurves=None, reference=None, table=table,
                                   local=[{'id': self.Q38, 'size_bytes': 10 * GB}]))  # fmt: skip
        row = on_disk['rows'][0]
        self.assertEqual((row['verdict'], row['fact']), ('unknown', 'Not enough data yet'))

    def test_a_thin_own_curve_is_never_named(self):
        curves = {'saturation': 2.0, 'floor': 0.01, 'models': {self.Q38: {
            'level': 0.4, 'exponent': 0.5, 'periods': 20, 'hours': 10, 'maxPressure': 2.0}}}  # fmt: skip
        reference = {'model': GEMMA, 'hours': 48, 'usdPerHour': 0.1, 'p25': None, 'p75': None}
        own = dict(payCurves=curves, reference=reference, table={})  # own pay, no class row
        self.assertEqual(self.named(**own), [self.Q38])
        curves['models'][self.Q38]['thin'] = True
        self.assertEqual(self.named(**own), [])
        self.assertEqual(aa.read_curves(curves)['models'][self.Q38]['thin'], True)

    def test_good_zone_rare_in_the_last_7_days_is_not_named(self):
        # 50 of 750 windows at 0.75+ (7%), the median window at 0.1-0.25 paying $0.02 < $0.10.
        rare = self.live([200, 200, 200, 100, 20, 10, 10, 10])
        self.assertEqual(self.named(classZones=rare), [])
        # 300 of 500 at 0.75+ (60%): named.
        self.assertEqual(self.named(classZones=self.live([50, 50, 50, 50, 100, 100, 50, 50])), [self.Q38])
        # Exactly a quarter: named.
        self.assertEqual(self.named(classZones=self.live([100, 100, 100, 0, 25, 25, 25, 25])), [self.Q38])

    def test_typical_demand_beating_gemmas_typical_names_it(self):
        # Good rare (7%), but the median window's bin pays $0.06 against this Mac's own $0.05.
        usd = [0.06, 0.06, 0.07, 0.08, 0.12, 0.15, 0.2, 0.25]
        zones = self.live([200, 200, 200, 100, 20, 10, 10, 10], usd)
        reference = {'model': GEMMA, 'hours': 48, 'usdPerHour': 0.05, 'p25': None, 'p75': None}
        self.assertEqual(self.named(classZones=zones, reference=reference), [self.Q38])
        self.assertEqual(aa.typical_pay(zones['classes']['M5 Pro|64']['models'][self.Q38]), 0.06)
        # A median bin under 12 windows has no figure.
        self.assertIsNone(aa.typical_pay([[5, 1.0]] + [[0, None]] * 7))

    def test_a_legacy_row_is_not_reachability_data(self):
        # The 'legacy' row isn't used: the static row and the fallback (typical $0.10 >= $0.02).
        rare = self.live([200, 200, 200, 100, 20, 10, 10, 10], method='legacy')
        self.assertEqual(self.named(classZones=rare), [self.Q38])

    def test_no_windows_and_a_low_paying_class_names_nothing(self):
        low = {'M4 Pro|48': {'typical': 0.0133, 'models': {'qwen3.6': {
            'fair': 0, 'good': 0.25, 'great': None, 'top': 0.5, 'usd': [0.01, 0.012, 0.02] + [None] * 5}}}}  # fmt: skip
        ctx = dict(cell='M4 Pro|48', chip='Apple M4 Pro', memoryGB=48, table=low)
        self.assertEqual(self.named(**ctx), [])
        on_disk = aa.advise(andrew(payCurves=None, reference=None,
                                   local=[{'id': 'qwen3.6-35b-a3b-vl-mtp-mxfp8', 'size_bytes': 10 * GB}],
                                   **ctx))  # fmt: skip
        self.assertEqual(on_disk['rows'][0]['verdict'], 'pays')  # facts on this Mac's disk unchanged
        # $0.02/h or more: named.
        low['M4 Pro|48']['typical'] = 0.02
        self.assertEqual(self.named(**ctx), ['qwen3.6-35b-a3b-vl-mtp-mxfp8'])

    def test_a_stand_in_from_a_low_paying_class_names_nothing(self):
        # The bundled table: M5 Pro 48 GB has no Qwen3.6 row; M4 Pro 48 GB's ($0.012/h gemma)
        # would say it pays, so it isn't named.
        advice = aa.advise(andrew(payCurves=None, reference=None, local=[{'id': GEMMA, 'size_bytes': 10 * GB}]))
        rows = {r['model']: r for r in advice['rows']}
        self.assertNotIn('qwen3.6-35b-a3b-vl-mtp-mxfp8', rows)
        zones = aa.zones_for('qwen3.6-35b-a3b-vl-mtp-mxfp8', None, advice['typical']['usdPerHour'], 'M5 Pro|48',
                             aa.static_table()['classes'])  # fmt: skip
        self.assertEqual((zones['source'], zones['cell']), ('similar', 'M4 Pro|48'))
        self.assertLess(aa.static_table()['classes']['M4 Pro|48']['typical'], aa.DOWNLOAD_MIN_CLASS_TYPICAL)

    def test_darkbloom_advice_is_kept(self):
        big = aa.advise(andrew(cell='M3 Ultra|512', memoryGB=512, chip='Apple M3 Ultra', payCurves=None,
                               reference=None, table={}, local=[{'id': GEMMA, 'size_bytes': 10 * GB}]))  # fmt: skip
        self.assertIn('mimo-v2.6-flash-mopd', [r['model'] for r in big['rows'] if r['verdict'] == 'download'])


class BonsaiNineTests(Oct20Table):
    """Ternary Bonsai 2 9B (launch day, Oct 15): a model of its own. With no pay history it reads
    "No data yet" and never borrows the 27B's rows; its network pay is read as soon as it exists."""

    NINE = 'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit'
    BONSAI = 'ternary-bonsai-2-27b'
    ROW = {'id': NINE, 'display_name': 'Ternary Bonsai 2 9B', 'size_gb': 3.5, 'min_ram_gb': 24,
           'active': True, 'status': 'beta'}  # fmt: skip

    def advise(self, local, **changes):
        """Andrew's Mac with the 9B in the catalog and `local` on disk: model -> row."""
        ctx = andrew(catalog=CATALOG + [self.ROW], payCurves=None, reference=None,
                     local=[{'id': m, 'size_bytes': 10 * GB} for m in local])  # fmt: skip
        ctx.update(changes)
        return {r['model']: r for r in aa.advise(ctx)['rows']}

    def test_the_short_names_match_the_card_and_keep_the_9b_apart(self):
        source = (NATIVE.parent / 'lib' / 'pay-zones.ts').read_text()
        block = re.search(
            r'const SHORT: Record<string, string> = \{(.*?)\n\};', source, re.S
        ).group(1)
        card = dict(re.findall(r"'([^']+)': '([^']+)',", re.sub(r'//.*', '', block)))
        self.assertEqual(card, aa.SHORT)  # kept identical by hand: lib/pay-zones.ts SHORT
        self.assertEqual(aa.short_key(self.NINE), 'bonsai-9b')
        self.assertEqual(aa.short_key(self.BONSAI), 'bonsai')

    def test_no_pay_data_reads_no_data_yet_and_never_the_27bs_rows(self):
        rows = self.advise([GEMMA, self.BONSAI, self.NINE])
        # Andrew's class has no 27B row of its own, so M4 Pro 48 GB Macs stand in for it; the 9B is
        # another model, so none of that is its.
        self.assertEqual(rows[self.BONSAI]['evidence'], 'similar')
        nine = rows[self.NINE]
        self.assertEqual(
            (nine['verdict'], nine['fact'], nine['evidence']), ('unknown', 'No data yet', 'none')
        )
        self.assertEqual(nine['name'], 'Ternary Bonsai 2 9B')

    def test_its_network_pay_is_read_for_it_alone(self):
        zones = {'generatedAt': 1, 'classes': {'M5 Pro|48': {'typical': None, 'typicalWindows': 0,
                 'models': {self.NINE: AdviceTests.BINS}}}}  # fmt: skip
        rows = self.advise([GEMMA, self.BONSAI, self.NINE], classZones=zones)
        self.assertEqual(
            (rows[self.NINE]['evidence'], rows[self.NINE]['zones']['from']), ('class', 'network')
        )
        self.assertEqual(rows[self.BONSAI]['evidence'], 'similar')  # the 27B reads as before
        # Not on this Mac's disk: named as a download once Macs like it earn on it.
        named = self.advise([GEMMA], classZones=zones)[self.NINE]
        self.assertEqual((named['verdict'], named['downloaded']), ('download', False))


class DetectTests(unittest.TestCase):
    def test_detection_is_autopilots_and_reads_both_snapshot_keys(self):
        now = 1000.0
        for key in ('autopilot', 'autopilot_state'):  # 0.9.15, 0.9.16
            raw = {'written_at': now - 5, 'version': '0.9.16', key: {
                'enabled': True, 'observe_only': True, 'selected_models': ['a', 'b'],
                'pinned_models': ['a'], 'resident_models': [{'model_id': 'a'}]},
                'autopilot_phase': 'shadow'}  # fmt: skip
            st = aa.detect(raw, None, (), now)
            self.assertTrue(st['enrolled'])
            self.assertEqual(st['phase'], 'shadow')
            self.assertEqual(st['selected'], ['a', 'b'])
            self.assertEqual([r['model'] for r in st['resident']], ['a'])
            self.assertFalse(st['cantTakeCommands'])
        st = aa.detect({'written_at': now - 5, 'version': '0.9.15', 'autopilot': {'enabled': True}}, None, (), now)
        self.assertTrue(st['cantTakeCommands'])
        self.assertFalse(aa.detect({'version': '0.9.14'}, None, (), now)['enrolled'])


class ViewTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.raw = {'written_at': self.now - 5, 'version': '0.9.16', 'autopilot_phase': 'shadow',
                    'autopilot_state': {'enabled': True, 'observe_only': True, 'selected_models': [GEMMA],
                                        'pinned_models': [GEMMA]}}  # fmt: skip
        self.macos = '27.0'
        self.advice = aa.AutopilotAdvice(lambda: andrew(raw=self.raw, home=None, options=[], macOS=self.macos),
                                         clock=lambda: self.now)  # fmt: skip

    def test_enrolled_view_is_facts_only(self):
        view = self.advice.view()
        self.assertTrue(view['enrolled'])
        self.assertFalse(view['preview'])
        self.assertEqual(view['phase'], 'shadow')
        self.assertEqual(view['version'], '0.9.16')
        self.assertEqual(len(view['rows']), 9)
        for key in ('canRemove', 'canUpdateList', 'expected', 'lastResult', 'actionsBlocked'):
            self.assertNotIn(key, view)
            self.assertFalse(any(key in r for r in view['rows']))

    def test_not_enrolled_macos_27_gets_the_preview(self):
        self.raw['autopilot_state'] = {'enabled': False}
        self.raw['autopilot_phase'] = 'off'
        view = self.advice.view()
        self.assertTrue(view['preview'])
        self.assertTrue(view['eligible'])
        self.macos = '26.4'
        self.assertFalse(self.advice.view()['eligible'])


class AdviceHTTPTests(unittest.TestCase):
    """GET on the Mac and the phone; POST only on the Mac."""

    def setUp(self):
        import test_remote

        self.base = test_remote.RemoteHTTPBase
        self.base.setUp(self)
        self.read = lambda *a, **k: self.base.read(self, *a, **k)
        self.collector = self.local.RequestHandlerClass.collector
        self.write = {**self.headers, 'Content-Type': 'application/json',
                      'Origin': 'https://' + test_remote.HOST + ':8443'}  # fmt: skip

    def tearDown(self):
        for server in (self.local, self.phone):
            server.shutdown()
            server.server_close()
        self.collector.close()
        self.collector.history.close()
        self.tmp.cleanup()

    def test_get_on_the_mac_and_the_phone_and_no_post(self):
        import urllib.error

        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(server, '/api/autopilot/advice', headers) as response:
                view = json.load(response)
            self.assertEqual(view['rows'], [])
            self.assertFalse(view['enrolled'])
        body = json.dumps({'action': 'remove', 'model': 'gpt-oss-20b'}).encode()
        for server, headers in ((self.local, {'Content-Type': 'application/json'}), (self.phone, self.write)):
            with self.assertRaises(urllib.error.HTTPError) as result:
                self.read(server, '/api/autopilot/advice', headers, body)
            self.assertIn(result.exception.code, (403, 501))
