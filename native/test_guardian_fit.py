"""Fit advice for cold Macs (Guardian G10): memory verdicts on 24/32/48/64 GB Macs with the real
model sizes, why no model is loaded, the recommendation and its "try it", Darkbloom 0.9.12's own
figures, the readers (vm_stat, ps, daemon-state), and the /api/guardian/fit route."""

import json
import pathlib
import subprocess
import sys
import threading
import types
import unittest
import urllib.error
from datetime import datetime
from unittest.mock import Mock

import guardian_fit as gf
import test_remote
from network_evidence import MIN_PROVIDERS
from optimizer import Optimizer, memory_budget

NOW = datetime(2026, 9, 29, 12, 0).timestamp()
GEMMA = 'gemma-4-26b-qat-4bit'
GPT = 'gpt-oss-20b'
QWEN9 = 'Qwen3.5-9B'
BONSAI = 'ternary-bonsai-2-27b'
VL = 'qwen3.6-35b-a3b-vl-mtp-mxfp8'
NEMOTRON = 'nvidia-nemotron-3.5-lightning'
# `darkbloom models list --json --all` on an M5 Pro 48 (Sep 29): files x 1.2, in GB.
ESTIMATED = {
    QWEN9: 6.802870506048202,
    BONSAI: 9.606195230036974,
    GPT: 13.496213668584824,
    GEMMA: 17.44423647299409,
    NEMOTRON: 20.705607965961097,
    VL: 23.784365545213223,
}
# /v1/models/catalog (Sep 29): size in GB (10^9 bytes) and the catalog's memory minimum.
CATALOG = [
    {'id': GPT, 'size_gb': 12.104215835, 'min_ram_gb': 24, 'active': True},
    {'id': QWEN9, 'size_gb': 6.11395223, 'min_ram_gb': 24, 'active': True},
    {'id': BONSAI, 'size_gb': 8.608670713, 'min_ram_gb': 24, 'active': True},
    {'id': VL, 'size_gb': 21.308856601, 'min_ram_gb': 32, 'active': True},
    {'id': GEMMA, 'size_gb': 15.641239295, 'min_ram_gb': 36, 'active': True},
    {'id': NEMOTRON, 'size_gb': 18.544223673, 'min_ram_gb': 48, 'active': True},
]
MIN_RAM = {c['id']: c['min_ram_gb'] for c in CATALOG}
# What a load needs above Darkbloom's reserve: weights + activation (3.5 gpt-oss, else 5.5) + 1.
NEED = {m: gb + (4.5 if m == GPT else 6.5) for m, gb in ESTIMATED.items()}
CELLS = {24: 'M4|24', 32: 'M2 Pro|32', 48: 'M5 Pro|48', 64: 'M5 Pro|64'}
PS = '\n'.join(
    (
        ' 3900000 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        ' 2100000 /Applications/Google Chrome.app/Contents/Frameworks/Google Chrome Framework.'
        'framework/Versions/153/Helpers/Google Chrome Helper (Renderer).app/Contents/MacOS/'
        'Google Chrome Helper (Renderer)',
        ' 2400000 /Applications/Slack.app/Contents/Frameworks/Slack Helper (Renderer).app/'
        'Contents/MacOS/Slack Helper (Renderer)',
        '14800000 /Users/me/.darkbloom/Darkbloom.app/Contents/MacOS/darkbloom',
        '  600000 /Users/me/Applications/BloomGauge.app/Contents/Resources/python/bin/python3',
        '  900000 /System/Library/PrivateFrameworks/SkyLight.framework/Resources/WindowServer',
        '  800000 /System/Library/Frameworks/WebKit.framework/Versions/A/XPCServices/'
        'com.apple.WebKit.WebContent.xpc/Contents/MacOS/com.apple.WebKit.WebContent',
        '  300000 node',
        '  100000 /System/Applications/Mail.app/Contents/MacOS/Mail',
        'garbage line',
    )
)


def vm_stat(free=271404, active=1228446, inactive=1064025, speculative=44597, wired=237157,
            compressor=237907):  # fmt: skip
    """`vm_stat` output; the defaults are the M5 Pro 48 with gemma loaded (Sep 29 10:20):
    pressure 0.545 by Darkbloom's metric."""
    return (
        'Mach Virtual Memory Statistics: (page size of 16384 bytes)\n'
        'Pages free:                               %d.\n'
        'Pages active:                             %d.\n'
        'Pages inactive:                           %d.\n'
        'Pages speculative:                        %d.\n'
        'Pages throttled:                                   0.\n'
        'Pages wired down:                         %d.\n'
        'Pages purgeable:                              26066.\n'
        '"Translation faults":                 10995977380.\n'
        'Pages occupied by compressor:             %d.\n'
        % (free, active, inactive, speculative, wired, compressor)
    )


VM_STAT = vm_stat()
GEMMA_PAGES = int(16.5 * 1073741824 / 16384)  # gemma's MLX memory on that Mac
VM_STAT_COLD = vm_stat(free=271404 + GEMMA_PAGES, active=1228446 - GEMMA_PAGES)


def rows(total, downloaded=None):
    """Optimizer.candidates rows for downloaded models: available when the catalog's memory
    minimum and the app's own headroom check (estimate + 6 GB <= memory) pass."""
    out = []
    for model, weights in ESTIMATED.items():
        if downloaded is not None and model not in downloaded:
            out.append({'id': model, 'name': model, 'available': False, 'downloaded': False,
                        'memoryGB': None, 'reason': 'Not available in the local CLI model list'})
            continue  # fmt: skip
        ok = MIN_RAM[model] <= total and weights + 6 <= total
        out.append(
            {
                'id': model,
                'name': model,
                'available': ok,
                'downloaded': True,
                'memoryGB': weights,
                'reason': None if ok else 'Exceeds this Mac’s memory eligibility',
                'requiresRuntimeVerification': False,
            }
        )
    return out


def daemon(advertised, warm=(), served=0, started=NOW - 3 * 3600, active=None, **extra):
    state = {
        'version': '0.9.11',
        'written_at': NOW - 1,
        'started_at': started,
        'pid': 4242,
        'advertised_models': list(advertised),
        'warm_models': list(warm),
        'current_model': warm[0] if warm else None,
        'inference_active': False,
        'lifecycle': {'outcome': 'serving', 'remaining': 0},
        'model_switch': {'outcome': 'serving', 'models': [], 'remaining': 0},
        'startup_preload_pending_models': [],
        'trust': {'status': 'online'},
        'stats': {'requests_served': served, 'tokens_generated': served * 100},
        'capacity': {
            'total_memory_gb': 48,
            'gpu_memory_active_gb': sum(ESTIMATED[m] for m in warm) if active is None else active,
            'gpu_memory_cache_gb': 0.0,
        },
        'last_model_load_error': None,
    }
    state.update(extra)
    return state


def mac(total, available, advertised, warm=(), cached=1.0, other=8.0, **kw):
    """advise() inputs for a Mac of `total` GB: `available` GB free + inactive, `other` GB of
    Darkbloom's pressure numerator in use besides the loaded model's weights."""
    raw = kw.pop('raw', None) or daemon(advertised, warm, **kw.pop('state', {}))
    loaded = sum(ESTIMATED[m] for m in warm)
    return {
        'raw': raw,
        'hardware': {
            'chip': 'Apple M5 Pro',
            'memoryTotalGB': total,
            'memoryAvailableGB': available,
            'cachedFilesGB': cached,
            'at': NOW - 1,
        },
        'provider': {'memoryGB': loaded},
        'rows': kw.pop('rows', None) or rows(total, kw.pop('downloaded', None)),
        'local': [],
        'catalog': CATALOG,
        'selected': kw.pop('selected', []),
        'reserve': 4,
        'headroomGB': 1,
        'blocked': kw.pop('blocked', {}),
        'idleMinutes': kw.pop('idleMinutes', 60),
        'keepLoaded': kw.pop('keepLoaded', None),
        'network': kw.pop('network', None),
        'own': kw.pop('own', {}),
        'peers': kw.pop('peers', None),
        'cell': CELLS.get(total),
        'vm': kw.pop('vm', {'usedGB': other + loaded, 'totalGB': total}),
        'users': kw.pop('users', lambda: gf.memory_users(PS)),
        'permission': kw.pop('permission', lambda: 'required'),
        'autopilot': kw.pop('autopilot', False),
    }


