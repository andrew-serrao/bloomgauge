"""'Macs like yours' (B44): the hosted file's fetch, disk copy and class view."""

import contextlib
import gzip
import io
import json
import os
import pathlib
import re
import stat
import tempfile
import unittest
import urllib.error
import urllib.request
import zlib
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import urlsplit

import network_cells10m as nc
import network_view as nv
import test_remote
from history import History

H0 = 1_790_640_000  # Wed Sep 30 2026 00:00 UTC: an hour boundary
NOW = H0 + 168 * 3600 + 1200  # 20 minutes into the hour after the file's last hour
GEMMA, GPT, NICHE = 'gemma-4-26b-qat-4bit', 'gpt-oss-20b', 'ternary-bonsai-2-27b'
QWEN38, BIG = 'EigenLabs/Qwen3.8-27B-4bit-mtp', 'big-model-120b'
QWEN9 = 'Qwen3.5-9B'  # the one model a 24 GB Mac can load (model_fit)
QWEN9_ROW = {
    'id': QWEN9,
    'status': 'active',
    'size_gb': 6.1,
    'total_size_bytes': 6113952230,
    'min_ram_gb': 24,
}
FREE, OLD = 'unpriced-9b', 'old-model'
CLASSES = ['M4|32', 'M5 Max|48', 'M5 Pro|48', 'M5 Pro|64', 'M5 Pro|all']
MODELS = [QWEN38, FREE, GEMMA, GPT, NICHE]
C = {c: i for i, c in enumerate(CLASSES)}
M = {m: i for i, m in enumerate(MODELS)}
PRICING = {
    'fallback_input_price': 50000,
    'fallback_output_price': 200000,
    'prices': [
        {'model': GEMMA, 'input_price': 42000, 'output_price': 220000},
        {'model': GPT, 'input_price': 18000, 'output_price': 90000},
        {'model': NICHE, 'input_price': 75000, 'output_price': 500000},
        {'model': QWEN38, 'input_price': 50000, 'output_price': 2200000},
    ],
}
CATALOG = [
    {'id': GEMMA, 'status': 'active', 'size_gb': 16, 'min_ram_gb': 24},
    {'id': GPT, 'status': 'active', 'size_gb': 12, 'min_ram_gb': 16},
    {'id': NICHE, 'status': 'beta', 'size_gb': 20, 'min_ram_gb': 32},
    {'id': FREE, 'status': 'active', 'size_gb': 6, 'min_ram_gb': 16},
    {'id': BIG, 'status': 'active', 'size_gb': 70, 'min_ram_gb': 96},
    {
        'id': QWEN38,
        'status': 'active',
        'size_gb': 18,
        'min_ram_gb': 32,
        'required_provider_capabilities': ['apple_m5'],
    },
    {'id': OLD, 'status': 'retired', 'size_gb': 10, 'min_ram_gb': 16},
]


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def row(cls, model, t0, n, macs=5, req=100.0, med=90, zero=0.1, usd=0.08):
    return {
        'c': C[cls],
        'm': M[model],
        't0': t0,
        'macs': [macs] * n,
        'req_h': [req] * n,
        'req_h_median': [med] * n,
        'zero_share': [zero] * n,
        'usd_h': [usd] * n,
        'usd_h_next': [round(usd * macs / (macs + 1), 5)] * n,
    }


def blob(series=None, network=None, pressure_now=None, hours=168):
    if series is None:
        series = [
            row('M5 Pro|48', GEMMA, 0, 168, macs=8, usd=0.062),
            row('M5 Pro|all', GEMMA, 0, 168, macs=12, usd=0.07),
            row('M5 Max|48', GEMMA, 0, 168, macs=9, usd=0.5),  # another chip: never used
            row('M5 Max|48', GPT, 0, 168, macs=4, usd=0.9),  # only another chip runs it
            row('M5 Pro|64', NICHE, 165, 3, macs=3, usd=0.2),
            row('M5 Pro|all', NICHE, 68, 100, macs=4, usd=0.03),
            row('M5 Pro|48', FREE, 0, 168, macs=3, req=7, usd=0.01),  # the file priced it
            row('M4|32', GPT, 0, 168, macs=6, usd=0.004),
        ]
    if network is None:
        network = [{'m': M[GEMMA], 't0': 0, 'pressure': [0.3] * 168, 'warm': [98.0] * 168}]
    return {
        'schema': 1,
        'generated_at': iso(H0 + hours * 3600 + 300),
        'source': 'test',
        'min_macs': 3,
        'time': {'hour_start': iso(H0), 'hours': hours, 'timezone': 'UTC'},
        'classes': CLASSES,
        'models': MODELS,
        'hourly': {'fields': list(nv.HOURLY_FIELDS), 'series': series},
        'network': {
            'prompt_tokens_per_request': [None] * hours,
            'fields': ['pressure', 'warm'],
            'series': network,
        },
        'daily': {'fields': [], 'series': []},
        'pressure_now': pressure_now,
    }


def raw(b=None):
    return json.dumps(blob() if b is None else b).encode()


def context(**over):
    out = {
        'cell': 'M5 Pro|48',
        'chip': 'Apple M5 Pro',
        'memoryGB': 48.0,
        'catalog': CATALOG,
        'downloaded': set(),
        'pricing': PRICING,
        'capacity': None,
        'currentModel': GEMMA,
        'store': None,
        'account': '',
        'device': '',
    }
    out.update(over)
    return out


