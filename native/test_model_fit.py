"""model_fit: what a Mac can ever load (beta 52; BK Guardian's verified Darkbloom v0.9.17 rule)."""

import unittest

import darkbloom_setup as ds
import model_fit as mf
from network_view import fitting

# The live catalog, Oct 3 (api.darkbloom.dev/v1/models/catalog).
CATALOG = [
    {'id': i, 'display_name': i, 'size_gb': b / 1e9, 'total_size_bytes': b, 'min_ram_gb': ram,
     'status': status, 'active': True, 'required_provider_capabilities': caps}
    for i, b, ram, status, caps in [
        ('gpt-oss-20b', 12104215835, 24, 'active', []),
        ('Qwen3.5-9B', 6113952230, 24, 'active', []),
        ('ternary-bonsai-2-27b', 8608670713, 24, 'active', []),
        ('qwen3.6-35b-a3b-vl-mtp-mxfp8', 21308856601, 32, 'active', []),
        ('EigenLabs/Qwen3.8-27B-4bit-mtp', 16320415757, 36, 'active', ['apple_m5', 'mlx_nax']),
        ('gemma-4-26b', 27986040506, 36, 'active', []),
        ('gemma-4-26b-qat-4bit', 15641239295, 36, 'beta', []),
        ('qwen3.5-35b-a3b', 20893747852, 36, 'beta', []),
        ('nvidia-nemotron-3.5-lightning', 18544223673, 48, 'beta', []),
        ('gemma-4-26b-8bit', 27986040506, 64, 'beta', []),
    ]
]  # fmt: skip
ROW = {r['id']: r for r in CATALOG}


def need(model):
    return round(mf.load_need_gb(model, mf.catalog_weights_gb(ROW[model])), 1)