def table(cell, models=None, neighbours=None):
    return {'cell': cell, 'hours': 24, 'updatedAt': NOW - 60, 'models': models or {},
            'neighbours': neighbours or {}}  # fmt: skip


def est(usd, low, providers=6, windows=288, source='cell'):
    return {'usd_per_h': usd, 'low': low, 'providers': providers, 'windows': windows,
            'source': source, 'dedicated_only': True, 'hours_seen': 24}  # fmt: skip


def option(view, model):
    return next(o for o in view['models'] if o['model'] == model)


class MemoryTermsTests(unittest.TestCase):
    def test_need_reuses_the_apps_estimate(self):
        for model in (GEMMA, GPT, VL):
            budget = memory_budget({'memoryTotalGB': 48, 'memoryAvailableGB': 30},
                                   {'memoryGB': 0}, model, ESTIMATED[model], 0, 0, 4)  # fmt: skip
            with self.subTest(model):
                self.assertAlmostEqual(gf.estimated_need(model, ESTIMATED[model], 4), NEED[model])
                need = gf.estimated_need(model, ESTIMATED[model], 4)
                self.assertAlmostEqual(budget['requiredGB'] - budget['reserveGB'], need)
        # Darkbloom staff: keep about 23-24 GB free for gemma.
        self.assertAlmostEqual(NEED[GEMMA], 23.94, places=2)

    def test_reserve_ceiling_and_budget_by_memory(self):
        cases = {24: (4, 16), 32: (4, 24), 48: (4.8, 39.2), 64: (6.4, 53.6)}
        for total, (reserve, ceiling) in cases.items():
            with self.subTest(total):
                terms = gf.memory_terms(
                    {**mac(total, total * 0.5, [GPT]), 'rows': {}, 'dark': {}}, NOW
                )
                self.assertAlmostEqual(terms['reserveGB'], reserve)
                self.assertAlmostEqual(terms['ceilingGB'], ceiling)
                # Cold: what's free now (free + inactive) less the reserve.
                self.assertAlmostEqual(terms['budgetGB'], total * 0.5 - reserve)
                self.assertEqual(terms['budgetSource'], 'estimate')

    def test_budget_of_a_warm_mac_counts_the_loaded_model_as_freed(self):
        i = mac(48, 17.4, [GEMMA], [GEMMA])
        i['raw']['capacity'].update(gpu_memory_active_gb=16.5, gpu_memory_cache_gb=3.1)
        terms = gf.memory_terms({**i, 'rows': {}, 'dark': {}}, NOW)
        self.assertAlmostEqual(terms['budgetGB'], 17.4 + 16.5 + 3.1 - 4.8)
        self.assertAlmostEqual(terms['mlxGB'], 19.6)

    def test_stale_readings_give_no_budget(self):
        i = mac(48, 30, [GEMMA])
        i['hardware']['at'] = NOW - gf.HARDWARE_SECONDS - 1
        view = gf.advise(i, NOW)
        self.assertIsNone(view['mac']['budgetGB'])
        self.assertEqual(option(view, GEMMA)['fit'], 'unknown')
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['title']), ('none', 'Waiting for memory readings'))
        self.assertEqual(view['status']['code'], 'unknown')

    def test_base_reward_tiers(self):
        cases = {16: (None, 0.0), 24: (24, 10), 36: (32, 12), 47: (32, 12), 48: (48, 16),
                 64: (64, 18), 96: (96, 22), 128: (128, 26)}  # fmt: skip
        for memory, (tier, month) in cases.items():
            with self.subTest(memory):
                reward = gf.base_reward(memory, NOW)
                self.assertEqual(reward['tierGB'], tier)
                self.assertAlmostEqual(reward['usdPerDay'], round(month / 30, 3))  # September