class Recorder:
    """A transport that records each request and answers from a list."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, req):
        self.requests.append(req)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeResponse:
    def __init__(self, status, body, headers=None):
        self.status, self.body, self.headers = status, body, headers or {}

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class RequestTests(unittest.TestCase):
    def test_the_request_is_the_same_for_every_mac_and_says_nothing_about_it(self):
        sent = []
        for ctx in (
            context(account='acct-123', device='dev-456', currentModel=GEMMA),
            context(cell='M4|32', chip='Apple M4', memoryGB=32.0, catalog=[], pricing=None),
        ):
            rec = Recorder((200, raw()))
            view = nv.NetworkView(
                History(':memory:'), None, context=lambda ctx=ctx: ctx, transport=rec
            )
            view.view(NOW)  # the view never fetches
            self.assertEqual(rec.requests, [])
            self.assertTrue(view.refresh(NOW))
            (req,) = rec.requests
            parts = urlsplit(req.full_url)
            self.assertEqual(req.full_url, nv.ENDPOINT)
            self.assertEqual(
                (parts.scheme, parts.hostname, parts.query, parts.fragment),
                ('https', 'bloomformac.com', '', ''),
            )
            self.assertEqual(req.get_method(), 'GET')
            self.assertIsNone(req.data)
            self.assertEqual(req.unredirected_hdrs, {})
            headers = dict(req.header_items())
            self.assertEqual(
                headers,
                {
                    'Accept': 'application/json',
                    'Accept-encoding': 'gzip',
                    'User-agent': 'BloomGauge-NetworkView/1',
                },
            )
            text = json.dumps([req.full_url, headers])
            for secret in ('M5', 'M4', '48', 'acct', 'dev-', 'gemma', 'Cookie', 'Authorization'):
                self.assertNotIn(secret, text)
            sent.append((req.full_url, req.get_method(), sorted(headers.items())))
        self.assertEqual(sent[0], sent[1])

    def test_the_module_talks_to_one_address_only(self):
        source = pathlib.Path(nv.__file__).read_text()
        self.assertEqual(set(re.findall(r'https?://[^\s\'")]+', source)), {nv.ENDPOINT})

    def test_no_proxy_no_redirect_no_cookie_store_and_gzip_is_read(self):
        built = []

        class Opener:
            def open(self, req, timeout):
                built.append((req, timeout))
                return FakeResponse(200, gzip.compress(raw()), {'Content-Encoding': 'gzip'})

        def build_opener(*handlers):
            built.extend(handlers)
            return Opener()

        with mock.patch.object(urllib.request, 'build_opener', build_opener):
            status, body = nv._transport(nv.request())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['schema'], 1)
        proxies = [h for h in built if isinstance(h, urllib.request.ProxyHandler)]
        self.assertEqual(len(proxies), 1)
        self.assertEqual(proxies[0].proxies, {})
        self.assertTrue(any(isinstance(h, nv._NoRedirect) for h in built))
        self.assertFalse(any(isinstance(h, urllib.request.HTTPCookieProcessor) for h in built))
        redirect = nv._NoRedirect().redirect_request(None, None, 302, 'Found', {}, 'https://x')
        self.assertIsNone(redirect)

    def test_an_http_error_is_a_status_and_other_requests_are_refused(self):
        class Opener:
            def open(self, req, timeout):
                raise urllib.error.HTTPError(req.full_url, 503, 'not ready', {}, io.BytesIO(b''))

        with mock.patch.object(urllib.request, 'build_opener', lambda *h: Opener()):
            self.assertEqual(nv._transport(nv.request()), (503, None))
        for req in (
            urllib.request.Request(nv.ENDPOINT + '?cell=M5%20Pro%7C48'),
            urllib.request.Request(nv.ENDPOINT, data=b'{}'),
            urllib.request.Request('https://example.com/api/network/v1'),
        ):
            with self.assertRaises(ValueError):
                nv._transport(req)

    def test_an_oversized_answer_is_refused(self):
        bomb = gzip.compress(b' ' * (nv.MAX_BYTES + 10))
        with self.assertRaises(ValueError):
            nv._gunzip(bomb)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)
        self.h = History(':memory:')

    def make(self, *answers, **kw):
        rec = Recorder(*answers)
        return nv.NetworkView(self.h, self.dir, context=context, transport=rec, **kw), rec

    def test_a_good_file_is_saved_privately_and_read_back_after_a_restart(self):
        view, _ = self.make((200, raw()))
        self.assertEqual(view.due(NOW), NOW)  # nothing yet: fetch now
        self.assertTrue(view.refresh(NOW))
        path = self.dir / nv.CACHE_NAME
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        # No temporary files left behind.
        self.assertEqual([p.name for p in self.dir.iterdir()], [nv.CACHE_NAME])
        again, rec = self.make((503, None))
        self.assertEqual(again.fetched_at, NOW)
        self.assertEqual(again.blob, blob())
        self.assertEqual(again.view(NOW)['status'], 'ok')
        self.assertEqual(rec.requests, [])

    def test_failures_keep_the_last_good_copy_and_try_again_an_hour_later(self):
        view, rec = self.make((200, raw()))
        view.refresh(NOW)
        saved = (self.dir / nv.CACHE_NAME).read_bytes()
        self.assertEqual(view.due(NOW), nv.next_fetch(NOW) + view.jitter)
        self.assertLessEqual(view.jitter, nv.JITTER)
        for answer, error in (
            ((503, None), 'not_ready'),
            ((500, None), 'http'),
            ((404, None), 'http'),
            (OSError('offline'), 'unavailable'),
            ((200, b'not json'), 'invalid'),
            ((200, raw({**blob(), 'schema': 2})), 'invalid'),
            ((200, raw({**blob(), 'classes': ['provider-1234']})), 'invalid'),
            ((200, b''), 'http'),
        ):
            rec.answers = [answer]
            t = NOW + 7200
            self.assertFalse(view.refresh(t))
            status = view.status(t)
            self.assertEqual(status['error'], error)
            self.assertTrue(status['ready'])
            self.assertEqual(status['fetchedAt'], NOW)
            self.assertEqual(view.due(t), t + nv.RETRY_SECONDS)
            self.assertEqual(view.blob, blob())
            self.assertEqual((self.dir / nv.CACHE_NAME).read_bytes(), saved)
            self.assertEqual(view.view(t + 1)['status'], 'ok')  # still shown
        rec.answers = [(200, raw())]
        self.assertTrue(view.refresh(NOW + 9000))
        self.assertIsNone(view.status(NOW + 9000)['error'])
        self.assertEqual(view.due(NOW + 9000), nv.next_fetch(NOW + 9000) + view.jitter)

    def test_before_the_first_file_the_view_waits_and_says_when_it_tries_again(self):
        view, _ = self.make((503, None))
        self.assertFalse(view.refresh(NOW))
        out = view.view(NOW)
        self.assertEqual(out['status'], 'waiting')
        self.assertEqual(out['hosted']['error'], 'not_ready')
        self.assertEqual(out['hosted']['nextTry'], NOW + 3600)
        self.assertEqual(out['models'], [])
        self.assertFalse((self.dir / nv.CACHE_NAME).exists())

    def test_fetches_are_due_a_quarter_past_each_utc_hour(self):
        self.assertEqual(nv.next_fetch(H0 + 100), H0 + 900)
        self.assertEqual(nv.next_fetch(H0 + 900), H0 + 3600 + 900)
        self.assertEqual(nv.next_fetch(H0 + 3599), H0 + 3600 + 900)

    def test_an_unreadable_disk_copy_is_ignored(self):
        (self.dir / nv.CACHE_NAME).write_bytes(b'{"v":1,"fetchedAt":5,"blob":{"schema":9}}')
        view, _ = self.make((503, None))
        self.assertIsNone(view.blob)
        (self.dir / nv.CACHE_NAME).write_bytes(b'\x00garbage')
        with self.assertLogs('bloom.network_view', 'WARNING'):
            view, _ = self.make((503, None))
        self.assertIsNone(view.blob)

    def test_switched_off_it_never_fetches(self):
        view, rec = self.make((200, raw()), network_enabled=False)
        self.assertEqual(view.due(NOW), float('inf'))
        import threading

        stop = threading.Event()
        stop.set()
        view.loop(stop)
        self.assertEqual(rec.requests, [])
        self.assertIsNone(view.view(NOW)['hosted']['nextTry'])

    def test_the_loop_fetches_when_due_and_then_waits(self):
        import threading

        view, rec = self.make((200, raw()))
        stop = threading.Event()
        waits = []

        def wait(seconds):
            waits.append(seconds)
            stop.set()
            return True

        stop.wait = wait
        view.loop(stop)
        self.assertEqual(len(rec.requests), 1)
        self.assertEqual(len(waits), 1)
        self.assertGreater(waits[0], 0)
        self.assertLessEqual(waits[0], 600)


class ViewTests(unittest.TestCase):
    def view(self, b=None, now=NOW, **ctx):
        v = nv.NetworkView(
            History(':memory:'),
            None,
            context=lambda: context(**ctx),
            transport=Recorder((200, raw(b))),
        )
        nc.NetworkCells10m(v.h)
        v.refresh(now)
        return v.view(now)

    @staticmethod
    def model(out, model):
        return next(m for m in out['models'] if m['id'] == model)

    def test_only_this_macs_class_on_one_grid_through_the_current_hour(self):
        out = self.view()
        self.assertEqual(out['status'], 'ok')
        self.assertEqual((out['cell'], out['chip'], out['memoryGB']), ('M5 Pro|48', 'M5 Pro', 48))
        end = (NOW // 3600) * 3600 + 3600
        self.assertEqual(out['start'], end - 169 * 3600)
        self.assertEqual(out['hours'], 169)
        g = self.model(out, GEMMA)
        self.assertEqual((g['cls'], g['fallback'], g['priced']), ('M5 Pro|48', False, True))
        self.assertEqual(g['publishedHours'], 168)
        # The file's 168 hours, then the current hour (which only B33 could fill).
        self.assertEqual(out['start'], H0)
        self.assertEqual(set(g['usdH'][:-1]), {0.062})
        self.assertIsNone(g['usdH'][-1])
        self.assertEqual(set(g['macs'][:-1]), {8})
        self.assertEqual(set(g['pressure'][:-1]), {0.3})
        self.assertEqual(set(g['warm'][:-1]), {98.0})
        # A day later the grid has moved on: the file's first 24 hours have left it.
        later = self.view(now=NOW + 86400)
        g = self.model(later, GEMMA)
        self.assertEqual(later['start'], H0 + 86400)
        self.assertEqual(g['usdH'][:144], [0.062] * 144)
        self.assertEqual(g['usdH'][144:], [None] * 25)
        for key in nv.OUT_FIELDS + ('pressure', 'warm', 'local'):
            self.assertEqual(len(g[key]), 169, key)
        # Nothing from another chip except a stand-in's labelled rows for a model this class
        # runs too little (gpt-oss here: StandInViewTests): no M5 Max (0.5, 0.9) or M4 value.
        own = [m for m in out['models'] if not m.get('standIn')]
        text = json.dumps(own)
        for other in ('M5 Max', 'M4|', '0.5,', '0.9,', '0.004'):
            self.assertNotIn(other, text)
        self.assertEqual([m['id'] for m in out['models'] if m.get('standIn')], [GPT])

    def test_too_few_exact_class_hours_fall_back_to_the_chip_flagged_never_another_chip(self):
        out = self.view()
        niche = self.model(out, NICHE)
        self.assertEqual((niche['cls'], niche['fallback']), ('M5 Pro|all', True))
        self.assertEqual(niche['publishedHours'], 100)
        self.assertEqual({x for x in niche['usdH'] if x is not None}, {0.03})
        # Only M5 Max and M4 Macs run gpt-oss: never as this chip's (no chip|all row); its
        # stand-in's rows instead, labelled (StandInViewTests).
        gpt = self.model(out, GPT)
        self.assertEqual((gpt['cls'], gpt['fallback'], gpt['standIn']), ('M5 Max|48', False, True))
        with mock.patch.object(nv, 'stand_in_for', lambda cell, data: None):
            gpt = self.model(self.view(), GPT)
        self.assertEqual((gpt['cls'], gpt['fallback'], gpt['publishedHours']), (None, False, 0))
        self.assertTrue(all(v is None for v in gpt['usdH'] + gpt['reqH'] + gpt['macs']))
        # An exact class row with most of the chip's hours stays exact.
        series = blob()['hourly']['series'] + [row('M5 Pro|48', NICHE, 100, 60, macs=3, usd=0.05)]
        niche = self.model(self.view(blob(series)), NICHE)
        self.assertEqual((niche['cls'], niche['fallback']), ('M5 Pro|48', False))

    def test_models_that_dont_fit_are_listed_with_no_numbers(self):
        out = self.view()
        ids = [m['id'] for m in out['models']]
        self.assertNotIn(OLD, ids)  # retired: not offered at all
        self.assertTrue(out['catalog'])
        big = self.model(out, BIG)
        self.assertEqual(big, {'id': BIG, 'fits': False, 'why': 'size'})
        self.assertTrue(self.model(out, QWEN38)['fits'])  # an M5
        m4 = self.view(cell='M4|32', chip='Apple M4', memoryGB=32.0)
        self.assertEqual(
            self.model(m4, QWEN38), {'id': QWEN38, 'fits': False, 'why': 'capabilities'}
        )
        small = self.view(cell='M5 Pro|24', memoryGB=24.0)
        self.assertEqual(self.model(small, NICHE), {'id': NICHE, 'fits': False, 'why': 'memory'})
        # On disk already, Darkbloom still offers it (its own rule), but a 24 GB Mac never has
        # room to load 20 GB of weights (model_fit, beta 52): listed as not fitting.
        small = self.view(cell='M5 Pro|24', memoryGB=24.0, downloaded={NICHE})
        self.assertEqual(self.model(small, NICHE), {'id': NICHE, 'fits': False, 'why': 'load'})
        roomy = self.view(cell='M5 Pro|48', memoryGB=48.0, downloaded={NICHE})
        self.assertTrue(self.model(roomy, NICHE)['fits'])

    def test_a_model_without_its_own_list_price_gets_no_dollars(self):
        free = self.model(self.view(), FREE)
        self.assertFalse(free['priced'])
        self.assertTrue(all(v is None for v in free['usdH'] + free['usdNext']))
        self.assertEqual({v for v in free['reqH'] if v is not None}, {7})  # demand still shows
        self.assertEqual(free['own'], [])
        # No price list at all: no $ anywhere.
        out = self.view(pricing=None)
        for m in out['models']:
            if m['fits']:
                self.assertFalse(m['priced'])
                self.assertTrue(all(v is None for v in m['usdH']))

    def test_hours_under_three_macs_never_show(self):
        series = [
            row('M5 Pro|48', GEMMA, 0, 168, macs=2, usd=0.06),
            row('M5 Pro|all', GEMMA, 0, 10, macs=2),
        ]
        g = self.model(self.view(blob(series)), GEMMA)
        self.assertEqual(g['publishedHours'], 0)
        self.assertTrue(all(v is None for v in g['usdH'] + g['macs']))

    def test_without_a_class_or_a_catalog(self):
        out = self.view(cell=None)
        self.assertEqual((out['status'], out['models']), ('no-class', []))
        out = self.view(catalog=[])
        self.assertFalse(out['catalog'])
        # This class's models, and its stand-in's (M5 Max 48 GB: no more memory than this Mac).
        self.assertEqual(sorted(m['id'] for m in out['models']), sorted([GEMMA, FREE, GPT]))
        with mock.patch.object(nv, 'stand_in_for', lambda cell, data: None):
            out = self.view(catalog=[])
        self.assertEqual(sorted(m['id'] for m in out['models']), sorted([GEMMA, FREE]))

    def test_demand_now_prefers_the_apps_own_fresh_capacity_reading(self):
        b = blob(pressure_now={'at': iso(NOW - 900), 'models': {GEMMA: 0.4, NICHE: 2.2}})
        fresh = {
            'updatedAt': NOW - 20,
            'data': {
                'models': [
                    {'id': GEMMA, 'active_requests': 30, 'queued_requests': 6, 'warm_providers': 90}
                ]
            },
        }
        out = self.view(b, capacity=fresh)
        g, niche = self.model(out, GEMMA), self.model(out, NICHE)
        self.assertEqual((g['pressureNow'], g['pressureNowSource']), (0.4, 'live'))
        self.assertEqual(
            (niche['pressureNow'], niche['pressureNowSource'], niche['pressureNowAt']),
            (2.2, 'file', NOW - 900),
        )
        stale = {**fresh, 'updatedAt': NOW - 3600}
        g = self.model(self.view(b, capacity=stale), GEMMA)
        self.assertEqual((g['pressureNow'], g['pressureNowSource']), (0.4, 'file'))

    def test_this_macs_own_pay_per_hour_stays_in_the_view(self):
        minutes = [
            {'at': H0 + 60 * i, 'usd': 0.001, 'seconds': 60} for i in range(45)
        ] + [{'at': H0 + 3600 + 60 * i, 'usd': 0.002, 'seconds': 60} for i in range(10)]
        evidence = {GEMMA: {'minutes': minutes}, BIG: {'minutes': minutes}}
        calls = []

        def read(view, account, device, start, end, now):
            calls.append((account, device, start, end, now))
            return evidence

        with mock.patch('earnings_forecast.read_paid_evidence', read), mock.patch(
            'demand_baselines.read_view', lambda store: contextlib.nullcontext(store)
        ):
            out = self.view(store=object(), account='a', device='d')
        g = self.model(out, GEMMA)
        self.assertEqual(g['own'], [[H0, 0.045, 2700], [H0 + 3600, 0.02, 600]])
        self.assertEqual(calls[0][:2], ('a', 'd'))
        self.assertEqual(calls[0][2], out['start'])
        self.assertNotIn('own', self.model(out, BIG))  # doesn't fit: nothing
        # Without the ids the pay is read with, nothing is read.
        calls.clear()
        with mock.patch('earnings_forecast.read_paid_evidence', read):
            out = self.view(store=object(), account='', device='')
        self.assertEqual(calls, [])
        self.assertEqual(self.model(out, GEMMA)['own'], [])

    def test_a_model_this_mac_serves_or_earned_with_never_reads_as_no_room_to_load(self):
        """'load' is BloomGauge's own rule (model_fit); this Mac serving the model, or its own
        warm or paid minutes with it, prove it loads here. Darkbloom's own reasons still stand."""
        small = dict(cell='M5 Pro|24', memoryGB=24.0, currentModel=None)
        out = self.view(**small)  # GPT (12 GB) and GEMMA (16 GB) never load on 24 GB by the rule
        self.assertEqual(self.model(out, GPT), {'id': GPT, 'fits': False, 'why': 'load'})
        self.assertEqual(self.model(out, GEMMA)['why'], 'load')
        self.assertEqual(out['currentModels'], [])
        # Serving it now: the one model, or one of a set.
        out = self.view(**{**small, 'currentModel': GPT})
        self.assertTrue(self.model(out, GPT)['fits'])
        self.assertEqual((self.model(out, GEMMA)['why'], out['currentModels']), ('load', [GPT]))
        out = self.view(**{**small, 'currentModels': [GEMMA, BIG, QWEN38]})
        self.assertEqual(out['currentModels'], sorted([GEMMA, BIG, QWEN38]))
        self.assertTrue(self.model(out, GEMMA)['fits'])
        self.assertEqual(self.model(out, GPT)['why'], 'load')
        # Darkbloom's own reasons: too big for its rule (70 GB), more RAM than this Mac (32 GB).
        self.assertEqual(self.model(out, BIG)['why'], 'size')
        self.assertEqual(self.model(out, QWEN38)['why'], 'memory')
        # Earned with here in the week (paid, or warm and unpaid): it fits, its own pay shows.
        minutes = [{'at': H0 + 60 * i, 'usd': 0.001, 'seconds': 60} for i in range(5)]
        evidence = {
            GPT: {'minutes': minutes},
            GEMMA: {'minutes': [{'at': H0, 'usd': 0, 'seconds': 0}]},  # nothing: still 'load'
            BIG: {'minutes': minutes},
        }
        read_view = lambda store: contextlib.nullcontext(store)  # noqa: E731
        with mock.patch('earnings_forecast.read_paid_evidence', lambda *a: evidence), mock.patch(
            'demand_baselines.read_view', read_view
        ):
            out = self.view(**small, store=object(), account='a', device='d')
            gpt = self.model(out, GPT)
            self.assertTrue(gpt['fits'])
            self.assertEqual(gpt['own'], [[H0, 0.005, 300]])
            self.assertEqual(self.model(out, GEMMA)['why'], 'load')
            self.assertEqual(self.model(out, BIG)['why'], 'size')
            evidence[GEMMA] = {'minutes': [{'at': H0, 'usd': 0, 'seconds': 60}]}
            out = self.view(**small, store=object(), account='a', device='d')
            self.assertTrue(self.model(out, GEMMA)['fits'])

    def test_the_view_is_cached_for_a_minute(self):
        calls = []
        v = nv.NetworkView(
            History(':memory:'),
            None,
            context=lambda: calls.append(1) or context(),
            transport=Recorder((200, raw())),
        )
        nc.NetworkCells10m(v.h)
        v.refresh(NOW)
        first = v.view(NOW)
        with mock.patch.object(v, 'build', side_effect=AssertionError('rebuilt')):
            self.assertEqual(v.view(NOW + 30), first)
        self.assertNotEqual(v.view(NOW + 61)['at'], first['at'])