class LoadRuleTest(unittest.TestCase):
    def test_guardians_verified_needs(self):
        # FIT-24GB.md "Fit rule (verified)": weights = bytes / 2^30 x 1.2, + activation + 1 GiB KV.
        self.assertEqual(need('gpt-oss-20b'), 18.0)  # activation 3.5 for exactly this id
        self.assertEqual(need('Qwen3.5-9B'), 13.3)
        self.assertEqual(need('gemma-4-26b-qat-4bit'), 24.0)  # Andrew's refusals said "need 23.9"
        self.assertEqual(need('qwen3.6-35b-a3b-vl-mtp-mxfp8'), 30.3)

    def test_the_reserve_is_4_gb_up_to_40_gb_then_ten_percent(self):
        self.assertEqual([mf.load_reserve_gb(g) for g in (16, 24, 36, 40)], [4, 4, 4, 4])
        self.assertAlmostEqual(mf.load_reserve_gb(48), 4.8)
        self.assertAlmostEqual(mf.load_reserve_gb(128), 12.8)
        self.assertEqual(mf.load_reserve_gb(24, config_reserve=6), 6)  # provider.toml can raise it

    def test_the_ceiling_leaves_the_reserve_and_4_gb_for_macos(self):
        self.assertEqual([mf.ceiling_gb(g) for g in (24, 32, 36)], [16, 24, 28])

    def test_what_each_size_can_ever_load(self):
        loads = lambda gb: sorted(r['id'] for r in CATALOG if not mf.row_never_loads(r, gb))
        self.assertEqual(loads(16), [])
        self.assertEqual(loads(24), ['Qwen3.5-9B'])  # never GPT-OSS (18.0) or Bonsai (16.1)
        self.assertNotIn('qwen3.6-35b-a3b-vl-mtp-mxfp8', loads(32))  # 30.3 > 24
        self.assertIn('gpt-oss-20b', loads(32))
        self.assertNotIn('gemma-4-26b', loads(36))  # 37.8 > 28
        self.assertIn('gemma-4-26b', loads(48))  # 37.8 <= 39.2
        self.assertEqual(loads(64), sorted(ROW))

    def test_nemotron_super_and_glm_flash_need_a_128_and_a_256_gb_mac(self):
        # Live catalog rows, Oct 23 (provider 0.10.0 added both). Neither can load on a 48 GB Mac.
        rows = [
            {'id': 'nvidia-nemotron-3.5-super', 'display_name': 'NVIDIA: Nemotron 3.5 Super',
             'size_gb': 75.055570029, 'total_size_bytes': 75055570029, 'min_ram_gb': 128,
             'status': 'beta', 'active': True, 'required_provider_capabilities': []},
            {'id': 'glm-5.3-flash', 'display_name': 'Z.ai: GLM-5.3-Flash',
             'size_gb': 181.752181866, 'total_size_bytes': 181752181866, 'min_ram_gb': 256,
             'status': 'beta', 'active': True,
             'required_provider_capabilities': ['apple_m5', 'mlx_nax', 'glm5_next_v1']},
        ]  # fmt: skip
        sup, glm = rows
        self.assertEqual(round(mf.load_need_gb(sup['id'], mf.catalog_weights_gb(sup)), 1), 90.4)
        self.assertEqual(round(mf.load_need_gb(glm['id'], mf.catalog_weights_gb(glm)), 1), 209.6)
        for gb in (48, 64, 96):
            self.assertTrue(mf.row_never_loads(sup, gb), gb)
        self.assertFalse(mf.row_never_loads(sup, 128))
        for gb in (48, 128, 192):
            self.assertTrue(mf.row_never_loads(glm, gb), gb)
        self.assertFalse(mf.row_never_loads(glm, 256))
        # Setup does not offer either on Andrew's M5 Pro 48 GB (size); GLM's glm5_next_v1 is a
        # runtime requirement BloomGauge cannot verify, so it is never offered on any Mac.
        self.assertEqual(ds.fits(sup, 48, 'Apple M5 Pro'), 'size')
        self.assertEqual(ds.fits(glm, 48, 'Apple M5 Pro'), 'size')
        self.assertEqual(ds.fits(glm, 512, 'Apple M5 Ultra'), 'capabilities')

    def test_ternary_bonsai_9b_fits_a_24_gb_mac_where_the_27b_never_does(self):
        # The live catalog row on launch day, Oct 15 (api.darkbloom.dev/v1/models/catalog).
        nine = {'id': 'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit', 'display_name': 'Ternary Bonsai 2 9B',
                'size_gb': 3.47518146, 'total_size_bytes': 3475181460, 'min_ram_gb': 24,
                'status': 'active', 'active': True, 'required_provider_capabilities': []}  # fmt: skip
        self.assertEqual(round(mf.load_need_gb(nine['id'], mf.catalog_weights_gb(nine)), 1), 10.4)
        self.assertFalse(mf.row_never_loads(nine, 24))
        self.assertTrue(mf.row_never_loads(nine, 16))
        self.assertIsNone(ds.fits_here(nine, 24, 'Apple M4'))
        self.assertTrue(mf.row_never_loads(ROW['ternary-bonsai-2-27b'], 24))  # 16.1 > 16

    def test_unknown_sizes_never_hide_a_model(self):
        self.assertFalse(mf.never_loads('x', None, 24))
        self.assertFalse(mf.never_loads('x', 30, None))
        self.assertFalse(mf.row_never_loads({'id': 'x'}, 24))
        self.assertFalse(mf.row_never_loads(None, 24))
        # size_gb stands in for total_size_bytes when the catalog leaves it out
        self.assertTrue(mf.row_never_loads({'id': 'gpt-oss-20b', 'size_gb': 12.1}, 24))

    def test_the_model_controls_say_it_plainly(self):
        weights = mf.catalog_weights_gb(ROW['gpt-oss-20b'])
        self.assertEqual(
            mf.too_big_reason('gpt-oss-20b', weights, 24),
            'Too big for this Mac: loading it needs about 22 GB of free memory, and a 24 GB Mac '
            'never has that much free.',
        )
        self.assertIsNone(mf.too_big_reason('gpt-oss-20b', weights, 32))
        self.assertIsNone(mf.too_big_reason('gpt-oss-20b', None, 24))