class CellTests(unittest.TestCase):
    """24/32/48/64 GB Macs with the models the public stats show cold there."""

    def test_24_gb_gpt_oss_never_fits_and_qwen_9b_needs_apps_closed(self):
        view = gf.advise(mac(24, 14, [GPT], state={'served': 0}), NOW)
        self.assertEqual(view['status']['code'], 'too-big')
        self.assertTrue(view['status']['cold'])
        self.assertIn('at most about 16.0 GB', view['status']['detail'])
        self.assertEqual(option(view, GPT)['fit'], 'too-big')
        self.assertNotIn(GEMMA, [o['model'] for o in view['models']])  # catalog: 36 GB minimum
        self.assertEqual(option(view, QWEN9)['fit'], 'needs-memory')  # 13.3 of 10 GB
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model']), ('free-memory', QWEN9))
        self.assertAlmostEqual(rec['freeGB'], NEED[QWEN9] - 10 + gf.SPARE_GB, places=2)
        self.assertIsNone(rec['tryIt'])
        self.assertIn('Google Chrome (5.7 GB)', ' '.join(rec['reasons']))
        self.assertIn('$0.33/day on a 24 GB Mac', rec['reasons'][-1])

    def test_24_gb_with_room_switches_to_qwen_9b(self):
        view = gf.advise(mac(24, 20, [GPT]), NOW)
        self.assertEqual(option(view, QWEN9)['fit'], 'fits')  # 13.3 of 16 GB
        self.assertEqual(option(view, BONSAI)['fit'], 'too-big')  # 16.1 > 16
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model']), ('switch', QWEN9))
        self.assertEqual(
            rec['tryIt'],
            {'model': QWEN9, 'route': '/api/model-control', 'action': 'select',
             'label': 'Try %s' % QWEN9},
        )  # fmt: skip

    def test_24_gb_with_nothing_small_downloaded_suggests_a_download(self):
        view = gf.advise(mac(24, 20, [GPT], downloaded={GPT}), NOW)
        rec = view['recommendation']
        self.assertEqual(rec['kind'], 'none')
        self.assertEqual([d['model'] for d in rec['download']], [QWEN9])  # bonsai: 16.1 > 14
        self.assertIn('Qwen3.5-9B (about 13.3 GB)', ' '.join(rec['reasons']))

    def test_32_gb_vl_mxfp8_is_too_big_and_the_best_paying_fit_is_picked(self):
        network = table('M2 Pro|32', {GPT: est(0.02, 0.011)})
        view = gf.advise(mac(32, 24, [VL], network=network), NOW)
        self.assertEqual(view['status']['code'], 'too-big')
        self.assertIn('%s is too big' % VL, view['status']['title'])
        self.assertEqual(option(view, QWEN9)['fit'], 'fits')
        self.assertEqual(option(view, GPT)['fit'], 'fits')  # 18.0 of 20 GB: exactly 2 spare
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model']), ('switch', GPT))
        self.assertIn('M2 Pro 32 GB Macs serving it alone earn about $0.020/h', rec['reasons'][1])

    def test_48_gb_vl_mxfp8_needs_apps_closed_and_names_them(self):
        view = gf.advise(mac(48, 30, [VL]), NOW)
        status = view['status']
        self.assertEqual(status['code'], 'needs-memory')
        self.assertEqual(status['model'], VL)
        self.assertAlmostEqual(status['shortGB'], NEED[VL] - (30 - 4.8), places=2)
        self.assertEqual(
            status['memoryUsers'][:2],
            [{'name': 'Google Chrome', 'gb': 5.7}, {'name': 'Slack', 'gb': 2.3}],
        )
        self.assertIn('Quit some of them', status['detail'])
        self.assertEqual(option(view, GEMMA)['fit'], 'tight')  # 23.9 of 25.2 GB
        self.assertEqual(option(view, GPT)['fit'], 'fits')
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model']), ('switch', GPT))
        self.assertEqual(rec['alternative']['model'], VL)
        self.assertAlmostEqual(
            rec['alternative']['freeGB'], status['shortGB'] + gf.SPARE_GB, places=1
        )

    def test_48_gb_vl_blocked_by_file_cache_uses_the_purge_path(self):
        for permission, words in (('ready', 'Cache cleanup is on'), ('required', 'Turn on Optional cache cleanup')):
            with self.subTest(permission):
                calls = []
                view = gf.advise(
                    mac(48, 30, [VL], cached=12,
                        permission=lambda p=permission: calls.append(p) or p),
                    NOW,
                )  # fmt: skip
                status = view['status']
                self.assertEqual(status['code'], 'file-cache')
                # B38: the manager's credit, 80% of the 12 GB, covers the 5.1 GB short + 1 GB.
                self.assertEqual(status['fileCache'],
                                 {'gb': 12.0, 'creditGB': 9.6, 'cleanup': permission})  # fmt: skip
                self.assertEqual(view['mac']['fileCacheCreditGB'], 9.6)
                self.assertIn('macOS holds 12.0 GB of file cache; clearing it frees about 9.6 GB '
                              'for a model, enough for %s.' % VL, status['detail'])  # fmt: skip
                self.assertIn(words, status['detail'])
                self.assertEqual(calls, [permission])

    def test_file_cache_counts_the_managers_credit_not_the_whole_cache(self):
        """B38: G10 counts the credit the manager counts (cache_recovery.file_cache_credit: 80%
        of the cache on a reading at most 15 s old; credit_fits: short without it, enough with
        the manager's 1 GB headroom, pressure after the load <= 0.75), never the whole cache."""
        # Sep 30 16:29, qwen3.6 on the M5 Pro 48: 34.26 GB free after unloading, 35.08 needed,
        # 9.8 GB of cache -> 7.84 GB of credit, pressure 0.64 after the load: fits after clearing.
        view = gf.advise(mac(48, 34.26, [VL], cached=9.8), NOW)
        status = view['status']
        self.assertEqual(status['code'], 'file-cache')
        self.assertAlmostEqual(status['shortGB'], NEED[VL] + 4.8 - 34.26, places=2)  # 0.82
        self.assertEqual(status['fileCache']['creditGB'], 7.8)
        self.assertIn('clearing it frees about 7.8 GB', status['detail'])
        cases = {
            # 6 GB of cache covered the 5.1 GB shortfall in full; 80% (4.8) doesn't cover it + 1.
            'credit short': mac(48, 30, [VL], cached=6),
            # Enough credit, but Darkbloom's pressure after the load: 1 - (31 + 5.2 - 24.8) / 48.
            'pressure': mac(48, 31, [VL], cached=6.5),
            # A reading older than CREDIT_FRESH_SECONDS earns no credit.
            'stale': mac(48, 30, [VL], cached=12),
            # The manager's own credit (here 0: a cleanup for it didn't free enough) wins.
            'held': {**mac(48, 30, [VL], cached=12), 'cacheCredit': lambda model: 0},
        }
        cases['stale']['hardware']['at'] = NOW - 20
        for name, i in cases.items():
            with self.subTest(name):
                status = gf.advise(i, NOW)['status']
                self.assertEqual(status['code'], 'needs-memory')
                self.assertIsNone(status['fileCache'])
        seen = []
        i = {**mac(48, 30, [VL], cached=1.0), 'cacheCredit': lambda m: seen.append(m) or 9.6}
        status = gf.advise(i, NOW)['status']
        self.assertEqual((status['code'], status['fileCache']['creditGB']), ('file-cache', 9.6))
        self.assertEqual(seen, [VL])

    def test_file_cache_without_b38s_cache_recovery_counts_no_credit(self):
        original = gf.file_cache_credit, gf.credit_fits
        self.addCleanup(lambda: setattr(gf, 'file_cache_credit', original[0])
                        or setattr(gf, 'credit_fits', original[1]))  # fmt: skip
        gf.file_cache_credit = gf.credit_fits = None
        view = gf.advise(mac(48, 30, [VL], cached=12), NOW)
        self.assertEqual(view['status']['code'], 'needs-memory')
        self.assertIsNone(view['mac']['fileCacheCreditGB'])

    def test_48_gb_gemma_idle_unloaded_points_to_keep_my_model_loaded(self):
        keep = {'enabled': False, 'state': 'off', 'canChange': True,
                'policy': {'minutes': 60, 'chosen': False}}  # fmt: skip
        for view_keep, words in ((keep, 'Turn on Keep my model loaded'),
                                 (None, 'idle setting to always ready')):  # fmt: skip
            with self.subTest(guardian_idle=view_keep is not None):
                view = gf.advise(
                    mac(48, 30, [GEMMA], state={'served': 12}, keepLoaded=view_keep), NOW
                )
                status = view['status']
                self.assertEqual(status['code'], 'idle-unloaded')
                self.assertIn('after 1 hour without requests', status['detail'])
                self.assertIn(words, status['detail'])
                self.assertEqual(status['keepLoaded']['available'], view_keep is not None)
                action = status['keepLoaded']['action']
                self.assertEqual(
                    action,
                    {'route': '/api/optimizer/control', 'action': 'keep-loaded', 'enabled': True}
                    if view_keep
                    else None,
                )
                rec = view['recommendation']
                self.assertEqual((rec['kind'], rec['model']), ('keep', GEMMA))  # tight, but kept
                self.assertIn(words, ' '.join(rec['reasons']))

    def test_64_gb_vl_mxfp8_fits_but_nothing_loaded_it(self):
        view = gf.advise(mac(64, 40, [VL], state={'started': NOW - 600}), NOW)
        self.assertEqual(option(view, VL)['fit'], 'fits')  # 30.3 of 33.6 GB
        status = view['status']
        self.assertEqual(status['code'], 'not-loaded')
        self.assertIn('Restarting Darkbloom loads it', status['detail'])
        self.assertEqual((view['recommendation']['kind'], view['recommendation']['model']),
                         ('keep', VL))  # fmt: skip

    def test_a_long_session_without_requests_counts_as_an_idle_unload(self):
        view = gf.advise(mac(64, 40, [VL], state={'started': NOW - 61 * 60}), NOW)
        self.assertEqual(view['status']['code'], 'idle-unloaded')
        kept = gf.advise(mac(64, 40, [VL], state={'served': 3}, idleMinutes=0), NOW)
        self.assertEqual(kept['status']['code'], 'not-loaded')  # Always ready: not idleness