OLD_CELL_FIELDS = list(nc.CELL_FIELDS[:14])  # beta 47's B33 rows: no idle-Mac fields


class LocalTests(unittest.TestCase):
    """Every hour B33 covers comes from it (the other Macs, as the file computes); the rest from
    the file (Strategy Lab and BK Main, Oct 1)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(pathlib.Path(self.tmp.name) / 'h.sqlite3')
        self.addCleanup(self.h.close)
        nc.NetworkCells10m(self.h)
        self.end = (NOW // 3600) * 3600 + 3600

    def put(self, hour, buckets, old=False):
        doc = {
            'v': 1,
            'cell_fields': OLD_CELL_FIELDS if old else list(nc.CELL_FIELDS),
            'model_fields': list(nc.MODEL_FIELDS),
            'buckets': sorted(buckets, key=lambda b: b['at']),
        }
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR REPLACE INTO network_cell_10m(hour,buckets,data) VALUES(?,?,?)',
                (hour, len(buckets), zlib.compress(json.dumps(doc).encode())),
            )
            self.h.db.commit()

    @staticmethod
    def bucket(at, cells, requests=1000, prompt=3_000_000, seconds=600, old=False):
        """cells: (cell, model, dedicated, macs, requests, tokens[, idle, idle_req, idle_tok])."""
        rows = []
        for c in cells:
            cell, model, d, macs, req, tok = c[:6]
            idle = list(c[6:9]) or [0, 0, 0]
            row = [cell, model, d, macs, macs, 0, 0, macs, req, 0, 0, 0, tok, 0]
            rows.append(row if old else row + idle)
        return {
            'at': at,
            'polls': 10,
            'seconds': seconds,
            'requests': requests,
            'prompt_tokens': prompt,
            'completion_tokens': 0,
            'cells': rows,
            'models': [],
        }

    def hour(self, h, cells, n=6, old=False, **kw):
        self.put(h, [self.bucket(h + 600 * i, cells, old=old, **kw) for i in range(n)], old)

    def make(self, **ctx):
        v = nv.NetworkView(
            self.h, None, context=lambda: context(**ctx), transport=Recorder((200, raw()))
        )
        v.refresh(NOW)
        return v

    def gemma(self, out):
        return next(m for m in out['models'] if m['id'] == GEMMA)

    def test_every_hour_b33_covers_comes_from_it_and_the_rest_from_the_file(self):
        old, recent = self.end - 100 * 3600, self.end - 3 * 3600  # not just the last day
        for h in (old, recent):
            self.hour(
                h,
                [
                    # 2 loaded Macs, 20 requests, 200 tokens/request, plus 2 idle dedicated
                    # Macs that served 6 more: under 3 loaded Macs, the earlier count (idle
                    # dedicated Macs counted as Macs, as the file's 'legacy' rows)
                    ('M5 Pro|48', GEMMA, 1, 2, 20, 4000, 2, 6, 1200),
                    ('M5 Pro|48', GEMMA, 0, 9, 900, 9000),  # Macs with other models: left out
                    ('M5 Max|48', GEMMA, 1, 5, 500, 50000),  # another chip: never M5 Pro|all
                ],
            )
        out = self.make().view(NOW)
        self.assertEqual(out['local'], {'used': True, 'since': old, 'hours': 2})
        g = self.gemma(out)
        for h in (old, recent):
            slot = (h - out['start']) // 3600
            self.assertEqual(g['local'][slot], 1)
            # (20 + 6) requests x 6 an hour over 4 Macs; Macs = 24 Mac-windows / 6 windows
            self.assertEqual((g['reqH'][slot], g['macs'][slot]), (39, 4))
            per_request = 3000 * 42000 + 200 * 220000  # prompt and completion tokens x prices
            self.assertAlmostEqual(g['usdH'][slot], 39 * per_request / 1e12)
            self.assertAlmostEqual(g['usdNext'][slot], g['usdH'][slot] * 4 / 5, places=6)
            self.assertEqual((g['method'][slot], g['loadedMacs'][slot]), ('legacy', 2))
            # The file's hour has no method (the earlier count, as this one): its median and
            # zero share.
            self.assertEqual((g['reqMed'][slot], g['zero'][slot]), (90, 0.1))
        # Every other hour is the file's, and the B33 hours are marked.
        self.assertEqual(g['local'].count(1), 2)
        between = (old + 3600 - out['start']) // 3600
        self.assertEqual((g['usdH'][between], g['local'][between]), (0.062, 0))
        self.assertEqual((g['method'][between], g['loadedMacs'][between]), (None, None))

    def test_with_three_loaded_macs_only_they_count(self):
        """Andrew, Oct 3: count only Macs with the model loaded (the file's 'loaded' rows from 3
        loaded Macs). Idle dedicated Macs drop out; the file's median and zero share stay only
        when the file counted that hour the same way."""
        loaded, mixed = self.end - 5 * 3600, self.end - 3 * 3600
        cells = [('M5 Pro|48', GEMMA, 1, 4, 40, 8000, 2, 6, 1200)]  # 4 loaded + 2 idle
        self.hour(loaded, cells)
        self.hour(mixed, cells)
        b = blob()
        g48 = next(s for s in b['hourly']['series'] if s['c'] == C['M5 Pro|48'] and s['m'] == M[GEMMA])
        g48['method'] = ['legacy'] * 168
        g48['method'][(loaded - H0) // 3600] = 'loaded'
        v = nv.NetworkView(
            self.h, None, context=lambda: context(), transport=Recorder((200, json.dumps(b).encode()))
        )
        v.refresh(NOW)
        out = v.view(NOW)
        g = self.gemma(out)
        per_request = 3000 * 42000 + 200 * 220000
        for h in (loaded, mixed):
            s = (h - out['start']) // 3600
            # 40 requests x 6 an hour over the 4 loaded Macs; the 2 idle ones and their 6 don't count
            self.assertEqual((g['reqH'][s], g['macs'][s], g['method'][s]), (60, 4, 'loaded'))
            self.assertAlmostEqual(g['usdH'][s], 60 * per_request / 1e12)
            self.assertEqual(g['loadedMacs'][s], 4)
            self.assertEqual(g['ctReq'][s], 200)  # output tokens per request on the class
        s = (loaded - out['start']) // 3600
        self.assertEqual((g['reqMed'][s], g['zero'][s]), (90, 0.1))  # the file's, counted alike
        s = (mixed - out['start']) // 3600
        self.assertEqual((g['reqMed'][s], g['zero'][s]), (None, None))  # the file's: idle Macs too
        # The file's own hours keep their method.
        self.assertEqual(g['method'][0], 'legacy')

    def test_an_hour_of_only_idle_macs_says_none_had_it_loaded(self):
        h = self.end - 3 * 3600
        self.hour(h, [('M5 Pro|48', GEMMA, 1, 0, 0, 0, 4, 0, 0)])  # 4 Macs offering it, none loaded
        rows, _ = nv.local_hours(self.h, 'M5 Pro', h, h + 3600, {GEMMA: (42000, 220000)})
        r = rows[('M5 Pro|48', GEMMA)][h]
        self.assertEqual((r['macs'], r['usdH'], r['method'], r['loaded']), (4, 0.0, 'legacy', 0))

    def test_an_hour_with_too_few_other_macs_is_empty_never_the_files(self):
        sparse, idle, floor = (self.end - k * 3600 for k in (5, 4, 3))
        self.hour(sparse, [('M5 Pro|48', GEMMA, 1, 2, 20, 4000)])  # 2 other Macs
        self.hour(idle, [('M5 Pro|48', GEMMA, 1, 2, 20, 4000, 1, 0, 0)])  # + 1 idle: 3
        # 3 Macs in 4 of the 6 windows: 2 per window on average, as the file rounds it.
        self.put(
            floor,
            [self.bucket(floor + 600 * i, [('M5 Pro|48', GEMMA, 1, 3, 30, 6000)]) for i in range(4)]
            + [self.bucket(floor + 600 * i, [('M4|32', GPT, 1, 3, 3, 30)]) for i in (4, 5)],
        )
        out = self.make().view(NOW)
        g = self.gemma(out)

        def slot(h):
            return (h - out['start']) // 3600

        self.assertEqual((g['usdH'][slot(sparse)], g['macs'][slot(sparse)]), (None, None))
        self.assertEqual(g['local'][slot(sparse)], 1)  # a B33 hour all the same
        self.assertIsNone(g['reqMed'][slot(sparse)])  # nothing of the file's in it
        self.assertEqual((g['macs'][slot(idle)], g['reqH'][slot(idle)]), (3, 40))
        self.assertEqual((g['usdH'][slot(floor)], g['local'][slot(floor)]), (None, 1))

    def test_hours_b33_cant_stand_behind_stay_the_files(self):
        early, short = self.end - 6 * 3600, self.end - 4 * 3600
        # Beta 47 recorded this hour, before the idle-Mac fields: its rates leave idle Macs out.
        self.hour(early, [('M5 Pro|48', GEMMA, 1, 5, 50, 10000)], old=True)
        self.hour(short, [('M5 Pro|48', GEMMA, 1, 5, 50, 10000)], n=2)  # 20 minutes of windows
        out = self.make().view(NOW)
        g = self.gemma(out)
        for h in (early, short):
            s = (h - out['start']) // 3600
            self.assertEqual((g['usdH'][s], g['local'][s]), (0.062, 0))
        self.assertEqual(out['local'], {'used': False, 'since': None})

    def test_the_chip_row_adds_the_memory_sizes_of_one_chip(self):
        h = self.end - 3 * 3600
        self.hour(
            h,
            [
                ('M5 Pro|48', NICHE, 1, 2, 12, 100),
                ('M5 Pro|64', NICHE, 1, 1, 4, 100, 1, 0, 0),
                ('M5 Max|64', NICHE, 1, 3, 300, 100),
            ],
        )
        rows, covered = nv.local_hours(self.h, 'M5 Pro', h, h + 3600, {NICHE: (75000, 500000)})
        self.assertEqual(covered, {h: 6})
        self.assertNotIn(('M5 Pro|48', NICHE), rows)  # 2 Macs
        self.assertNotIn(('M5 Pro|64', NICHE), rows)  # 1 + 1 idle
        r = rows[('M5 Pro|all', NICHE)][h]
        # 3 loaded Macs across the memory sizes: only they count (the idle 64 GB Mac doesn't).
        self.assertEqual((r['macs'], r['method'], r['loaded']), (3, 'loaded', 3))
        self.assertEqual(r['reqH'], 32)  # (12 + 4) requests x 6 per hour / 3 Macs
        self.assertNotIn(('M5 Max|all', NICHE), rows)
        unpriced, _ = nv.local_hours(self.h, 'M5 Pro', h, h + 3600, {})
        self.assertIsNone(unpriced[('M5 Pro|all', NICHE)][h]['usdH'])

    def test_idle_hours_are_zero_dollars(self):
        h = self.end - 3 * 3600
        self.hour(h, [('M5 Pro|48', GEMMA, 1, 5, 0, 0)])
        rows, _ = nv.local_hours(self.h, 'M5 Pro', h, h + 3600, {GEMMA: (42000, 220000)})
        idle = rows[('M5 Pro|48', GEMMA)][h]
        self.assertEqual((idle['reqH'], idle['usdH']), (0, 0.0))

    def test_finished_hours_are_rolled_up_once(self):
        for k in (30, 3):
            self.hour(self.end - k * 3600, [('M5 Pro|48', GEMMA, 1, 4, 40, 8000)])
        v = self.make()
        reads = []
        real = nc.rows

        def rows(history, since, until, *a, **kw):
            reads.append((since, until))
            return real(history, since, until, *a, **kw)

        with mock.patch.object(nc, 'rows', rows):
            first = v.view(NOW)
            second = v.build(context(), NOW + 120)
        self.assertEqual(reads[0], (first['start'], self.end))
        # Later only the hour that isn't final yet (the current one; the one before ended over
        # 15 minutes ago) is read again.
        self.assertEqual(reads[1], (self.end - 3600, self.end))
        self.assertEqual(self.gemma(first)['usdH'], self.gemma(second)['usdH'])


class HTTPTests(test_remote.RemoteHTTPBase):
    def test_the_mac_and_the_phone_read_it_and_the_collector_never_fetches_in_tests(self):
        collector = self.local.RequestHandlerClass.collector
        self.assertIsNone(collector.network_view.path)  # no data folder: memory only
        for server, headers in ((self.local, None), (self.phone, self.headers)):
            with self.read(server, '/api/network/view', headers) as response:
                body = json.load(response)
            self.assertIn(body['status'], ('no-class', 'waiting'))
            self.assertEqual(body['models'], [])
            self.assertIsNone(body['classZones'])  # no class rows without a class and a file
        # With rows: the Demand tab's $ by demand level ride along, for the view's own class.
        rows = {'generatedAt': 1.0, 'classes': {}}
        with mock.patch.object(collector, 'class_zones', return_value=rows) as zones:
            with self.read(self.phone, '/api/network/view', self.headers) as response:
                body = json.load(response)
        self.assertEqual(body['classZones'], rows)
        self.assertEqual(zones.call_args.args[0], body['cell'])
        with mock.patch.object(collector.network_view, 'view', side_effect=RuntimeError('boom')):
            with self.assertLogs('bloom.collector', 'ERROR'):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    self.read(self.local, '/api/network/view')
        self.assertEqual(error.exception.code, 503)
        self.denied(self.local, '/api/network/view', {'Origin': 'https://example.com'})

    def test_the_context_is_this_macs_own(self):
        collector = self.local.RequestHandlerClass.collector
        collector.hardware = {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48.0}
        with collector.optimizer.lock:
            collector.optimizer.catalog = CATALOG
            collector.optimizer.local = [
                {'id': NICHE, 'size_bytes': 5},
                {'id': 'x', 'size_bytes': 0},
            ]
        ctx = collector.network_view_context()
        self.assertEqual(ctx['cell'], 'M5 Pro|48')
        self.assertEqual((ctx['chip'], ctx['memoryGB']), ('Apple M5 Pro', 48.0))
        self.assertEqual(ctx['downloaded'], {NICHE})
        self.assertEqual(ctx['catalog'], CATALOG)
        self.assertEqual((ctx['account'], ctx['device']), ('', ''))
        self.assertEqual(ctx['currentModels'], [])  # no daemon-state reading yet
        self.assertIsNone(ctx['currentModel'])
        with collector.optimizer.lock:
            collector.optimizer.raw = {'advertised_models': [NICHE, GEMMA, GPT]}
        ctx = collector.network_view_context()
        self.assertEqual(ctx['currentModels'], sorted([NICHE, GEMMA, GPT]))
        self.assertIsNone(ctx['currentModel'])  # a set: no one model is "on this Mac"
        # Exactly one advertised model: it is this Mac's model ("on this Mac", shown first).
        with collector.optimizer.lock:
            collector.optimizer.raw = {'advertised_models': [GEMMA]}
        self.assertEqual(collector.network_view_context()['currentModel'], GEMMA)
        with collector.optimizer.lock:
            collector.optimizer.raw = {'advertised_models': ['']}  # malformed: unknown
        self.assertIsNone(collector.network_view_context()['currentModel'])



def zone_bins(*usd, windows=40):
    """Eight bins as the site writes them: [windows, $/h], or null for a bin with no window."""
    return [None if u is None else [windows, u] for u in usd]


class ClassZonesTests(unittest.TestCase):
    """Metric 5 for the Model demand card: the file's `zones` field for this Mac's chip."""

    def make(self, b, now=NOW):
        v = nv.NetworkView(History(':memory:'), None, context=context, transport=Recorder((200, raw(b))))
        v.refresh(now)
        return v

    def with_zones(self, zones, **kw):
        b = blob(**kw)
        b['zones'] = zones
        return b

    def test_token_priced_rows_ride_apart_and_only_with_our_edges(self):
        zones = {str(C['M5 Pro|48']): {str(M[GEMMA]): zone_bins(*[0.01] * 8)}}
        tokens = {
            str(C['M5 Pro|48']): {str(M[GEMMA]): zone_bins(None, None, None, 0.06, 0.12, None, None, None)},
            str(C['M5 Pro|all']): {str(M[GPT]): zone_bins(0.002, *[None] * 7)},
            str(C['M5 Max|48']): {str(M[GEMMA]): zone_bins(*[0.5] * 8)},  # another chip: never
        }
        b = self.with_zones(zones)
        b['zones_tokens'] = tokens
        b['worth_edges'] = [0, 0.0025, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16, None]
        out = self.make(b).class_zones('M5 Pro|48', NOW)
        self.assertEqual(out['tokens']['edges'], list(nv.WORTH_EDGES))
        self.assertEqual(
            out['tokens']['classes'],
            {'M5 Pro|48': {GEMMA: [[0, None]] * 3 + [[40, 0.06], [40, 0.12]] + [[0, None]] * 3}},
        )
        self.assertEqual(out['tokens']['chip'], {GPT: [[40, 0.002]] + [[0, None]] * 7})
        # The request-priced rows are as they were.
        self.assertEqual(out['classes']['M5 Pro|48']['models'], {GEMMA: [[40, 0.01]] * 8})
        # Other edges, or none: not read.
        for edges in (None, [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, None]):
            b['worth_edges'] = edges
            self.assertNotIn('tokens', self.make(b).class_zones('M5 Pro|48', NOW))

    def test_a_file_without_the_field_changes_nothing(self):
        v = self.make(blob())
        self.assertIsNone(v.class_zones('M5 Pro|48', NOW))
        self.assertIsNone(nv.NetworkView(History(':memory:'), None).class_zones('M5 Pro|48', NOW))

    def test_this_chips_memory_sizes_and_no_yardstick_from_hourly_means(self):
        zones = {
            str(C['M5 Pro|48']): {
                str(M[GEMMA]): zone_bins(0.01, 0.03, 0.08, 0.1, None, None, None, None),
                str(M[GPT]): zone_bins(None, 0.005, 0.006, 0.006, 0.008, 0.012, 0.0005, None),
                str(M[FREE]): [[30, None]] * 8,  # no list price: no row
                str(M[NICHE]): zone_bins(0, 0, 0, None, None, None, None, None),  # idle: $0 is data
            },
            str(C['M5 Pro|64']): {str(M[NICHE]): zone_bins(0.02, None, None, None, None, None, None, 0.3)},
            str(C['M5 Pro|all']): {str(M[GEMMA]): zone_bins(*[0.05] * 8)},  # chip|all: not used
            str(C['M5 Max|48']): {str(M[GEMMA]): zone_bins(*[0.5] * 8)},  # another chip: never
        }
        # Hourly gemma $/h in the file is never the yardstick (Strategy Lab, Oct 1: the median of
        # hourly means runs 5-75% above the ten-minute basis of the bins).
        series = [row('M5 Pro|48', GEMMA, 0, 168, macs=8, usd=0.06)]
        out = self.make(self.with_zones(zones, series=series)).class_zones('M5 Pro|48', NOW)
        self.assertEqual(sorted(out['classes']), ['M5 Pro|48', 'M5 Pro|64'])
        c48 = out['classes']['M5 Pro|48']
        self.assertEqual(sorted(c48['models']), [GEMMA, GPT, NICHE])
        self.assertEqual(c48['models'][NICHE][:4], [[40, 0], [40, 0], [40, 0], [0, None]])
        self.assertEqual(c48['models'][GPT][0], [0, None])
        self.assertEqual(c48['models'][GPT][1], [40, 0.005])
        # No gemma_typical in this file: no yardstick from it (the card uses the static table's).
        for c in out['classes'].values():
            self.assertEqual((c['typical'], c['typicalWindows']), (None, 0))
        self.assertEqual(out['generatedAt'], nv.parse_time(blob()['generated_at']))
        # Another Mac of the chip gets the same; a Mac of another chip gets only its own chip.
        other = self.make(self.with_zones(zones, series=series)).class_zones('M5 Max|48', NOW)
        self.assertEqual(sorted(other['classes']), ['M5 Max|48'])
        self.assertIsNone(self.make(self.with_zones(zones)).class_zones('M4|32', NOW))
        for odd in (None, '', 'M5 Pro', 'nonsense|48'):
            self.assertIsNone(self.make(self.with_zones(zones)).class_zones(odd, NOW))

    def test_the_chips_all_memory_row_rides_apart_as_the_same_chip_fallback(self):
        """1.61: the file's chip|all rows are returned as `chip`, never among the memory sizes."""
        zones = {
            str(C['M5 Pro|48']): {str(M[GEMMA]): zone_bins(0.01, 0.03, 0.08, 0.1, None, None, None, None)},
            str(C['M5 Pro|all']): {
                str(M[GEMMA]): zone_bins(0.05, 0.06, 0.07, 0.08, 0.09, 0.1, 0.11, 0.12),
                str(M[GPT]): zone_bins(None, None, 0.01, 0.02, 0.02, 0.02, 0.01, 0.02, windows=90),
                str(M[FREE]): [[30, None]] * 8,  # no list price: no row
            },
            str(C['M5 Max|48']): {str(M[GEMMA]): zone_bins(*[0.5] * 8)},  # another chip: never
        }
        b = self.with_zones(zones)
        b['zones_method'] = {
            str(C['M5 Pro|all']): {str(M[GEMMA]): 'loaded', str(M[GPT]): 'legacy', str(M[NICHE]): 'loaded'},
            str(C['M5 Pro|48']): {str(M[GEMMA]): 'loaded'},
        }
        out = self.make(b).class_zones('M5 Pro|48', NOW)
        self.assertEqual(sorted(out['classes']), ['M5 Pro|48'])
        self.assertEqual(sorted(out['classes']['M5 Pro|48']['models']), [GEMMA])
        chip = out['chip']
        self.assertEqual(chip['cell'], 'M5 Pro|all')
        self.assertEqual(sorted(chip['models']), [GEMMA, GPT])
        self.assertEqual(chip['models'][GPT][2], [90, 0.01])
        self.assertEqual(chip['models'][GPT][0], [0, None])
        # A method for a model without a row is left out, like the memory sizes'.
        self.assertEqual(chip['methods'], {GEMMA: 'loaded', GPT: 'legacy'})
        # A chip with only a chip|all row still answers: no memory-size classes, the fallback alone.
        only = self.with_zones({str(C['M5 Pro|all']): {str(M[GPT]): zone_bins(*[0.01] * 8)}})
        alone = self.make(only).class_zones('M5 Pro|48', NOW)
        self.assertEqual(alone['classes'], {})
        self.assertEqual(sorted(alone['chip']['models']), [GPT])
        # Without a chip|all row: no `chip` key at all (the output is as before 1.61).
        plain = self.make(self.with_zones({str(C['M5 Pro|48']): zones[str(C['M5 Pro|48'])]}))
        self.assertNotIn('chip', plain.class_zones('M5 Pro|48', NOW))

    def test_partial_or_malformed_parts_are_left_out(self):
        good = zone_bins(0.01, 0.02, None, None, None, None, None, None)
        zones = {
            'x': {str(M[GEMMA]): good},
            '99': {str(M[GEMMA]): good},
            str(C['M5 Pro|64']): 'not a dict',
            str(C['M5 Pro|48']): {
                str(M[GEMMA]): [[40, 0.01], 'x', [-1, 0.2], [12, -0.3], [12, float('nan')], [3.0, 0.4], None, [5]],
                str(M[GPT]): good[:7],  # not 8 bins
                '99': good,
                str(M[NICHE]): zone_bins(*[None] * 8),  # no data at all
            },
        }
        out = self.make(self.with_zones(zones)).class_zones('M5 Pro|48', NOW)
        self.assertEqual(list(out['classes']), ['M5 Pro|48'])
        self.assertEqual(
            out['classes']['M5 Pro|48']['models'],
            {GEMMA: [[40, 0.01], [0, None], [0, None], [12, None], [12, None], [3, 0.4], [0, None], [0, None]]},
        )
        for odd in (None, [], 'zones', {str(C['M5 Pro|48']): []}):
            self.assertIsNone(self.make(self.with_zones(odd)).class_zones('M5 Pro|48', NOW))

    def test_the_live_file_of_oct_2_reads_and_is_still_thin(self):
        """BK Release's live file (bloomformac.com/api/network/v1, built 2026-10-02 00:00 UTC; zones
        collected since 23:20 UTC) as fetched: read as is, every bin still under 12 windows (so the
        card keeps its static rows), and no gemma_typical yet (from the 01:00 UTC build)."""
        raw = (pathlib.Path(__file__).parent / 'network_view_zones_fixture.json').read_bytes()
        live = json.loads(raw)
        self.assertEqual(live['zone_edges'], [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, None])
        self.assertNotIn('gemma_typical', live)
        v = nv.NetworkView(History(':memory:'), None, context=context, transport=Recorder((200, raw)))
        now = nv.parse_time(live['generated_at']) + 600
        self.assertTrue(v.refresh(now))
        out = v.class_zones('M5 Pro|48', now)
        self.assertEqual(sorted(out['classes']), ['M5 Pro|24', 'M5 Pro|48', 'M5 Pro|64'])
        index = {c: i for i, c in enumerate(live['classes'])}
        models = live['models']
        for cls, c in out['classes'].items():
            self.assertEqual((c['typical'], c['typicalWindows']), (None, 0))
            sent = live['zones'][str(index[cls])]
            self.assertEqual(sorted(c['models']), sorted(models[int(m)] for m in sent))
            for m, bins in sent.items():
                self.assertEqual(c['models'][models[int(m)]], [b if b else [0, None] for b in bins])
        windows = [w for c in out['classes'].values() for row in c['models'].values() for w, _ in row]
        self.assertLess(max(windows), 12)
        self.assertEqual(sorted(v.class_zones('M3 Ultra|256', now)['classes']), ['M3 Ultra|256', 'M3 Ultra|512', 'M3 Ultra|96'])

    def test_gemma_typical_is_read_only_when_present_and_valid(self):
        self.assertEqual(nv.WINDOW_TYPICAL_FIELD, 'gemma_typical')
        zones = {
            str(C['M5 Pro|48']): {str(M[GEMMA]): zone_bins(0.01, 0.03, 0.08, None, None, None, None, None, windows=100)},
            str(C['M5 Pro|64']): {str(M[GEMMA]): zone_bins(0.01, 0.02, None, None, None, None, None, None)},
            str(C['M5 Max|48']): {str(M[GEMMA]): zone_bins(*[0.5] * 8)},
        }

        def typicals(field, cell='M5 Pro|48'):
            b = self.with_zones(zones)
            if field is not ...:
                b['gemma_typical'] = field
            out = self.make(b).class_zones(cell, NOW)['classes']
            return {c: (x['typical'], x['typicalWindows']) for c, x in out.items()}

        # Missing (today): no yardstick from the file; the card uses the static table's.
        self.assertEqual(typicals(...), {'M5 Pro|48': (None, 0), 'M5 Pro|64': (None, 0)})
        # Keyed by class index: [windows, $/h], or a bare $/h counted with the class's gemma windows.
        by_index = {
            str(C['M5 Pro|48']): [900, 0.0574],
            str(C['M5 Pro|64']): 0.05,
            str(C['M5 Pro|all']): [900, 0.07],  # chip|all: never
            str(C['M5 Max|48']): [900, 0.2],  # another chip: not this Mac's
        }
        self.assertEqual(typicals(by_index), {'M5 Pro|48': (0.0574, 900), 'M5 Pro|64': (0.05, 80)})
        self.assertEqual(typicals(by_index, 'M5 Max|48'), {'M5 Max|48': (0.2, 900)})
        # A list aligned with the file's classes, nulls where a class has too few windows.
        aligned = [None] * len(CLASSES)
        aligned[C['M5 Pro|48']] = [400, 0.06]
        self.assertEqual(typicals(aligned), {'M5 Pro|48': (0.06, 400), 'M5 Pro|64': (None, 0)})
        # Malformed parts are left out; the static yardstick stays.
        for odd in (None, 'x', 5, [], aligned[:-1], {'99': [900, 0.1]}, {'x': [900, 0.1]}):
            self.assertEqual(typicals(odd), {'M5 Pro|48': (None, 0), 'M5 Pro|64': (None, 0)}, odd)
        for odd in (None, 'x', [], [1, 2, 3], [-5, 0.05], [10, 0], [10, -0.1], [True, 0.05], [10, None], 0, float('nan')):
            got = typicals({str(C['M5 Pro|48']): odd})
            self.assertEqual(got['M5 Pro|48'], (None, 0), odd)
        with mock.patch.object(nv, 'WINDOW_TYPICAL_FIELD', None):  # the hook switched off
            self.assertEqual(typicals(by_index)['M5 Pro|48'], (None, 0))

    def test_zones_on_other_bin_edges_are_not_used(self):
        zones = {str(C['M5 Pro|48']): {str(M[GEMMA]): zone_bins(*[0.05] * 8)}}
        for edges in (..., None, [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, None], [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, float('inf')]):
            b = self.with_zones(zones)
            if edges is not ...:
                b['zone_edges'] = edges
            self.assertIsNotNone(self.make(b).class_zones('M5 Pro|48', NOW), edges)
        for edges in ('x', [], [0, 0.25, 0.5, 1, 2, None], [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 3, None], [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 5]):
            b = self.with_zones(zones)
            b['zone_edges'] = edges
            self.assertIsNone(self.make(b).class_zones('M5 Pro|48', NOW), edges)

    def test_a_stale_file_gives_no_zones(self):
        zones = {str(C['M5 Pro|48']): {str(M[GEMMA]): zone_bins(*[0.05] * 8)}}
        v = self.make(self.with_zones(zones))
        made = nv.parse_time(blob()['generated_at'])
        self.assertIsNotNone(v.class_zones('M5 Pro|48', made + nv.ZONES_STALE_SECONDS))
        self.assertIsNone(v.class_zones('M5 Pro|48', made + nv.ZONES_STALE_SECONDS + 1))