class WhereBloomGaugeOffersModelsTest(unittest.TestCase):
    def test_setup_never_offers_or_recommends_gpt_oss_on_24_gb(self):
        ids = lambda gb, **kw: [r['id'] for r in ds.offer(CATALOG, gb, 'Apple M4', **kw)]
        self.assertEqual(ids(24), ['Qwen3.5-9B'])
        # Already downloaded no longer makes it the recommended default.
        self.assertEqual(ids(24, downloaded={'gpt-oss-20b'}), ['Qwen3.5-9B'])
        figures = {'gpt-oss-20b': {'usdPerHour': 0.5, 'days': 5}}
        self.assertEqual(ids(24, figures=figures), ['Qwen3.5-9B'])
        self.assertIn('gpt-oss-20b', ids(32))

    def test_fits_here_keeps_darkbloom_reasons_and_adds_load(self):
        self.assertEqual(ds.fits_here(ROW['gpt-oss-20b'], 24, 'Apple M4'), 'load')
        self.assertIsNone(ds.fits(ROW['gpt-oss-20b'], 24, 'Apple M4'))  # Darkbloom's own rule
        self.assertEqual(ds.fits_here(ROW['gemma-4-26b-8bit'], 24, 'Apple M4'), 'size')
        self.assertEqual(ds.fits_here(ROW['EigenLabs/Qwen3.8-27B-4bit-mtp'], 48, 'Apple M4'), 'capabilities')
        self.assertIsNone(ds.fits_here(ROW['Qwen3.5-9B'], 24, 'Apple M4'))

    def test_macs_like_yours_lists_them_as_not_fitting(self):
        fit = dict(fitting(CATALOG, 24, 'Apple M4', set()))
        self.assertEqual(fit['gpt-oss-20b'], 'load')
        self.assertEqual(fit['ternary-bonsai-2-27b'], 'load')
        self.assertIsNone(fit['Qwen3.5-9B'])

    def test_a_model_this_mac_serves_is_never_one_it_has_no_room_to_load(self):
        # Its own proof that it loads beats the rule; Darkbloom's own reasons still stand.
        self.assertIsNone(ds.fits_here(ROW['gpt-oss-20b'], 24, 'Apple M4', serving=True))
        big = ROW['gemma-4-26b-8bit']
        self.assertEqual(ds.fits_here(big, 24, 'Apple M4', serving=True), 'size')
        self.assertEqual(
            ds.fits_here(ROW['EigenLabs/Qwen3.8-27B-4bit-mtp'], 48, 'Apple M4', serving=True),
            'capabilities',
        )
        fit = dict(fitting(CATALOG, 24, 'Apple M4', set(), {'gpt-oss-20b'}))
        self.assertIsNone(fit['gpt-oss-20b'])
        self.assertEqual(fit['ternary-bonsai-2-27b'], 'load')
        # Setup: a downloaded model that serves now is still offered (and, on disk, the pick);
        # one only on disk is not.
        ids = lambda **kw: [r['id'] for r in ds.offer(CATALOG, 24, 'Apple M4', **kw)]
        serving = ids(downloaded={'gpt-oss-20b'}, serving={'gpt-oss-20b'})
        self.assertEqual(serving, ['gpt-oss-20b', 'Qwen3.5-9B'])
        self.assertEqual(ids(downloaded={'gpt-oss-20b'}), ['Qwen3.5-9B'])
        self.assertEqual(ids(serving={'gemma-4-26b-8bit'}), ['Qwen3.5-9B'])  # 'size' stands


class SetupServingTest(unittest.TestCase):
    """DarkbloomSetup.offered reads what Darkbloom serves from the Optimizer's last reading."""

    class Optimizer:
        def __init__(self, raw):
            import threading

            self.lock = threading.RLock()
            self.raw = raw

    def setup(self, raw, optimizer=True):
        s = ds.DarkbloomSetup(
            None, '/nonexistent', optimizer=self.Optimizer(raw) if optimizer else None,
            catalog=lambda: CATALOG, hardware=lambda: {'chip': 'Apple M4'},
            real_home='/nonexistent',
        )  # fmt: skip
        self.addCleanup(s.close)
        s.facts = {'memoryBytes': 24 * mf.GIB}
        s.remote['catalog'] = CATALOG
        s.local['rows'] = {'gpt-oss-20b': {}}
        return s

    def test_the_model_darkbloom_serves_here_is_offered(self):
        ids = lambda s: [r['id'] for r in s.offered()[0]]  # noqa: E731
        raw = {'advertised_models': ['gpt-oss-20b'], 'warm_models': ['gpt-oss-20b']}
        self.assertEqual(self.setup(raw).serving(), {'gpt-oss-20b'})
        self.assertEqual(ids(self.setup(raw)), ['gpt-oss-20b', 'Qwen3.5-9B'])
        self.assertEqual(self.setup({'warm_models': ['gpt-oss-20b']}).serving(), {'gpt-oss-20b'})
        for odd in ({}, None, {'advertised_models': 'gpt-oss-20b'}):
            self.assertEqual(ids(self.setup(odd)), ['Qwen3.5-9B'])
        self.assertEqual(self.setup(raw, optimizer=False).serving(), set())


if __name__ == '__main__':
    unittest.main()