class DarkbloomFiguresTests(unittest.TestCase):
    def test_0912_load_readiness_replaces_the_estimate(self):
        # The #1206 PR's example: 14.3 GB usable under the live gate on a 48 GB Mac; the app's
        # own reading (19 GB free and inactive, less the 4.8 GB reserve: 14.2) agrees.
        i = mac(48, 19, [VL])
        i['raw']['version'] = '0.9.12'
        i['raw']['capacity'].update(
            load_usable_gb=14.3, load_headroom_gb=6.9, free_for_load_gb=20.0
        )
        view = gf.advise(i, NOW)
        self.assertTrue(view['mac']['loadReadiness'])
        self.assertEqual(
            (view['mac']['budgetGB'], view['mac']['budgetSource']), (14.3, 'darkbloom')
        )
        status = view['status']
        self.assertEqual((status['code'], status['needSource']), ('needs-memory', 'darkbloom'))
        self.assertAlmostEqual(status['needGB'], ESTIMATED[VL] + 6.9, places=2)
        # Other models keep the app's own headroom: Darkbloom's is the serving set's.
        self.assertEqual(option(view, GPT)['needSource'], 'estimate')

    def test_0912_figures_that_agree_with_the_estimate_offer_a_model_to_try(self):
        i = mac(48, 30, [VL])  # the app's estimate: 30 - 4.8 = 25.2 GB for a model
        i['raw']['capacity'].update(load_usable_gb=24.0, load_headroom_gb=6.9)
        view = gf.advise(i, NOW)
        self.assertEqual(
            (view['mac']['budgetGB'], view['mac']['budgetSource']), (24.0, 'darkbloom')
        )
        self.assertEqual(option(view, VL)['fit'], 'needs-memory')  # 30.7 of 24 GB
        self.assertEqual(option(view, GPT)['fit'], 'fits')  # 18.0 of 24 GB
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model']), ('switch', GPT))
        self.assertEqual(rec['tryIt']['model'], GPT)
        self.assertEqual(rec['alternative']['kind'], 'free-memory')
        self.assertIs(rec['uncertain'], False)

    def test_0912_figures_that_disagree_offer_nothing_to_try(self):
        """Review W2-B S3: Darkbloom's budget (cold or warm) or its headroom more than 3 GB from
        the app's own estimate. No fit is judged and nothing is recommended."""
        cases = (
            # Cold: Darkbloom's usable 14.3 GB against the app's 30 - 4.8 = 25.2 GB.
            ('budget', VL, [], {'load_usable_gb': 14.3, 'load_headroom_gb': 6.9}),
            # A headroom of 0.5 GB against activation + KV, 6.5 GB.
            ('headroom', VL, [], {'load_usable_gb': 24.0, 'load_headroom_gb': 0.5}),
            # Warm and idle: 30 + 6.5 GB against the app's min(48, 30 + 17.4) - 4.8 = 42.6 GB.
            ('eviction-aware', GEMMA, [GEMMA], {'free_for_load_gb': 30.0,
                                                'load_headroom_gb': 6.5}),
        )  # fmt: skip
        for name, model, warm, figures in cases:
            with self.subTest(name):
                i = mac(48, 30, [model], warm)
                i['raw']['capacity'].update(figures)
                view = gf.advise(i, NOW)
                self.assertTrue(view['mac']['loadReadiness'])
                self.assertEqual((view['mac']['budgetGB'], view['mac']['budgetSource']),
                                 (None, None))  # fmt: skip
                self.assertEqual({o['fit'] for o in view['models']}, {'unknown'})  # never "fits"
                self.assertEqual(
                    option(view, GPT)['fitReason'],
                    'Darkbloom’s memory figures and BloomGauge’s estimate don’t agree yet, so '
                    'BloomGauge can’t tell if it fits.',
                )
                rec = view['recommendation']
                self.assertEqual(
                    (rec['kind'], rec['model'], rec['tryIt'], rec['alternative'], rec['freeGB']),
                    ('none', None, None, None, None),
                )
                self.assertIs(rec['uncertain'], True)  # what the screen keys "Check memory" on
                self.assertEqual(rec['download'], [])
                self.assertEqual(rec['title'], 'Check memory before switching')
                self.assertEqual(
                    rec['reasons'][0],
                    'Darkbloom’s memory figures and BloomGauge’s estimate don’t agree yet, so '
                    'BloomGauge won’t suggest a model to try.',
                )
                status = view['status']
                if warm:
                    self.assertEqual(status['code'], 'warm')  # loaded: still said as it is
                    continue
                self.assertEqual((status['code'], status['cold']), ('unknown', True))
                self.assertEqual(status['needSource'], 'estimate')  # never the disputed figure
                self.assertAlmostEqual(status['needGB'], NEED[VL], places=2)
                self.assertEqual(
                    status['detail'],
                    'Darkbloom’s memory figures and BloomGauge’s estimate don’t agree yet, so '
                    'BloomGauge can’t tell whether %s fits.' % VL,
                )

    def test_a_disputed_budget_still_says_what_is_too_big(self):
        i = mac(32, 24, [VL])  # the app's estimate: 24 - 4 = 20 GB; the ceiling 24 GB
        i['raw']['capacity'].update(total_memory_gb=32, load_usable_gb=12.0)
        view = gf.advise(i, NOW)
        self.assertEqual(view['status']['code'], 'too-big')  # 30.3 GB > 24: no budget needed
        self.assertEqual(option(view, GPT)['fit'], 'unknown')
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['tryIt'], rec['uncertain']), ('none', None, True))

    def test_darkbloom_s_budget_is_capped_at_what_the_mac_holds(self):
        # Warm and idle: free_for_load + headroom above memory - reserve (48 - 4.8) counts
        # something twice; capped there, it agrees with the app's 42.6 GB.
        i = mac(48, 30, [GEMMA], [GEMMA])
        i['raw']['capacity'].update(free_for_load_gb=40.0, load_headroom_gb=6.5)
        view = gf.advise(i, NOW)
        self.assertEqual(
            (view['mac']['budgetGB'], view['mac']['budgetSource']), (43.2, 'darkbloom')
        )
        # Cold: never more than memory - reserve - the MLX memory in use (a load evicts nothing).
        i = mac(48, 42, [VL])
        i['raw']['capacity'].update(
            load_usable_gb=42.0, gpu_memory_active_gb=0.3, gpu_memory_cache_gb=3.0
        )
        terms = gf.memory_terms(
            {**i, 'rows': {}, 'dark': gf.darkbloom_figures(i['raw'], NOW)}, NOW
        )
        self.assertAlmostEqual(terms['darkbloomGB'], 48 - 0.3 - 4.8)
        self.assertAlmostEqual(terms['estimateGB'], 42 + 0.3 + 3.0 - 4.8)
        self.assertEqual((terms['budgetSource'], terms['disputed']), ('darkbloom', False))
        self.assertAlmostEqual(terms['budgetGB'], 48 - 0.3 - 4.8)

    def test_0912_figures_without_a_fresh_estimate_give_no_budget(self):
        i = mac(48, 19, [VL])
        i['raw']['capacity'].update(load_usable_gb=14.3, load_headroom_gb=6.9)
        i['hardware']['at'] = NOW - gf.HARDWARE_SECONDS - 1  # nothing to check them against
        view = gf.advise(i, NOW)
        self.assertEqual(view['mac']['budgetGB'], None)
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['title']), ('none', 'Waiting for memory readings'))
        self.assertIs(rec['uncertain'], False)  # nothing disagrees: it waits for readings

    def test_a_refusal_in_this_session_stands_when_the_figures_disagree(self):
        message = (
            'Insufficient memory (14.3 GB free, need 24.7 GB) to load without evicting resident '
            'models'
        )
        i = mac(48, 30, [VL], state={'last_model_load_error': {'model': VL, 'message': message,
                                                               'at': NOW - 300}})  # fmt: skip
        i['raw']['capacity'].update(load_usable_gb=14.3, load_headroom_gb=6.9)  # 14.3 vs 25.2
        view = gf.advise(i, NOW)
        status = view['status']
        self.assertEqual((status['code'], status['needGB'], status['needSource']),
                         ('needs-memory', 24.7, 'darkbloom'))  # fmt: skip
        self.assertTrue(
            status['detail'].startswith(
                'Darkbloom couldn’t load it: it needs about 24.7 GB and had 14.3 GB free.'
            ),
            status['detail'],
        )
        self.assertEqual(status['loadError']['message'], message)
        self.assertEqual(option(view, VL)['fit'], 'unknown')
        rec = view['recommendation']
        self.assertEqual(
            (rec['kind'], rec['tryIt'], rec['alternative'], rec['uncertain']),
            ('none', None, None, True),
        )

    def test_only_disagreeing_figures_make_the_advice_uncertain(self):
        """'uncertain' is in every recommendation, and True only while Darkbloom's figures and
        the app's estimate disagree: the older 'none' cases (nothing downloaded fits, waiting for
        readings, nothing to serve) keep "Pick a model that fits" on the screen."""
        stale = mac(48, 30, [GEMMA])
        stale['hardware']['at'] = NOW - gf.HARDWARE_SECONDS - 1
        views = {
            'nothing downloaded fits': gf.advise(mac(24, 20, [GPT], downloaded={GPT}), NOW),
            'waiting for readings': gf.advise(stale, NOW),
            'switch': gf.advise(mac(24, 20, [GPT]), NOW),
            'free memory': gf.advise(mac(24, 14, [GPT], state={'served': 0}), NOW),
            'keep': gf.advise(mac(48, 17, [GEMMA], [GEMMA], other=9.0), NOW),
            'keep a pair': gf.advise(mac(64, 20, [GPT, QWEN9], [GPT, QWEN9]), NOW),
            'not running': gf.advise(mac(48, 30, [GEMMA], state={'written_at': NOW - 600}), NOW),
        }
        kinds = {name: view['recommendation']['kind'] for name, view in views.items()}
        self.assertEqual(
            kinds,
            {'nothing downloaded fits': 'none', 'waiting for readings': 'none', 'switch': 'switch',
             'free memory': 'free-memory', 'keep': 'keep', 'keep a pair': 'keep',
             'not running': 'keep'},
        )  # fmt: skip
        for name, view in views.items():
            with self.subTest(name):
                self.assertIs(view['recommendation']['uncertain'], False)

    def test_camel_case_and_stale_figures(self):
        raw = {'written_at': NOW - 1, 'capacity': {'loadUsableGb': 10.0, 'loadHeadroomGb': 6.5}}
        self.assertEqual(gf.darkbloom_figures(raw, NOW)['usableGB'], 10.0)
        raw['written_at'] = NOW - 60
        figures = gf.darkbloom_figures(raw, NOW)
        self.assertTrue(figures['present'])
        self.assertIsNone(figures['usableGB'])
        older = {'written_at': NOW - 1, 'capacity': {'total_memory_gb': 48}}  # 0.9.11
        self.assertFalse(gf.darkbloom_figures(older, NOW)['present'])

    def test_warm_mac_uses_darkbloom_s_figures_only_while_idle(self):
        i = mac(48, 17, [GEMMA], [GEMMA])
        i['raw']['capacity'].update(
            load_usable_gb=12.0, load_headroom_gb=6.5, free_for_load_gb=22.0
        )
        # usable + the MLX memory the switch frees (gemma's 17.44 GB active)
        self.assertEqual(gf.advise(i, NOW)['mac']['budgetGB'], 29.44)
        i['raw']['inference_active'] = True  # work in flight: the estimate
        self.assertEqual(gf.advise(i, NOW)['mac']['budgetSource'], 'estimate')

    def test_0912_and_0914_shapes_busy_quiet_and_unloaded(self):
        """Darkbloom 0.9.12 and 0.9.14 write the same figures (ProviderLoop+Capacity.swift is
        unchanged between the tags). On a loaded Mac free_for_load_gb credits the loaded model
        only when its capacity snapshot had no work in flight and no retained MTP targets, so it
        is 0 while busy and can be 0 while quiet (an MTP model's staging targets, or a snapshot
        from the last request). M5 Pro 48 with gemma loaded: 10 GB free + inactive, gemma's
        17.44 GB of MLX memory, reserve 4.8, headroom 6.5; the app's estimate 22.64 GB."""
        active = ESTIMATED[GEMMA]
        estimate = 10 + active - 4.8
        usable = 10 - 4.8  # min(48 - active, 10) - reserve: no eviction
        credited = 10 + active - 4.8 - 6.5  # reclaim credited: the largest weights after eviction
        cases = (
            # name, warm, state, capacity, (source, budget)
            ('busy', [GEMMA], {'inference_active': True},
             {'load_usable_gb': usable, 'free_for_load_gb': 0.0}, ('estimate', estimate)),
            ('busy, work pending', [GEMMA], {'request_work_pending': True},
             {'load_usable_gb': usable, 'free_for_load_gb': 0.0}, ('estimate', estimate)),
            ('quiet, loaded, credited', [GEMMA], {},
             {'load_usable_gb': usable, 'free_for_load_gb': credited}, ('darkbloom', estimate)),
            # Before Sep 30 G10 read 0 + 6.5 GB here, disputed every quiet minute and held the
            # manager's file-cache credit (Optimizer.memory_disputed).
            ('quiet, loaded, not credited', [GEMMA], {'load_transition_active': True},
             {'load_usable_gb': usable, 'free_for_load_gb': 0.0}, ('darkbloom', estimate)),
            ('quiet, loaded, usable clamped', [GEMMA], {},
             {'load_usable_gb': 0.0, 'free_for_load_gb': credited}, ('darkbloom', estimate)),
            ('quiet, loaded, both clamped', [GEMMA], {},
             {'load_usable_gb': 0.0, 'free_for_load_gb': 0.0}, ('estimate', estimate)),
        )  # fmt: skip
        for version in ('0.9.12', '0.9.14'):
            for name, warm, state, capacity, (source, budget) in cases:
                with self.subTest(version=version, case=name):
                    i = mac(48, 10, [GEMMA], warm)
                    i['raw'].update({'version': version, 'request_work_pending': False, **state})
                    i['raw']['capacity'].update(load_headroom_gb=6.5, **capacity)
                    view = gf.advise(i, NOW)
                    self.assertEqual(view['mac']['darkbloomVersion'], version)
                    self.assertEqual(view['mac']['budgetSource'], source)
                    self.assertAlmostEqual(view['mac']['budgetGB'], budget, places=2)
                    self.assertIs(view['recommendation']['uncertain'], False)
                    terms = gf.memory_terms(
                        {**i, 'rows': {}, 'dark': gf.darkbloom_figures(i['raw'], NOW)}, NOW
                    )
                    self.assertFalse(terms['disputed'])
                    # B38 withholds the file-cache credit on this (Optimizer.memory_disputed).
                    o = types.SimpleNamespace(config_reserve=lambda: 4)
                    live = {'hardware': i['hardware'], 'provider': i['provider']}
                    self.assertFalse(Optimizer.memory_disputed(o, i['raw'], live, i['rows'], NOW))
            with self.subTest(version=version, case='unloaded'):
                # Cold, 0.3 GB of MLX in use: usable + MLX cache, as before.
                i = mac(48, 30, [GEMMA], state={'active': 0.3})
                i['raw']['version'] = version
                i['raw']['capacity'].update(
                    load_usable_gb=25.2, load_headroom_gb=6.5, gpu_memory_cache_gb=0.5,
                    free_for_load_gb=min(48, 30 + 0.8) - 4.8 - 6.5,
                )  # fmt: skip
                terms = gf.memory_terms(
                    {**i, 'rows': {}, 'dark': gf.darkbloom_figures(i['raw'], NOW)}, NOW
                )
                self.assertEqual((terms['budgetSource'], terms['disputed']), ('darkbloom', False))
                self.assertAlmostEqual(terms['budgetGB'], 25.7)
            with self.subTest(version=version, case='a real disagreement still disputes'):
                i = mac(48, 10, [GEMMA], [GEMMA])
                i['raw']['version'] = version
                i['raw']['capacity'].update(load_usable_gb=12.0, load_headroom_gb=6.5,
                                            free_for_load_gb=0.0)  # 29.44 vs 22.64  # fmt: skip
                view = gf.advise(i, NOW)
                self.assertEqual(view['mac']['budgetSource'], None)
                self.assertIs(view['recommendation']['uncertain'], True)

    def test_insufficient_memory_error_gives_darkbloom_numbers(self):
        message = (
            'Insufficient memory (14.3 GB free, need 24.7 GB) to load without evicting resident '
            'models'
        )
        i = mac(48, 30, [VL], state={'last_model_load_error': {'model': VL, 'message': message,
                                                               'at': NOW - 300}})  # fmt: skip
        error = gf.load_error(i['raw'], [VL])
        self.assertEqual((error['memory'], error['freeGB'], error['needGB']), (True, 14.3, 24.7))
        view = gf.advise(i, NOW)
        status = view['status']
        self.assertEqual((status['needGB'], status['needSource']), (24.7, 'darkbloom'))
        self.assertEqual(status['loadError']['message'], message)
        # 25.2 GB is free now: it would fit, but a refused load isn't retried by itself.
        self.assertEqual(status['code'], 'not-loaded')
        self.assertIn('refused to load it', status['detail'])
        self.assertIn('Restarting Darkbloom loads it', status['detail'])
        i['hardware']['memoryAvailableGB'] = 20  # still short: the refusal stands
        self.assertEqual(gf.advise(i, NOW)['status']['code'], 'needs-memory')
        # A refusal from an earlier provider session is history, not this session's reason.
        i['raw']['last_model_load_error']['at'] = i['raw']['started_at'] - 1
        self.assertIsNone(gf.load_error(i['raw'], [VL]))

    def test_other_load_errors_are_reported_as_they_are(self):
        slot = {'model': GEMMA, 'load_error': 'weight hash mismatch'}
        view = gf.advise(mac(48, 30, [GEMMA], state={'slots': [slot]}), NOW)
        self.assertEqual(view['status']['code'], 'load-failed')
        self.assertIn('weight hash mismatch', view['status']['detail'])