EXTRA = ['M4 Max|48', 'M5 Max|128', 'M5 Max|36']


def srow(cls, model, t0, n, **kw):
    """row() for any class: the class index in CLASSES + EXTRA (sblob)."""
    return {**row('M4|32', model, t0, n, **kw), 'c': (CLASSES + EXTRA).index(cls)}


def sblob(series):
    b = blob(series)
    b['classes'] = CLASSES + EXTRA
    return b


class StandInViewTests(unittest.TestCase):
    """A Mac whose own class has no data in the file (user JMe, Oct 2): the most similar class
    with data (similar_class.py), labelled, $ scaled by memory bandwidth; same-class data wins."""

    def view(self, b, now=NOW, **ctx):
        v = nv.NetworkView(
            History(':memory:'), None, context=lambda: context(**ctx), transport=Recorder((200, raw(b)))
        )
        nc.NetworkCells10m(v.h)
        v.refresh(now)
        return v.view(now)

    model = staticmethod(ViewTests.model)
    M4MAX = dict(cell='M4 Max|48', chip='Apple M4 Max', memoryGB=48.0)

    def test_a_class_without_data_shows_its_stand_in_scaled_and_labelled(self):
        out = self.view(blob(), **self.M4MAX)
        ratio = round(546 / 614, 4)
        self.assertEqual(
            out['standIn'],
            {
                'cell': 'M5 Max|48', 'for': 'M4 Max|48', 'step': 1, 'ratio': ratio,
                'low': 0.6, 'high': 1.7,
                'label': 'Estimated from M5 Max 48 GB Macs (no public data yet for M4 Max 48 GB)',
                'ownData': False,
            },
        )  # fmt: skip
        g = self.model(out, GEMMA)
        self.assertEqual((g['cls'], g['standIn'], g['fallback']), ('M5 Max|48', True, False))
        self.assertEqual(set(g['usdH'][:-1]), {round(0.5 * ratio, 6)})
        self.assertEqual(set(g['usdNext'][:-1]), {round(round(0.5 * 9 / 10, 5) * ratio, 6)})
        self.assertEqual(set(g['macs'][:-1]), {9})  # the stand-in's Macs, said so on the page
        self.assertEqual(set(g['reqH'][:-1]), {100.0})  # demand figures are not scaled
        self.assertEqual(set(g['local']), {0})  # never this chip's B33 hours
        self.assertFalse(out['local']['used'])
        gpt = self.model(out, GPT)
        self.assertEqual(set(gpt['usdH'][:-1]), {round(0.9 * ratio, 6)})
        # No figure from any class but the stand-in.
        text = json.dumps(out['models'])
        for other in ('0.062', '0.07,', '0.004', 'M5 Pro'):
            self.assertNotIn(other, text)
        # Qwen3.8 doesn't fit an M4; models the stand-in doesn't run have no figures.
        self.assertFalse(self.model(out, QWEN38)['fits'])
        niche = self.model(out, NICHE)
        self.assertEqual((niche['cls'], niche['standIn'], niche['publishedHours']), (None, False, 0))

    def test_same_class_data_wins_per_model_once_it_has_fifty_windows(self):
        thin = blob()['hourly']['series'] + [srow('M4 Max|48', GEMMA, 0, 8, macs=3, usd=0.3)]
        out = self.view(sblob(thin), **self.M4MAX)
        self.assertEqual((out['standIn']['cell'], out['standIn']['ownData']), ('M5 Max|48', False))
        self.assertEqual(self.model(out, GEMMA)['cls'], 'M5 Max|48')  # 8 hours: 48 windows
        enough = blob()['hourly']['series'] + [srow('M4 Max|48', GEMMA, 0, 9, macs=3, usd=0.3)]
        out = self.view(sblob(enough), **self.M4MAX)
        g = self.model(out, GEMMA)
        self.assertEqual((g['cls'], g['standIn'], g['publishedHours']), ('M4 Max|48', False, 9))
        self.assertEqual({v for v in g['usdH'] if v is not None}, {0.3})
        # The per-model mix: gemma is this class's own; gpt-oss, which it doesn't run, is the
        # stand-in's, labelled for that model.
        gpt = self.model(out, GPT)
        self.assertEqual((gpt['cls'], gpt['standIn']), ('M5 Max|48', True))
        self.assertEqual(
            (out['standIn']['ownData'], out['standIn']['label']),
            (True, 'Estimated from M5 Max 48 GB Macs (too few M4 Max 48 GB Macs run it alone yet)'),
        )

    def test_a_thin_high_paying_model_never_sinks_a_class_with_data(self):
        """Live M3 Max 64 GB, Oct 2 (BK Strategy Lab): gemma in 1 hour (6 windows) at a high $/h,
        qwen3.6 in 11 hours (66 windows): the class has data, its best model is qwen3.6, and only
        the thin gemma comes from the stand-in (M4 Max 64 GB here)."""
        classes = CLASSES + EXTRA + ['M3 Max|64', 'M4 Max|64']
        models = MODELS + ['qwen3.6-35b-a3b-vl-mtp-mxfp8']
        q36 = len(models) - 1

        def r(cls, model, n, usd):
            return {**row('M4|32', GEMMA, 0, n, macs=3, usd=usd), 'c': classes.index(cls), 'm': model}

        b = blob([
            r('M3 Max|64', M[GEMMA], 1, 0.2),
            r('M3 Max|64', q36, 11, 0.01),
            r('M4 Max|64', M[GEMMA], 168, 0.08),
            r('M4 Max|64', q36, 168, 0.02),
        ])  # fmt: skip
        b['classes'], b['models'] = classes, models
        data = nv.class_data(b)
        self.assertEqual(data['M3 Max|64'][GEMMA]['windows'], 6)
        self.assertTrue(nv.similar_class.has_data(data['M3 Max|64']))
        self.assertEqual(nv.similar_class.best_model(data['M3 Max|64']), 'qwen3.6-35b-a3b-vl-mtp-mxfp8')
        out = self.view(b, cell='M3 Max|64', chip='Apple M3 Max', memoryGB=64.0, catalog=None)
        by = {m['id']: m for m in out['models']}
        self.assertEqual((by['qwen3.6-35b-a3b-vl-mtp-mxfp8']['cls'], by['qwen3.6-35b-a3b-vl-mtp-mxfp8']['standIn']), ('M3 Max|64', False))
        self.assertEqual((by[GEMMA]['cls'], by[GEMMA]['standIn']), ('M4 Max|64', True))
        self.assertTrue(out['standIn']['ownData'])
        self.assertEqual(set(by[GEMMA]['usdH'][:-1]), {round(0.08 * 400 / 546, 6)})

    def test_never_across_the_lines_and_no_stand_in_for_small_macs(self):
        # 36 GB: the only Max class with data has 48 GB, never a stand-in; nor is M4|32 (base,
        # another generation). The old behaviour stays: no rows for this chip, no figures.
        out = self.view(blob(), cell='M5 Max|36', chip='Apple M5 Max', memoryGB=36.0)
        self.assertIsNone(out['standIn'])
        self.assertTrue(all(m.get('cls') is None for m in out['models'] if m['fits']))
        # A 24 GB Mac keeps the chip|all fallback even though M5 Pro 48 GB has data. (A 16 GB
        # GEMMA never loads on 24 GB since beta 52, model_fit, unless this Mac serves it: give it
        # 8 GB here.)
        small_mac = dict(cell='M5 Pro|24', memoryGB=24.0, currentModel=None)
        self.assertFalse(self.model(self.view(blob(), **small_mac), GEMMA)['fits'])
        small = [{**r, 'size_gb': 8} if r['id'] == GEMMA else r for r in CATALOG]
        out = self.view(blob(), cell='M5 Pro|24', memoryGB=24.0, catalog=small)
        self.assertIsNone(out['standIn'])
        g = self.model(out, GEMMA)
        self.assertEqual((g['cls'], g['fallback'], g['standIn']), ('M5 Pro|all', True, False))
        # A Mac whose own class has data on every model it can show needs no stand-in.
        own = [row('M5 Pro|48', m, 0, 168, macs=5) for m in (GEMMA, GPT, NICHE, FREE)]
        self.assertIsNone(self.view(blob(own + [row('M5 Max|48', GEMMA, 0, 168)]))['standIn'])

    def test_qwen38_figures_only_from_m5_to_m5(self):
        series = blob()['hourly']['series'] + [srow('M5 Max|48', QWEN38, 0, 168, macs=5, usd=0.4)]
        # No catalog: the stand-in's models are listed, without Qwen3.8 for an M4 Mac.
        out = self.view(sblob(series), catalog=None, **self.M4MAX)
        self.assertEqual(sorted(m['id'] for m in out['models']), sorted([GEMMA, GPT]))
        # An M5 Max 128 GB Mac takes the M5 Max 48 GB Macs' Qwen3.8 figures (same chip: x1).
        out = self.view(sblob(series), cell='M5 Max|128', chip='Apple M5 Max', memoryGB=128.0)
        self.assertEqual((out['standIn']['cell'], out['standIn']['step'], out['standIn']['ratio']), ('M5 Max|48', 2, 1.0))
        q = self.model(out, QWEN38)
        self.assertEqual((q['cls'], set(q['usdH'][:-1])), ('M5 Max|48', {0.4}))