class StateTests(unittest.TestCase):
    def test_warm_mac_reports_pressure(self):
        view = gf.advise(mac(48, 17, [GEMMA], [GEMMA], other=9.0), NOW)
        status = view['status']
        self.assertEqual((status['code'], status['cold']), ('warm', False))
        self.assertIn('memory pressure is 0.55', status['detail'])
        self.assertEqual(view['mac']['pressure'], 0.55)
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model']), ('keep', GEMMA))
        self.assertIn(
            'Loaded; it would load again with room to spare', option(view, GEMMA)['fitReason']
        )
        # Loaded, but other apps have grown into the memory it would need to load again: it
        # stays (it earns now), with the warning and a model that fits as the alternative.
        view = gf.advise(mac(48, 3, [GEMMA], [GEMMA], other=10.0), NOW)
        self.assertEqual(view['status']['code'], 'warm')
        self.assertIn('Loaded, but it couldn’t load again now', view['status']['detail'])
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model'], rec['tryIt']), ('keep', GEMMA, None))
        self.assertIn('so it can load again after Darkbloom restarts', ' '.join(rec['reasons']))
        self.assertEqual(rec['alternative']['kind'], 'switch')
        self.assertEqual(rec['alternative']['tryIt']['model'], rec['alternative']['model'])
        self.assertEqual(option(view, rec['alternative']['model'])['fit'], 'fits')

    def test_darkbloom_s_own_pressure_reading_wins(self):
        """When daemon-state reports Darkbloom's memory pressure, that is the number (the one its
        reward check and the verdict use); vm_stat stands in only without it."""
        i = mac(48, 17, [GEMMA], [GEMMA], other=9.0)
        i['raw']['system'] = {'memory_pressure': 0.83}
        view = gf.advise(i, NOW)
        self.assertEqual(view['mac']['pressure'], 0.83)
        self.assertEqual(view['status']['code'], 'warm-pressure')
        i['raw']['system'] = {'memory_pressure': 'n/a'}
        self.assertEqual(gf.advise(i, NOW)['mac']['pressure'], 0.55)

    def test_a_pair_over_the_pressure_limit_gets_a_single_model(self):
        view = gf.advise(mac(48, 5, [GPT, QWEN9], [GPT, QWEN9], other=20.0), NOW)
        self.assertEqual(view['status']['code'], 'warm-pressure')
        rec = view['recommendation']
        self.assertEqual(rec['kind'], 'switch')
        self.assertIn(rec['model'], (GPT, QWEN9, BONSAI))

    def test_warm_mac_over_the_pressure_limit(self):
        view = gf.advise(mac(48, 5, [GEMMA], [GEMMA], other=22.0), NOW)
        status = view['status']
        self.assertEqual(status['code'], 'warm-pressure')
        self.assertIn('only below 0.8', status['detail'])
        self.assertAlmostEqual(status['freeGB'], (22 + ESTIMATED[GEMMA]) - 0.75 * 48, places=2)
        self.assertEqual(status['memoryUsers'][0]['name'], 'Google Chrome')
        self.assertEqual(option(view, GEMMA)['fit'], 'needs-memory')
        # A smaller model that keeps pressure at or under 0.75 is the suggestion.
        rec = view['recommendation']
        self.assertEqual(rec['kind'], 'switch')
        self.assertLessEqual(option(view, rec['model'])['pressureAfter'], gf.PRESSURE_TARGET)

    def test_gemma_next_to_another_model_is_served_alone(self):
        own = {GEMMA: {'usdPerHour': 0.1, 'low': 0.08, 'days': 10, 'hours': 100}}
        view = gf.advise(mac(64, 30, [GEMMA, GPT], [GEMMA], own=own), NOW)
        self.assertEqual(view['status']['code'], 'gemma-mixed')
        self.assertIn('next to GPT-OSS 20B', view['status']['detail'])  # display names (beta 57)
        self.assertEqual(view['status']['title'], 'Gemma may earn less next to another model')
        self.assertIn('has earned about half as much as when it’s served alone', view['status']['detail'])
        self.assertNotIn('base reward', view['status']['detail'])
        self.assertNotIn('Serve it alone', view['status']['detail'])
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model'], rec['title']),
                         ('switch', GEMMA, 'Serve %s alone' % GEMMA))  # fmt: skip
        self.assertEqual(rec['tryIt']['model'], GEMMA)  # one model: never a pair

    def test_several_models_loaded_warn_only_when_memory_gets_tight(self):
        # Oct 1 (BK Main): memory only, never a claim that a model gets no work.
        three = mac(128, 60, [GPT, QWEN9, BONSAI], [GPT, QWEN9, BONSAI])
        three['raw']['system'] = {'memory_pressure': 0.5}
        self.assertEqual(gf.advise(three, NOW)['status']['code'], 'warm')
        three['raw']['system'] = {'memory_pressure': 0.72}
        view = gf.advise(three, NOW)
        status = view['status']
        self.assertEqual(
            (status['code'], status['title'], status['detail']),
            ('multi-model', 'Several models are loaded at once',
             'Several models are loaded at once. If memory gets tight, Darkbloom stops paying '
             'the base reward.'),
        )  # fmt: skip
        rec = view['recommendation']
        self.assertEqual(rec['kind'], 'switch')
        self.assertIn(rec['model'], (GPT, QWEN9, BONSAI))
        self.assertEqual(rec['title'], 'Serve %s alone' % rec['model'])
        self.assertEqual(rec['tryIt']['model'], rec['model'])
        pair = mac(64, 20, [GPT, QWEN9], [GPT, QWEN9])
        pair['raw']['system'] = {'memory_pressure': 0.69}
        self.assertEqual(gf.advise(pair, NOW)['status']['code'], 'warm')
        pair['raw']['system'] = {'memory_pressure': 0.7}
        self.assertEqual(gf.advise(pair, NOW)['status']['code'], 'multi-model')
        # One of them loaded: not "loaded at once".
        one = mac(64, 20, [GPT, QWEN9], [GPT])
        one['raw']['system'] = {'memory_pressure': 0.75}
        self.assertNotEqual(gf.advise(one, NOW)['status']['code'], 'multi-model')
        # Over the limit, pressure comes first; gemma next to others keeps its own check.
        pair['raw']['system'] = {'memory_pressure': 0.83}
        self.assertEqual(gf.advise(pair, NOW)['status']['code'], 'warm-pressure')
        mixed = mac(128, 60, [GEMMA, GPT, QWEN9], [GEMMA, GPT, QWEN9])
        mixed['raw']['system'] = {'memory_pressure': 0.75}
        self.assertEqual(gf.advise(mixed, NOW)['status']['code'], 'gemma-mixed')

    def test_a_loaded_pair_without_gemma_is_kept(self):
        view = gf.advise(mac(64, 20, [GPT, QWEN9], [GPT, QWEN9]), NOW)
        self.assertEqual(view['status']['code'], 'warm')
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model'], rec['tryIt']), ('keep', None, None))
        self.assertTrue(all('+' not in (o['model']) for o in view['models']))

    def test_not_running_drained_and_loading(self):
        stale = mac(48, 30, [GEMMA], state={'written_at': NOW - 600})
        self.assertEqual(gf.advise(stale, NOW)['status']['code'], 'not-running')
        drained = mac(48, 30, [GEMMA], state={'lifecycle': {'outcome': 'drained', 'remaining': 0}})
        self.assertEqual(gf.advise(drained, NOW)['status']['code'], 'drained')
        loading = mac(48, 30, [GEMMA], state={'startup_preload_pending_models': [GEMMA]})
        self.assertEqual(gf.advise(loading, NOW)['status']['code'], 'busy')
        moving = mac(48, 30, [GEMMA], state={'active': 6.0})  # MLX filling: a load under way
        self.assertEqual(gf.advise(moving, NOW)['status']['code'], 'busy')
        # Stopped, it still says what would fit.
        self.assertEqual(gf.advise(stale, NOW)['recommendation']['kind'], 'keep')