def mrow(gemma, count='all', windows=295, macs=3.6, usd=0.2523, med=0.2501, paid=0.885, top=QWEN38, share=0.62):
    """One row of the file's `multi` field as the site writes it (the spec's sample)."""
    return {
        'gemma': gemma, 'count': count, 'windows': windows, 'macs': macs, 'usd_h': usd,
        'usd_h_median': med, 'paid': paid, 'top_model': M[top] if top in M else top,
        'top_model_share': share,
    }  # fmt: skip


class MultiTests(unittest.TestCase):
    """Several models (B51; MULTI-MODEL-ROW-SPEC.md): the file's `multi` rows for this Mac's own
    class, read defensively, and only how many models this Mac offers and whether Gemma is one."""

    def view(self, multi=None, **ctx):
        b = blob()
        if multi is not None:
            b['multi'] = multi
        v = nv.NetworkView(
            History(':memory:'), None, context=lambda: context(**ctx), transport=Recorder((200, raw(b)))
        )
        nc.NetworkCells10m(v.h)
        v.refresh(NOW)
        return v.view(NOW)

    SET4 = [QWEN38, GPT, NICHE, 'qwen3.5-35b-a3b']

    def test_an_older_file_without_the_field_shows_nothing_new(self):
        out = self.view(currentModels=self.SET4)
        self.assertIsNone(out['multi'])
        self.assertEqual(out['status'], 'ok')
        for bad in ([mrow(False)], 'rows', 3, None):
            b = blob()
            b['multi'] = bad
            self.assertTrue(nv.check(b))  # never rejects the file
            self.assertIsNone(nv.index(b, 'M5 Pro')['multi'])

    def test_this_classes_rows_and_only_the_size_of_this_macs_set(self):
        multi = {
            str(C['M5 Pro|48']): [
                mrow(False),
                mrow(False, '2', windows=120, macs=3.1, usd=0.21, med=None, paid=0.9, share=0.5),
                mrow(False, '3+', windows=156, macs=3.0, usd=0.2732, med=0.2665, paid=0.862, share=0.65),
                mrow(True, windows=304, macs=3.7, usd=0.1817, med=0.1786, paid=0.984, top=GEMMA, share=0.72),
            ],
            str(C['M5 Pro|64']): [mrow(False, usd=9.0)],  # another memory size: never
            str(C['M5 Pro|all']): [mrow(False, usd=8.0)],  # chip|all: never
            str(C['M5 Max|48']): [mrow(False, usd=7.0)],  # another chip: never
        }
        out = self.view(multi, currentModels=self.SET4)
        m = out['multi']
        self.assertEqual(m['cell'], 'M5 Pro|48')
        self.assertEqual(m['own'], {'models': 4, 'gemma': False})
        self.assertEqual(
            [(r['gemma'], r['count'], r['usdH']) for r in m['rows']],
            [(False, 'all', 0.2523), (False, '2', 0.21), (False, '3+', 0.2732), (True, 'all', 0.1817)],
        )
        self.assertEqual(
            m['rows'][0],
            {
                'gemma': False, 'count': 'all', 'windows': 295, 'macs': 3.6, 'usdH': 0.2523,
                'usdHMedian': 0.2501, 'paid': 0.885, 'topModel': QWEN38, 'topModelShare': 0.62,
                'method': None,  # an older file: not said
            },
        )  # fmt: skip
        self.assertIsNone(m['rows'][1]['usdHMedian'])
        self.assertEqual(m['rows'][3]['topModel'], GEMMA)
        # This Mac's own models never go into the multi part, only how many and Gemma yes/no.
        text = json.dumps(m)
        for name in ('qwen3.5', GPT, NICHE):
            self.assertNotIn(name, text)
        # Gemma in the set; one model; nothing known.
        self.assertEqual(self.view(multi, currentModels=[GEMMA, GPT])['multi']['own'], {'models': 2, 'gemma': True})
        self.assertEqual(self.view(multi, currentModels=[GPT])['multi']['own'], {'models': 1, 'gemma': False})
        self.assertIsNone(self.view(multi, currentModels=[])['multi']['own'])
        self.assertIsNone(self.view(multi)['multi']['own'])

    def test_a_class_without_rows_says_so_and_never_borrows_another_classes(self):
        multi = {str(C['M5 Max|48']): [mrow(False)], str(C['M5 Pro|all']): [mrow(False)]}
        out = self.view(multi, currentModels=self.SET4)
        self.assertEqual(
            out['multi'],
            {'cell': 'M5 Pro|48', 'rows': [], 'own': {'models': 4, 'gemma': False}, 'since': None, 'until': None},
        )
        # A Mac whose page shows a stand-in class: the multi rows stay its own class's (none).
        out = self.view(multi, cell='M4 Max|48', chip='Apple M4 Max', memoryGB=48.0, currentModels=self.SET4)
        self.assertIsNotNone(out['standIn'])
        self.assertEqual(out['multi']['cell'], 'M4 Max|48')
        self.assertEqual(out['multi']['rows'], [])
        # No class: no multi part at all.
        self.assertIsNone(self.view(multi, cell=None)['multi'])

    def test_bad_rows_are_ignored_and_count_rows_come_only_in_pairs(self):
        good = mrow(True, top=GEMMA)
        bad = [
            'row',
            {**good, 'gemma': 'yes'},
            {**good, 'count': '4'},
            {**good, 'windows': 49},  # under the 50-window floor
            {**good, 'macs': 2.9},  # under 3 Macs per window
            {**good, 'paid': 1.2},
            {**good, 'usd_h': -0.1},
            {**good, 'usd_h': None},
            {**good, 'usd_h': float('nan')},
        ]
        multi = {
            str(C['M5 Pro|48']): bad + [
                good,
                {**good, 'usd_h': 5.0},  # a repeated (gemma, count): the first stays
                mrow(True, '3+', windows=123, top=99, share=0.5),  # no '2' row for Gemma: dropped
                {**mrow(False, '2', windows=60, share=1.5), 'top_model': GEMMA},  # an id, not an index
                mrow(False, '3+', windows=60, top=None),
            ]
        }  # fmt: skip
        rows = self.view(multi, currentModels=self.SET4)['multi']['rows']
        self.assertEqual([(r['gemma'], r['count']) for r in rows], [(False, '2'), (False, '3+'), (True, 'all')])
        self.assertEqual(rows[2]['usdH'], 0.2523)
        # A top model that isn't an index into the file's models is unknown, and so is its share.
        self.assertEqual((rows[0]['topModel'], rows[0]['topModelShare']), (None, None))
        self.assertEqual((rows[1]['topModel'], rows[1]['topModelShare']), (None, None))
        self.assertEqual(nv.multi_row({**good, 'top_model': True}, MODELS)['topModel'], None)
        self.assertEqual(nv.multi_row({**good, 'top_model_share': 0}, MODELS)['topModelShare'], None)

    def test_the_view_follows_a_change_of_this_macs_set(self):
        ctx = context(currentModels=[GPT])
        v = nv.NetworkView(
            History(':memory:'), None, context=lambda: ctx,
            transport=Recorder((200, raw({**blob(), 'multi': {}}))),
        )  # fmt: skip
        nc.NetworkCells10m(v.h)
        v.refresh(NOW)
        self.assertEqual(v.view(NOW)['multi']['own'], {'models': 1, 'gemma': False})
        ctx['currentModels'] = [GPT, GEMMA, NICHE]
        self.assertEqual(v.view(NOW + 5)['multi']['own'], {'models': 3, 'gemma': True})

    def multi_view(self, **time):
        b = blob()
        b['multi'] = {str(C['M5 Pro|48']): [mrow(False)]}
        b['time'].update(time)
        v = nv.NetworkView(
            History(':memory:'), None, context=lambda: context(currentModels=self.SET4),
            transport=Recorder((200, raw(b))),
        )  # fmt: skip
        v.refresh(NOW)
        m = v.view(NOW)['multi']
        return m['since'], m['until']

    def test_the_rows_say_how_long_they_stand_on_from_multi_first_hour_only(self):
        # The file is always a 7-day grid (hour_start), its data starts at first_hour, and its
        # several-models windows start at multi_first_hour (a day later on the live site).
        first, multi, last = (iso(H0 + h * 3600) for h in (120, 150, 167))
        self.assertEqual(
            self.multi_view(first_hour=first, multi_first_hour=multi, last_hour=last),
            (H0 + 150 * 3600, H0 + 168 * 3600),
        )
        # The site's short form, '2026-10-02T20:00Z'.
        short = datetime.fromtimestamp(H0 + 150 * 3600, timezone.utc).strftime('%Y-%m-%dT%H:%MZ')
        self.assertEqual(
            self.multi_view(first_hour=first, multi_first_hour=short, last_hour=last),
            (H0 + 150 * 3600, H0 + 168 * 3600),
        )
        # Missing, null or invalid: no span, and never first_hour instead.
        self.assertEqual(self.multi_view(first_hour=first, last_hour=last), (None, None))
        for bad in (None, '', 'soon', 3, '2026-13-02T20:00Z', iso(H0 + 168 * 3600)):
            with self.subTest(multi_first_hour=bad):
                self.assertEqual(
                    self.multi_view(first_hour=first, multi_first_hour=bad, last_hour=last),
                    (None, None),
                )
        self.assertEqual(self.multi_view(multi_first_hour=multi, last_hour=None), (None, None))
        self.assertEqual(nv.multi_span({'multi_first_hour': iso(H0), 'last_hour': iso(H0)}), (H0, H0 + 3600))
        self.assertEqual(nv.parse_hour('2026-10-02T20:00Z'), nv.parse_time('2026-10-02T20:00:00Z'))

    def test_own_set(self):
        self.assertIsNone(nv.own_set(None))
        self.assertIsNone(nv.own_set('gemma'))
        self.assertIsNone(nv.own_set(['', 3]))
        self.assertEqual(nv.own_set([GPT, GPT, 'mlx-community/Gemma-3-12b']), {'models': 2, 'gemma': True})


class LoadedTests(unittest.TestCase):
    """Loaded Macs only (Andrew, Oct 3; BK Release's file from 10:28): each row's method, the
    classes' loaded share and when it began, carried to the page; an older file reads as before."""

    LIVE = pathlib.Path(__file__).parent / 'network_view_loaded_fixture.json'

    def make(self, b, now=NOW, **ctx):
        body = b if isinstance(b, bytes) else json.dumps(b).encode()
        v = nv.NetworkView(
            History(':memory:'), None, context=lambda: context(**ctx), transport=Recorder((200, body))
        )
        nc.NetworkCells10m(v.h)
        self.assertTrue(v.refresh(now))
        return v

    @staticmethod
    def model(out, model):
        return next(m for m in out['models'] if m['id'] == model)

    def test_an_older_file_says_nothing_new(self):
        v = self.make(blob())
        out = v.view(NOW)
        self.assertEqual(out['loaded'], {'firstHour': None, 'share': {}})
        g = self.model(out, GEMMA)
        self.assertEqual(set(g['method']), {None})
        self.assertEqual(set(g['loadedMacs']), {None})
        self.assertIsNone(nv.share_for(out))

    def test_each_hours_method_reaches_the_page_and_bad_ones_read_as_unknown(self):
        b = blob()
        series = b['hourly']['series']
        series[0]['method'] = ['legacy'] * 160 + ['loaded'] * 7 + [None]  # M5 Pro|48 gemma
        series[1]['method'] = ['loaded'] * 167  # M5 Pro|all gemma: wrong length
        series[6]['method'] = ['loaded', 'fresh', 3, None] * 42  # M5 Pro|48 FREE
        out = self.make(b).view(NOW)
        g = self.model(out, GEMMA)
        slot = (H0 - out['start']) // 3600
        self.assertEqual(g['method'][slot : slot + 168], ['legacy'] * 160 + ['loaded'] * 7 + [None])
        self.assertIsNone(g['method'][-1])  # the current hour: no row yet
        free = self.model(out, FREE)
        self.assertEqual(free['method'][slot : slot + 4], ['loaded', None, None, None])
        # A malformed list never rejects the file or its numbers.
        self.assertTrue(nv.check(b))
        rows = nv.index(b, 'M5 Pro')['cells'][('M5 Pro|all', GEMMA)]
        self.assertEqual({r['method'] for r in rows.values()}, {None})
        self.assertEqual({r['usdH'] for r in rows.values()}, {0.07})

    def test_loaded_share_for_this_class_its_chip_and_nothing_else(self):
        b = blob()
        b['time']['loaded_first_hour'] = iso(H0 + 160 * 3600)
        b['loaded_share'] = {
            str(C['M5 Pro|48']): 0.49,
            str(C['M5 Pro|all']): 0.5,
            str(C['M5 Pro|64']): 0.6,  # another memory size: not this Mac's
            str(C['M4|32']): 0.7,  # another chip
        }
        out = self.make(b).view(NOW)
        self.assertEqual(out['loaded'], {'firstHour': H0 + 160 * 3600, 'share': {'M5 Pro|48': 0.49, 'M5 Pro|all': 0.5}})
        self.assertEqual(nv.share_for(out), 0.49)
        self.assertEqual(nv.share_for(out, 'M5 Pro|all'), 0.5)
        self.assertIsNone(nv.share_for(out, 'M4|32'))
        # A list aligned with the classes reads the same; bad values are left out.
        aligned = [None] * len(CLASSES)
        aligned[C['M5 Pro|48']] = 0
        aligned[C['M5 Pro|all']] = 1.2
        b['loaded_share'] = aligned
        self.assertEqual(self.make(b).view(NOW)['loaded']['share'], {'M5 Pro|48': 0})
        for odd in (None, 'x', 3, [], {str(C['M5 Pro|48']): True}, {str(C['M5 Pro|48']): float('nan')}, {'x': 0.4}, {str(C['M5 Pro|48']): -0.1}):
            b['loaded_share'] = odd
            self.assertEqual(self.make(b).view(NOW)['loaded']['share'], {}, odd)
        b['time']['loaded_first_hour'] = 'soon'
        self.assertIsNone(self.make(b).view(NOW)['loaded']['firstHour'])

    def test_the_pay_epoch_comes_with_the_view_and_a_bad_one_is_none(self):
        b = blob()
        self.assertIsNone(self.make(b).view(NOW)['payEpoch'])
        b['epoch'] = {'at': iso(H0 + 100 * 3600), 'note': 'x', 'ratio': {}}
        self.assertEqual(self.make(b).view(NOW)['payEpoch'], H0 + 100 * 3600)
        for odd in (None, 'x', 3, [], {}, {'at': 5}, {'at': 'soon'}):
            b['epoch'] = odd
            self.assertIsNone(self.make(b).view(NOW)['payEpoch'], odd)
            self.assertTrue(nv.check(b))  # never rejects the file

    def test_pay_rebase_gives_the_ratios_for_this_macs_class(self):
        b = blob()
        b['epoch'] = {
            'at': iso(H0 + 100 * 3600),
            'ratio': {
                str(C['M5 Pro|48']): {str(M[GEMMA]): 0.4, str(M[GPT]): 0.1},
                str(C['M5 Pro|all']): {str(M[GEMMA]): 0.5, str(M[QWEN38]): 0.6},
            },
            'ratio_model': {str(M[GEMMA]): 0.3, str(M[QWEN38]): 0.2, str(M[NICHE]): 0.7},
        }
        out = nv.pay_rebase(b, 'M5 Pro|48')
        self.assertEqual(out['at'], H0 + 100 * 3600)
        self.assertEqual(out['scaleBefore'], H0 + 100 * 3600)  # no skip_from: all before is scaled
        # Own figure first, then the same chip's all-sizes class, then the model-wide one.
        self.assertEqual(out['models'], {GEMMA: 0.4, GPT: 0.1, QWEN38: 0.6, NICHE: 0.7})
        self.assertEqual(out['default'], 0.4)
        other = nv.pay_rebase(b, 'M4|32')  # no row for this class or its chip: model-wide only
        self.assertEqual(other['models'], {GEMMA: 0.3, QWEN38: 0.2, NICHE: 0.7})
        self.assertEqual(other['default'], 0.3)
        self.assertEqual(self.make(b).pay_rebase('M5 Pro|48'), out)

    def test_pay_rebase_leaves_out_what_is_not_a_measurement_and_is_none_without_an_epoch(self):
        b = blob()
        self.assertIsNone(nv.pay_rebase(b, 'M5 Pro|48'))
        self.assertIsNone(self.make(b).pay_rebase('M5 Pro|48'))
        b['epoch'] = {
            'at': iso(H0),
            'ratio': {
                str(C['M5 Pro|48']): {
                    str(M[GEMMA]): 0.4,
                    str(M[GPT]): float('nan'),
                    str(M[NICHE]): -1,
                    str(M[QWEN38]): 11,
                    '99': 0.5,
                    'x': 0.5,
                },
                '99': {str(M[GEMMA]): 0.5},
                'x': 3,
            },
            'ratio_model': {str(M[GPT]): True, '99': 1},
        }
        out = nv.pay_rebase(b, 'M5 Pro|48')
        self.assertEqual(out['models'], {GEMMA: 0.4})
        for cell in (None, 'x', 'M5 Pro', 3):
            self.assertIsNone(nv.pay_rebase(b, cell))
        for odd in (None, 'x', 3, [], {}, {'at': 5}, {'at': 'soon'}):
            b['epoch'] = odd
            self.assertIsNone(nv.pay_rebase(b, 'M5 Pro|48'), odd)
        b['epoch'] = {'at': iso(H0), 'ratio': 'x', 'ratio_model': [1]}
        self.assertEqual(
            nv.pay_rebase(b, 'M5 Pro|48'),
            {'at': H0, 'models': {}, 'default': None, 'scaleBefore': H0},
        )

    def test_the_stretch_the_file_skips_before_the_epoch_is_not_scaled(self):
        b = blob()
        b['epoch'] = {'at': iso(H0 + 100 * 3600), 'skip_from': iso(H0 + 60 * 3600), 'ratio': {}}
        self.assertEqual(nv.pay_rebase(b, 'M5 Pro|48')['scaleBefore'], H0 + 60 * 3600)
        for odd in ('soon', None, 5, iso(H0 + 200 * 3600)):  # bad, or after the epoch
            b['epoch']['skip_from'] = odd
            self.assertEqual(nv.pay_rebase(b, 'M5 Pro|48')['scaleBefore'], H0 + 100 * 3600, odd)

    def test_a_zero_ratio_is_not_used_the_next_source_stands_in(self):
        b = blob()
        b['epoch'] = {
            'at': iso(H0),
            'ratio': {
                str(C['M5 Pro|48']): {str(M[GEMMA]): 0, str(M[GPT]): 0},
                str(C['M5 Pro|all']): {str(M[GEMMA]): 0.3},
            },
            'ratio_model': {str(M[GPT]): 0.2, str(M[QWEN38]): 0},
        }
        out = nv.pay_rebase(b, 'M5 Pro|48')
        self.assertEqual(out['models'], {GEMMA: 0.3, GPT: 0.2})
        self.assertEqual(out['default'], 0.3)
        b['epoch']['ratio'] = {str(C['M5 Pro|48']): {str(M[GEMMA]): 0}}
        self.assertIsNone(nv.pay_rebase(b, 'M5 Pro|48')['default'])

    def test_a_stand_ins_share_comes_with_its_rows(self):
        b = blob()
        b['loaded_share'] = {str(C['M5 Max|48']): 0.33, str(C['M5 Pro|48']): 0.5}
        out = self.make(b, **StandInViewTests.M4MAX).view(NOW)
        self.assertTrue(self.model(out, GEMMA)['standIn'])  # M5 Max 48 GB's figures
        self.assertEqual(out['loaded']['share'], {'M5 Max|48': 0.33})

    def test_zone_typical_and_several_models_methods(self):
        b = blob()
        b['zones'] = {
            str(C['M5 Pro|48']): {
                str(M[GEMMA]): zone_bins(0.01, 0.03, 0.08, None, None, None, None, None),
                str(M[GPT]): zone_bins(0.01, 0.02, None, None, None, None, None, None),
                str(M[NICHE]): zone_bins(0.02, None, None, None, None, None, None, None),
            },
        }
        b['zones_method'] = {
            str(C['M5 Pro|48']): {str(M[GEMMA]): 'loaded', str(M[GPT]): 'legacy', str(M[NICHE]): 'later'},
            str(C['M5 Max|48']): {str(M[GEMMA]): 'loaded'},
        }
        b['gemma_typical'] = {str(C['M5 Pro|48']): [400, 0.06]}
        b['gemma_typical_method'] = {str(C['M5 Pro|48']): 'legacy'}
        b['multi'] = {str(C['M5 Pro|48']): [{**mrow(False), 'method': 'loaded'}, {**mrow(True), 'method': 'x'}]}
        v = self.make(b, currentModels=[GEMMA, GPT])
        c48 = v.class_zones('M5 Pro|48', NOW)['classes']['M5 Pro|48']
        self.assertEqual(c48['methods'], {GEMMA: 'loaded', GPT: 'legacy'})  # NICHE: not said
        self.assertEqual(c48['typicalMethod'], 'legacy')
        rows = v.view(NOW)['multi']['rows']
        self.assertEqual([(r['gemma'], r['method']) for r in rows], [(False, 'loaded'), (True, None)])
        # Without the fields: no methods, as before.
        del b['zones_method'], b['gemma_typical_method']
        c48 = self.make(b).class_zones('M5 Pro|48', NOW)['classes']['M5 Pro|48']
        self.assertEqual((c48['methods'], c48['typicalMethod']), ({}, None))

    def test_the_live_file_of_oct_3(self):
        """BK Release's live file (built 2026-10-03 16:00 UTC, trimmed to the M4 Pro and M5 Pro
        classes): loaded rows began at 15:00 UTC; most rows are still the earlier count."""
        raw = self.LIVE.read_bytes()
        live = json.loads(raw)
        now = nv.parse_time(live['generated_at']) + 600
        first = nv.parse_time(live['time']['loaded_first_hour'])
        v = self.make(raw, now)
        out = v.view(now)
        # This class, its chip at any memory, and M4 Pro 48 GB, the stand-in for models this
        # class runs too little.
        self.assertEqual(
            out['loaded'],
            {'firstHour': first, 'share': {'M5 Pro|48': 0.49, 'M5 Pro|all': 0.5, 'M4 Pro|48': 0.488}},
        )
        g = self.model(out, GEMMA)
        at = int(first - out['start']) // 3600
        self.assertEqual(g['method'][at - 2 : at + 1], ['legacy', 'legacy', 'loaded'])
        self.assertEqual(g['usdH'][at], 0.076)
        self.assertEqual({x for x in self.model(out, QWEN38)['method'] if x}, {'legacy'})
        zones = v.class_zones('M5 Pro|48', now)['classes']
        self.assertEqual(set(zones['M5 Pro|48']['methods'].values()), {'legacy'})
        self.assertEqual(zones['M5 Pro|48']['typicalMethod'], 'legacy')
        # An M4 Pro 24 GB Mac: no Mac of its class had a model loaded (share 0). GPT-OSS never
        # has room to load there (model_fit), so it is listed as not fitting.
        small = self.make(
            raw, now, cell='M4 Pro|24', chip='Apple M4 Pro', memoryGB=24.0,
            catalog=CATALOG + [QWEN9_ROW], currentModel=None,
        )  # fmt: skip
        out = small.view(now)
        self.assertEqual(out['loaded']['share'], {'M4 Pro|24': 0, 'M4 Pro|all': 0.397})
        self.assertEqual(nv.share_for(out), 0)
        self.assertEqual(self.model(out, GPT), {'id': GPT, 'fits': False, 'why': 'load'})
        # Qwen3.5 9B still fits: its class's own rows (5 hours) are the earlier count, all $0;
        # too few hours for the page, which shows the chip at any memory, the earlier count too.
        rows = nv.index(live, 'M4 Pro')['cells'][('M4 Pro|24', QWEN9)]
        self.assertEqual(len(rows), 5)
        self.assertEqual({r['usdH'] for r in rows.values()}, {0})
        self.assertEqual({r['method'] for r in rows.values()}, {'legacy'})
        q = self.model(out, QWEN9)
        self.assertEqual((q['fits'], q['cls'], q['fallback']), (True, 'M4 Pro|all', True))
        self.assertEqual({x for x in q['method'] if x}, {'legacy'})

    def test_a_switch_figure_discounted_by_the_loaded_share(self):
        self.assertAlmostEqual(nv.discount_by_loaded_share(0.2, 0.49), 0.098)
        self.assertEqual(nv.discount_by_loaded_share(0.2, 0), 0)
        self.assertEqual(nv.discount_by_loaded_share(0, 0.5), 0)
        for usd, share in ((None, 0.5), (0.2, None), (0.2, 1.5), (-1, 0.5), (0.2, True), (float('nan'), 0.5)):
            self.assertIsNone(nv.discount_by_loaded_share(usd, share), (usd, share))
        self.assertIsNone(nv.share_for(None))
        self.assertIsNone(nv.share_for({'cell': 'M5 Pro|48', 'loaded': {'share': {'M5 Pro|48': 'x'}}}))