class RecommendationTests(unittest.TestCase):
    def test_own_history_then_cell_then_neighbour(self):
        network = table(
            'M5 Pro|64', {GPT: est(0.03, 0.015)}, {QWEN9: est(0.2, 0.1, source='neighbour')}
        )
        own = {BONSAI: {'usdPerHour': 0.05, 'low': 0.02, 'days': 4, 'hours': 30}}
        view = gf.advise(mac(64, 40, [VL], state={'written_at': NOW - 600}, network=network,
                             own=own), NOW)  # fmt: skip
        evidence = {o['model']: o['evidence']['source'] for o in view['models']}
        self.assertEqual(evidence[BONSAI], 'own')
        self.assertEqual(evidence[GPT], 'cell')
        self.assertEqual(evidence[QWEN9], 'neighbour')
        self.assertEqual(evidence[GEMMA], 'none')
        fits = [o['model'] for o in view['models'] if o['fit'] == 'fits']
        # Own and cell bounds rank together (bonsai 0.02 > gpt-oss 0.015); a neighbour hint
        # never outranks them, whatever its figure.
        self.assertEqual(fits[:3], [BONSAI, GPT, QWEN9])

    def test_cell_evidence_needs_enough_macs_and_windows(self):
        for name, e in (('providers', est(0.05, 0.02, providers=MIN_PROVIDERS - 1)),
                        ('windows', est(0.05, 0.02, windows=gf.CELL_MIN_WINDOWS - 1))):  # fmt: skip
            with self.subTest(name):
                got = gf.evidence_of(GPT, {}, table('M5 Pro|48', {GPT: e}), 'M5 Pro|48')
                self.assertEqual(got['source'], 'none')
        mixed = dict(est(0.05, 0.02), dedicated_only=False)
        self.assertEqual(gf.evidence_of(GPT, {}, table('M5 Pro|48', {GPT: mixed}), '')['source'],
                         'none')  # fmt: skip

    def test_serving_model_is_kept_unless_clearly_beaten(self):
        own = {GPT: {'usdPerHour': 0.03, 'low': 0.02, 'days': 5, 'hours': 40}}
        network = table('M5 Pro|64', {QWEN9: est(0.05, 0.025)})
        view = gf.advise(mac(64, 40, [GPT], [GPT], own=own, network=network), NOW)
        self.assertEqual(view['models'][0]['model'], QWEN9)  # the better bound...
        self.assertEqual(view['recommendation']['kind'], 'keep')  # ...but not above 0.03
        network = table('M5 Pro|64', {QWEN9: est(0.08, 0.04)})
        view = gf.advise(mac(64, 40, [GPT], [GPT], own=own, network=network), NOW)
        rec = view['recommendation']
        self.assertEqual((rec['kind'], rec['model']), ('switch', QWEN9))

    def test_blocked_and_disallowed_models_are_skipped(self):
        network = table(
            'M5 Pro|64', {QWEN9: est(0.08, 0.04), GPT: est(0.05, 0.03), VL: est(0.01, 0.004)}
        )
        blocked = {QWEN9: NOW + 3600}
        view = gf.advise(mac(64, 40, [VL], state={'written_at': NOW - 600}, network=network,
                             blocked=blocked), NOW)  # fmt: skip
        self.assertTrue(option(view, QWEN9)['blocked'])
        self.assertEqual(view['recommendation']['model'], GPT)
        view = gf.advise(mac(64, 40, [VL], state={'written_at': NOW - 600}, network=network,
                             selected=[GEMMA, VL]), NOW)  # fmt: skip
        self.assertEqual({o['model'] for o in view['models']}, {GEMMA, VL})

    def test_autopilot_gets_advice_without_a_switch(self):
        view = gf.advise(mac(32, 24, [VL], autopilot=True), NOW)
        rec = view['recommendation']
        self.assertEqual(rec['kind'], 'switch')
        self.assertIsNone(rec['tryIt'])
        self.assertIn('Autopilot', ' '.join(rec['reasons']))
        self.assertTrue(gf.autopilot({'autopilot': {'enabled': True}}))
        self.assertTrue(gf.autopilot({'autopilot_phase': 'steady'}))
        self.assertFalse(gf.autopilot({'autopilot_phase': 'off'}))

    def test_peers_loaded_share_is_a_reason(self):
        peers = {'at': NOW - 60, 'providers': 40, 'cold': 14,
                 'models': {GPT: {'providers': 10, 'loaded': 9}}}  # fmt: skip
        view = gf.advise(mac(32, 24, [VL], peers=peers), NOW)
        self.assertEqual(view['mac']['peers'], {'at': NOW - 60, 'providers': 40, 'cold': 14})
        self.assertIn('90% of M2 Pro 32 GB Macs serving it alone had it loaded',
                      ' '.join(view['recommendation']['reasons']))  # fmt: skip

    def test_probes_run_only_when_needed(self):
        users, permission = Mock(return_value=gf.memory_users(PS)), Mock(return_value='ready')
        gf.advise(mac(48, 30, [GEMMA], [GEMMA], users=users, permission=permission), NOW)
        users.assert_not_called()
        permission.assert_not_called()
        gf.advise(mac(48, 30, [VL], users=users, permission=permission), NOW)
        users.assert_called_once()  # named once, shared by the status and the recommendation
        broken = gf.advise(mac(48, 30, [VL], users=Mock(side_effect=OSError)), NOW)
        self.assertIsNone(broken['status']['memoryUsers'])


class ReaderTests(unittest.TestCase):
    def test_vm_stat_matches_darkbloom_pressure(self):
        vm = gf.parse_vm_stat(VM_STAT)
        self.assertAlmostEqual(gf.pressure_of(vm), 0.5446, places=3)
        self.assertAlmostEqual(vm['totalGB'], 47.73, places=2)
        # Unloading gemma (16.5 GB MLX) and loading gpt-oss (13.5 + 1 GB).
        self.assertAlmostEqual(gf.pressure_of(vm, 16.5, 14.5), (vm['usedGB'] - 2) / vm['totalGB'])
        self.assertIsNone(gf.parse_vm_stat('Pages free: 12.'))
        self.assertIsNone(gf.pressure_of(None))

    def test_memory_users_group_apps_and_leave_out_darkbloom_bloomgauge_and_macos(self):
        found = gf.memory_users(PS)
        self.assertEqual(
            found['apps'],
            [{'name': 'Google Chrome', 'gb': 5.7}, {'name': 'Slack', 'gb': 2.3},
             {'name': 'Safari and web views', 'gb': 0.8}, {'name': 'node', 'gb': 0.3}],
        )  # fmt: skip
        self.assertEqual((found['darkbloomGB'], found['systemGB']), (14.1, 0.9))
        self.assertEqual(gf.app_of('/System/Applications/Mail.app/Contents/MacOS/Mail'),
                         ('Mail', 'app'))  # fmt: skip
        self.assertIsNone(gf.memory_users(None))

    def test_window_text(self):
        self.assertEqual(gf.window_text(60), '1 hour without requests')
        self.assertEqual(gf.window_text(90), '1 hour 30 minutes without requests')
        self.assertEqual(gf.window_text(30), '30 minutes without requests')