class LoadChanceTests(unittest.TestCase):
    """The Manager's load chance (b53): the site's per-model loaded share for this Mac's own
    class, used once it has a day of counts; nothing else stands in for it."""

    def blob(self, first=H0, shares=None):
        b = blob()
        b['time']['loaded_model_first_hour'] = iso(first)
        b['time']['loaded_first_hour'] = iso(first)
        b['loaded_share'] = {str(C['M5 Pro|48']): 0.4}
        b['loaded_share_model'] = (
            {
                str(C['M5 Pro|48']): {str(M[GEMMA]): 0.998, str(M[QWEN38]): 0.38},
                str(C['M5 Pro|all']): {str(M[GPT]): 0.9},
                str(C['M5 Max|48']): {str(M[GPT]): 0.7},
            }
            if shares is None
            else shares
        )
        return b

    def test_this_class_per_model_share_only(self):
        b = self.blob()
        got = nv.load_chances(b, 'M5 Pro|48', [GEMMA, QWEN38, GPT, NICHE], NOW)
        # gpt-oss: only chip|all and another chip have one, and the class's 0.4 across models
        # never stands in (it mixes in models that never fit).
        self.assertEqual(got, {GEMMA: 0.998, QWEN38: 0.38})
        self.assertEqual(nv.load_chances(b, 'M4|32', [GEMMA, GPT], NOW), {})

    def test_used_only_after_a_day_of_counts(self):
        day = nv.LOAD_CHANCE_MIN_SECONDS
        self.assertEqual(day, 24 * 3600)
        young = self.blob(first=NOW - day + 3600)
        self.assertEqual(nv.load_chances(young, 'M5 Pro|48', [GEMMA], NOW), {})
        self.assertEqual(nv.load_chances(young, 'M5 Pro|48', [GEMMA], NOW + 3600), {GEMMA: 0.998})
        for first in (None, 'soon', 7):
            b = self.blob()
            b['time']['loaded_model_first_hour'] = first
            self.assertEqual(nv.load_chances(b, 'M5 Pro|48', [GEMMA], NOW), {}, first)

    def test_malformed_values_are_left_out(self):
        cls = str(C['M5 Pro|48'])
        b = self.blob(
            shares={
                cls: {str(M[GEMMA]): 1.2, str(M[QWEN38]): 'x', '99': 0.5, str(M[GPT]): 0},
                '99': {str(M[GEMMA]): 0.5},
                str(C['M5 Pro|64']): [0.5],
            }
        )
        self.assertEqual(nv.model_load_shares(b), {('M5 Pro|48', GPT): 0})
        self.assertEqual(nv.load_chances(b, 'M5 Pro|48', [GEMMA, QWEN38, GPT], NOW), {GPT: 0})
        b['loaded_share_model'] = 'nope'
        self.assertEqual(nv.model_load_shares(b), {})

    def test_the_view_reads_its_current_file_and_never_a_stale_one(self):
        b = self.blob()
        v = nv.NetworkView(
            History(':memory:'), None, context=lambda: context(),
            transport=Recorder((200, json.dumps(b).encode())),
        )  # fmt: skip
        self.assertEqual(v.load_chances('M5 Pro|48', [GEMMA], NOW), {})  # no file yet
        self.assertTrue(v.refresh(NOW))
        self.assertEqual(v.load_chances('M5 Pro|48', [GEMMA, GPT], NOW), {GEMMA: 0.998})
        self.assertEqual(v.load_chances('M5 Pro', [GEMMA], NOW), {})
        self.assertEqual(v.load_chances(None, [GEMMA], NOW), {})
        stale = NOW + nv.ZONES_STALE_SECONDS + 3600
        self.assertEqual(v.load_chances('M5 Pro|48', [GEMMA], stale), {})


if __name__ == '__main__':
    unittest.main()