class FakeOptimizer:
    """The parts of Optimizer the advisor reads."""

    def __init__(self, home, total=48):
        self.lock = threading.RLock()
        self.home = pathlib.Path(home)
        self.raw = daemon([VL], served=0)
        self.live = {
            'hardware': mac(total, 30, [VL])['hardware'],
            'provider': {'memoryGB': 0.4},
            'account': 'acct',
            'device': 'dev',
        }
        self.state = {'models': [], 'manager': {'blocked': {}}, 'demandPolicy': None}
        self.local, self.catalog = [], CATALOG
        self.manager = types.SimpleNamespace(
            network_evidence=Mock(return_value=table('M5 Pro|48', {GPT: est(0.03, 0.012)}))
        )
        self.demand_auto = types.SimpleNamespace(evidence=Mock(return_value=({}, {})))
        self.manual_selection = types.SimpleNamespace(
            permission_status=Mock(return_value={'status': 'required'})
        )
        self.options = ['--model', VL]

    def candidates(self, evidence, demand, live, settings, manual=False):
        return rows(live['hardware']['memoryTotalGB'])

    def config_reserve(self):
        return 4

    def read_options(self, plist_only=False):
        return VL, list(self.options), {}


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.o = FakeOptimizer(self.tmp.name)
        self.c = types.SimpleNamespace(
            optimizer=self.o, lock=threading.RLock(), hardware={}, network_evidence=None
        )
        self.advisor = gf.attach(self.c)
        self.calls = []

        def runner(command, **kwargs):
            self.calls.append(command[0])
            out = VM_STAT_COLD if command[0].endswith('vm_stat') else PS
            return types.SimpleNamespace(returncode=0, stdout=out)

        self.advisor.runner = runner

    def test_view_gathers_read_only_inputs_and_caches(self):
        view = self.advisor.view(NOW)
        self.assertEqual(view['status']['code'], 'needs-memory')
        self.assertEqual(view['mac']['pressure'], 0.2)
        self.assertEqual(view['status']['memoryUsers'][0]['name'], 'Google Chrome')
        self.assertEqual(view['recommendation']['model'], GPT)
        self.assertEqual(self.calls, ['/usr/bin/vm_stat', '/bin/ps'])
        self.o.manager.network_evidence.assert_called_once()
        models = self.o.manager.network_evidence.call_args[0][0]
        self.assertIn(VL, models)
        self.o.demand_auto.evidence.assert_called_once()
        again = self.advisor.view(NOW + 1)
        self.assertEqual(again, view)
        self.assertEqual(len(self.calls), 2)
        self.advisor.view(NOW + gf.VIEW_SECONDS + 1)
        self.assertEqual(len(self.calls), 2)  # a new view; both readings still fresh
        self.advisor.view(NOW + gf.VM_SECONDS + 1)
        self.assertEqual(self.calls[2:], ['/usr/bin/vm_stat'])  # ps is kept for 30 s

    def test_idle_policy_from_provider_toml_or_a_legacy_flag(self):
        config = pathlib.Path(self.tmp.name) / 'provider.toml'
        self.o.options = ['--config', str(config), '--idle-timeout', '30']
        self.assertEqual(self.advisor.provider_settings(NOW), (4, 30))  # no TOML: the flag
        config.write_text('[backend]\nidle_timeout_mins = 0\n')
        self.advisor.settings = (None, None)
        self.assertEqual(self.advisor.provider_settings(NOW), (4, 0))
        self.o.options = ['--config', str(config)]
        config.write_text('[backend]\nenabled_models = ["x"]\n')
        self.advisor.settings = (None, None)
        self.assertEqual(self.advisor.provider_settings(NOW), (4, 60))

    def test_keep_loaded_view_and_failures_are_contained(self):
        self.o.keep_loaded = types.SimpleNamespace(
            view=Mock(return_value={'enabled': True, 'state': 'on', 'policy': {'minutes': 0}})
        )
        self.o.raw = daemon([GEMMA], served=5)
        self.o.demand_auto.evidence.side_effect = RuntimeError('boom')
        self.o.manager.network_evidence.side_effect = RuntimeError('boom')
        view = self.advisor.view(NOW)
        self.assertEqual(view['status']['keepLoaded']['enabled'], True)
        self.assertEqual(view['status']['keepLoaded']['policyMinutes'], 0)
        self.assertEqual(view['status']['code'], 'not-loaded')  # kept loaded: not idleness

    def test_peers_from_the_newest_public_snapshot(self):
        from history import History
        from network_evidence import NetworkEvidence
        from test_network_evidence import prov, stats

        h = History(':memory:')
        self.addCleanup(h.close)
        ne = NetworkEvidence(h, lambda: set(), lambda: {})
        chip = ('M5', 'Pro', 48)
        providers = [prov('g%d' % k, GEMMA, chip=chip) for k in range(6)]
        providers += [
            prov('v%d' % k, VL if k < 2 else '', models=[VL], chip=chip) for k in range(5)
        ]  # two of five had it loaded
        providers += [prov('m%d' % k, GEMMA, models=[GEMMA, GPT], chip=chip) for k in range(3)]
        providers += [
            prov('x', GEMMA, chip=('M4', '', 32)),  # another cell
            prov('off', GEMMA, status='offline', chip=chip),
        ]
        ne.observe(stats(NOW, providers), NOW)
        self.c.network_evidence = ne
        peers = self.advisor.peers('M5 Pro|48')
        self.assertEqual((peers['providers'], peers['cold']), (14, 3))
        self.assertEqual(peers['models'], {GEMMA: {'providers': 6, 'loaded': 6},
                                           VL: {'providers': 5, 'loaded': 2}})  # fmt: skip
        self.assertIsNone(self.advisor.peers('M4|32'))  # fewer than MIN_PROVIDERS Macs


class CollectorRouteTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        # Never read this Mac's own vm_stat or ps here.
        self.c.guardian_fit.runner = Mock(
            return_value=types.SimpleNamespace(returncode=1, stdout='')
        )

    def tearDown(self):
        super().tearDown()
        self.c.close()
        self.c.history.close()

    def test_route_serves_the_advice_on_the_mac_and_the_phone(self):
        self.assertIsNotNone(self.c.guardian_fit)
        with self.read(self.local, '/api/guardian/fit') as response:
            value = json.load(response)
        self.assertEqual(value['version'], gf.VERSION)
        self.assertLessEqual({'mac', 'status', 'models', 'recommendation'}, set(value))
        self.assertEqual(value['status']['code'], 'not-running')
        with self.read(self.phone, '/api/guardian/fit', self.headers) as response:
            self.assertIn('status', json.load(response))
        self.denied(self.phone, '/api/guardian/fit')

    def test_route_is_absent_without_guardian_and_contains_failures(self):
        advisor = self.c.guardian_fit
        self.c.guardian_fit = None
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.read(self.local, '/api/guardian/fit')
        self.assertEqual(failure.exception.code, 404)
        self.c.guardian_fit = types.SimpleNamespace(view=Mock(side_effect=RuntimeError('boom')))
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.read(self.local, '/api/guardian/fit')
        self.assertEqual(failure.exception.code, 503)
        self.c.guardian_fit = advisor


class PublicBuildTests(unittest.TestCase):
    def test_the_public_build_imports_without_guardian(self):
        native = pathlib.Path(__file__).resolve().parent
        script = (
            'import sys; sys.modules["guardian_fit"] = None; import collector; '
            'assert collector.guardian_fit is None; print("ok")'
        )
        result = subprocess.run(
            [sys.executable, '-c', script], cwd=native, capture_output=True, text=True, timeout=120
        )
        self.assertEqual(result.stdout.strip(), 'ok', result.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
