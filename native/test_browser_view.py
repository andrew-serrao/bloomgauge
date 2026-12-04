"""View from any browser (browser_view.py; b57-browser-view, personal build only): the switches,
the snapshot's allow-listed shape (no name, host, address or IDs), its size cap, the mirrors of
the app's own words (browser_view_cases.json, shared with lib/browser-view.test.mjs), the token
(never logged, never sent to the phone), the on / new link / off flow with its DELETEs, the
2-minute cadence, failures that never raise, and the routes. Nothing reaches the network: every
send goes through a stub, and urllib's opener fails the test if anything tries the real one."""

import email.message
import json
import logging
import re
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.error
import urllib.request

import browser_view as bv
from collector import Collector, Handler, ThreadingHTTPServer
from history import History

NATIVE = Path(__file__).resolve().parent
CASES = json.loads((NATIVE / 'browser_view_cases.json').read_text())
NOW = 1_791_000_000.0
PEER_NAME = 'Andrew’s Studio'
PEER_URL = 'https://studio-mac.tail1234.ts.net:8443'
INSTALLATION = 'a' * 32
PEER_INSTALLATION = 'b' * 32
DEVICE_KEY = 'c' * 64


def no_network(*args, **kwargs):
    raise AssertionError('the browser view tried the real network')


def report(**over):
    """A My Macs summary (machines.local_summary's keys that matter, plus the private ones)."""
    return {
        'schema': 1,
        'installation': INSTALLATION,
        'deviceKey': DEVICE_KEY,
        'at': NOW - 1,
        'hours': 24,
        'name': 'This Mac',
        'chip': 'Apple M5 Pro',
        'memoryGB': 48.0,
        'models': ['gemma-4-26b-qat-4bit'],
        'modelCount': 1,
        'ready': True,
        'switching': False,
        'recentPaidJobs': 4,
        'reason': None,
        'ratePerHour': 0.0612,
        'knownInferenceUsd': 1.23,
        'earningsFresh': True,
        **over,
    }


def machines(*peers, rate=0.0612):
    rows = [
        {
            'installation': INSTALLATION,
            'name': 'Studio desk',
            'local': True,
            'url': None,
            'status': 'connected',
            'report': report(),
        }
    ]
    rows += peers
    return {'at': NOW, 'machines': rows, 'ratePerHour': rate, 'names': {}}


def peer(status='connected', **over):
    return {
        'installation': PEER_INSTALLATION,
        'name': PEER_NAME,
        'local': False,
        'url': PEER_URL,
        'status': status,
        'report': report(
            installation=PEER_INSTALLATION,
            name=PEER_NAME,
            chip='Apple M4 Max',
            memoryGB=128.0,
            models=['qwen3.5-35b-a3b', 'gemma-4-26b-qat-4bit'],
            modelCount=3,
            recentPaidJobs=0,
            ratePerHour=0.0,
            **over,
        ),
    }


def snap(**over):
    midnight = time.mktime(time.localtime(NOW)[:3] + (0, 0, 0, 0, 0, -1))
    return {
        'at': NOW - 0.5,
        'pulse': {
            'status': 'live',
            'windows': {'1800': {'ratePerHour': 0.0612, 'seconds': 1800}},
            'ruler': {
                'hours': 40,
                'p50': 0.03,
                'p75': 0.05,
                'p90': 0.08,
                'p99Hour': 0.12,
                'gemma': None,
                'cell': 'M5 Pro|48',
            },
        },
        'traffic': {'status': 'live', 'windows': {'60': {'tokensPerSecond': 21.5}}},
        'monitorHours': [
            {'at': midnight - 3600, 'usd': 5.0},  # yesterday: not today
            {'at': midnight, 'usd': 0.25},
            {'at': midnight + 3600, 'usd': 0.5},
        ],
        'servingNow': None,
        **over,
    }


CATALOG = [{'id': 'gemma-4-26b-qat-4bit', 'display_name': 'Gemma 4 26B', 'name': None}]


class Site:
    """The stubbed website: answers by method; every request it got."""

    def __init__(self):
        self.answers = {'PUT': 204, 'DELETE': 204}
        self.requests = []
        self.fail = None

    def __call__(self, method, token, body=None):
        self.requests.append((method, token, json.loads(body) if body else None))
        if self.fail is not None:
            raise self.fail
        return self.answers[method]

    def methods(self):
        return [m for m, _, _ in self.requests]


class FakeCollector:
    def __init__(self, history):
        self.history = history
        self.snapshot = {'at': NOW}


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


def view(history=None, site=None, clock=None, inputs=None, mono=None, **kw):
    """A BrowserView on stubs. One Clock is both the wall clock and the monotonic one unless
    `mono` is given."""
    history = history or History(':memory:')
    collector = FakeCollector(history)
    site = site or Site()
    clock = clock or Clock()
    v = bv.BrowserView(
        collector,
        transport=site,
        inputs=inputs or (lambda c, now, stop: (machines(), snap(), CATALOG)),
        clock=clock,
        monotonic=mono or clock,
        **{'version': '1.36.76', **kw},
    )
    return v, site, clock


class Offline(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(urllib.request, 'build_opener', no_network)
        patcher.start()
        self.addCleanup(patcher.stop)


class SwitchTests(Offline):
    def test_constants_and_the_two_hosts(self):
        # ON in user builds since 1.62 (Andrew, Oct 16); the native copy agrees with
        # lib/browser-view.ts.
        self.assertIs(bv.BROWSER_VIEW, True)
        self.assertIs(bv.PERSONAL_ONLY, False)
        ts = (NATIVE.parent / 'lib/browser-view.ts').read_text()
        self.assertRegex(ts, r'export const BROWSER_VIEW = true as boolean;')
        self.assertEqual(bv.ENDPOINT, 'https://bloomformac.com/api/view/v1')
        self.assertEqual(bv.PAGE_BASE, 'https://bloomgauge.io')
        self.assertIn("PAGE_BASE = 'https://bloomgauge.io'", ts)
        self.assertEqual(bv.SEND_EVERY, 120)

    def test_every_build_has_it_and_the_personal_only_gate_still_works(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / 'product-config.json'
            self.assertTrue(bv.available(config))  # a run from source: no config
            for edition in ('personal', 'free'):  # user builds have it since 1.62
                config.write_text(json.dumps({'edition': edition}))
                self.assertTrue(bv.available(config))
            with mock.patch.object(bv, 'BROWSER_VIEW', False):
                self.assertFalse(bv.available(config))
            with mock.patch.object(bv, 'PERSONAL_ONLY', True):  # the way to go back
                self.assertFalse(bv.available(config))
                config.write_text(json.dumps({'edition': 'personal'}))
                self.assertTrue(bv.available(config))

    def test_a_build_without_it_has_no_switch_and_deletes_a_saved_link(self):
        h = History(':memory:')
        token = 'T' * 43
        h.cache(bv.CACHE_KEY, {'on': True, 'token': token, 'revoke': []})
        with mock.patch.object(bv, 'available', return_value=False):
            v, site, _ = view(h)
        self.assertEqual(v.status(), bv.UNAVAILABLE)
        with self.assertRaises(ValueError):
            v.action({'action': 'set', 'on': True})
        self.assertTrue(v.wanted())
        v.tick()
        self.assertEqual(site.requests, [('DELETE', token, None)])
        self.assertEqual(h.cache(bv.CACHE_KEY), {'on': False, 'token': None, 'revoke': []})
        self.assertFalse(v.wanted())

    def test_the_setup_preview_reads_and_keeps_nothing(self):
        h = History(':memory:')
        v, site, _ = view(h, enabled=False)
        self.assertEqual(v.status(), bv.UNAVAILABLE)
        self.assertFalse(v.wanted())
        self.assertIsNone(h.cache(bv.CACHE_KEY))
        v.tick()
        self.assertEqual(site.requests, [])


class MirrorTests(unittest.TestCase):
    def test_states_match_lib_my_macs(self):
        for case in CASES['states']:
            with self.subTest(case=case):
                state = bv.mac_state(case['status'], case['report'])
                self.assertEqual(state, case['state'])
                self.assertEqual(bv.site_status(state, case['report']), case['site'])
                self.assertIn(case['site'], (*bv.STATUSES, None))

    def test_model_text_matches_the_shared_cases(self):
        # lib/browser-view.test.mjs runs the site's own regex on these texts.
        for case in CASES['models']:
            with self.subTest(case=case):
                text = bv.model_text(case['models'], case['count'], CASES['catalog'])
                self.assertEqual(text, case['text'])
        for case in CASES['chars']:
            self.assertEqual(bv.text_char(case['char']), case['ok'], case)

    def test_zones_match_lib_pulse_ruler(self):
        for case in CASES['zones']:
            with self.subTest(case=case):
                zone = bv.pulse_zone(case['rate'], bv.pulse_ruler(case['ruler']))
                self.assertEqual(zone, case['zone'])

    def test_meter_word_waits_like_the_pulse(self):
        pulse = snap()['pulse']
        self.assertEqual(bv.meter_zone(pulse, True), 'Good')
        self.assertIsNone(bv.meter_zone(pulse, False))  # not connected
        settling = {**pulse, 'windows': {'1800': {'ratePerHour': 0.0612, 'seconds': 300}}}
        self.assertIsNone(bv.meter_zone(settling, True))
        self.assertIsNone(bv.meter_zone({**pulse, 'status': 'paused'}, True))
        quiet = {**pulse, 'windows': {'1800': {'ratePerHour': 0, 'seconds': 1800}}}
        self.assertEqual(bv.meter_zone(quiet, True), 'Quiet')
        # A long request at $0: the meter says "Working on a request", not Quiet.
        self.assertIsNone(bv.meter_zone(quiet, True, {'basis': 'exact', 'since': NOW - 60}))

    def test_today_and_tokens_like_overview(self):
        midnight = time.mktime(time.localtime(NOW)[:3] + (0, 0, 0, 0, 0, -1))
        hours = [
            {'at': midnight - 1, 'usd': 9},
            {'at': midnight, 'usd': 1},
            {'at': NOW + 60, 'usd': 2},
        ]
        self.assertEqual(bv.today_total(hours, NOW), 1)
        self.assertEqual(bv.today_total([], NOW), 0)
        self.assertIsNone(bv.today_total(None, NOW))
        live = {'status': 'live', 'windows': {'60': {'tokensPerSecond': 10}}}
        self.assertEqual(bv.tokens_per_minute(live, True), 600)
        self.assertEqual(bv.tokens_per_hour(live, True), 36000)
        self.assertEqual(bv.tokens_per_hour({**live, 'windows': {'60': {'tokensPerSecond': 0.0004}}}, True), 1)
        self.assertIsNone(bv.tokens_per_hour(live, False))
        self.assertIsNone(bv.tokens_per_minute(live, False))
        self.assertIsNone(bv.tokens_per_minute({**live, 'status': 'warming'}, True))


class SnapshotTests(Offline):
    def test_shape_is_exactly_the_allow_list(self):
        s = bv.build(machines(peer()), snap(), CATALOG, NOW, '1.36.76')
        bv.check(s)
        self.assertEqual(set(s), bv.SHAPE)
        self.assertEqual(set(s['fleet']), bv.FLEET)
        self.assertEqual(s['v'], 1)
        self.assertEqual(s['updatedAt'], int(NOW))
        self.assertIsNone(s['demand'])
        here, other = s['macs']
        for mac in s['macs']:
            self.assertEqual(set(mac), bv.MAC)
        self.assertEqual(
            here,
            {
                'label': 'M5 Pro · 48 GB',
                'status': 'Serving',
                'state': 'Serving',
                'stateDetail': None,
                'model': 'Gemma 4 26B',
                'nowUsdPerHour': 0.0612,
                'todayUsd': None,  # two Macs: the app has no per-Mac today
                'tokensPerMin': 1290,
                'tokensPerHour': 1290 * 60,
                'zone': 'Good',
            },
        )
        self.assertEqual(other['label'], 'M4 Max · 128 GB')
        self.assertEqual(other['status'], 'Idle')
        self.assertEqual(other['model'], 'Qwen 3.5 35B A3B + Gemma 4 26B and 1 more')
        self.assertIsNone(other['tokensPerMin'])
        self.assertIsNone(other['tokensPerHour'])
        self.assertIsNone(other['zone'])
        self.assertIsNone(other['todayUsd'])
        self.assertEqual(
            s['fleet'],
            {'todayUsd': 0.75, 'nowUsdPerHour': 0.0612, 'macsOnline': 2, 'macsServing': 1},
        )

    def test_never_a_name_host_address_or_id(self):
        s = bv.build(machines(peer(), peer('unreachable')), snap(), CATALOG, NOW, '1.36.76')
        body = bv.encode(s).decode()
        for private in (
            PEER_NAME, 'Studio desk', 'This Mac', 'studio-mac', 'ts.net', 'tail1234', PEER_URL,
            INSTALLATION, PEER_INSTALLATION, DEVICE_KEY, 'installation', 'deviceKey', 'account',
            'knownInferenceUsd', 'chip', 'memoryGB', '1.23',
        ):  # fmt: skip
            self.assertNotIn(private, body)
        # A chip string that isn't one is "Other", never echoed.
        self.assertEqual(bv.mac_label('Andrew’s MacBook Pro', 48), 'Other')
        self.assertEqual(bv.mac_label('Apple M5 Pro', None), 'Other')
        self.assertEqual(bv.mac_label('Apple M4', 31.9), 'M4 · 32 GB')
        self.assertEqual(bv.mac_label('Apple M3 Ultra', 512), 'M3 Ultra · 512 GB')

    def test_model_text_the_site_accepts(self):
        odd = [
            {'id': 'a-1b', 'display_name': 'Visit https://spam.example', 'name': None},
            {'id': 'b-2b', 'display_name': 'me@host', 'name': None},
            {'id': 'c-3b', 'display_name': 'box.local model', 'name': None},
        ]
        self.assertEqual(bv.model_text(['a-1b', 'b-2b', 'c-3b'], 3, odd), 'A 1B + B 2B + C 3B')
        self.assertIsNone(bv.model_text([], 0, CATALOG))
        self.assertIsNone(bv.model_text(['x@y.ts.net'], 1, []))
        # Whole names only, never a cut word: the rest go into "and N more".
        long = bv.model_text(['m' * 60 + '-1b', 'n' * 60 + '-2b'], 2, [])
        self.assertEqual(long, 'M' + 'm' * 59 + ' 1B and 1 more')
        self.assertLessEqual(len(long), bv.MODEL_MAX)
        self.assertIsNone(bv.model_text(['m' * 90 + '-1b'], 1, []))
        self.assertEqual(bv.MODEL_MAX, 80)
        for text in ('Andrew’s', 'a & b', 'bell\x07', 'more…', 'x' * 81, 'a@b', 'box.local'):
            self.assertIsNone(bv.clean_text(text), text)
        self.assertEqual(bv.clean_text('tab\there'), 'tab here')  # spaces made one
        self.assertEqual(
            bv.clean_text('  Qwen  3.5 (MoE) × 2 · 9B_x/y-z, a:b+c '),
            'Qwen 3.5 (MoE) × 2 · 9B_x/y-z, a:b+c',
        )

    def test_rows_with_no_state_are_left_out(self):
        # Connecting, a changed identity or no report yet: My Macs shows no state, so not sent.
        rows = machines(peer('connecting'), peer('identity-changed'), peer(), peer('stale'))
        s = bv.build(rows, snap(), CATALOG, NOW, '1.36.76')
        self.assertEqual([m['status'] for m in s['macs']], ['Serving', 'Idle', 'Offline'])
        self.assertEqual((s['fleet']['macsOnline'], s['fleet']['macsServing']), (2, 1))

    def test_state_is_the_apps_own_word_with_its_detail(self):
        # Nightly check Oct 9: `status` (the site's five words) folds these into Offline; `state`
        # and `stateDetail` carry the app's words 1:1 (lib/glossary.ts MAC_STATES).
        def row(status, **report):
            base = {'ready': False, 'switching': False, 'ratePerHour': None, 'models': [], 'at': NOW - 7200}
            return {'status': status, 'report': {**base, **report}}

        cases = [
            (row('connected', reason='by-you'), 'Offline', 'Stopped', 'by you'),
            (row('connected', reason='by-bloomgauge'), 'Starting', 'Stopped', 'by BloomGauge'),
            (row('connected', reason='update'), 'Starting', 'Stopped', 'update'),
            (row('connected'), 'Offline', 'Stopped', None),
            (row('connected', reason='not-running'), 'Offline', 'Not earning', 'not running'),
            (row('connected', ready=True, reason='not-routed', recentPaidJobs=0), 'Idle', 'Idle', None),
            (row('connected', models=['gemma']), 'Starting', 'Loading', None),
            (row('connected', switching=True), 'Starting', 'Switching', None),
            (row('stale'), 'Offline', 'Offline', '2h'),
            (row('stale', at=NOW - 59 * 60), 'Offline', 'Offline', '59m'),
            (row('stale', at=NOW - 3 * 86400), 'Offline', 'Offline', '3d'),
            (row('stale', at=None), 'Offline', 'Offline', None),
            (row('unreachable'), 'Offline', "Can't reach", None),
        ]
        for r, status, state, detail in cases:
            with self.subTest(row=r):
                got = bv.build({'machines': [r]}, snap(), CATALOG, NOW, '1.36.76')
                bv.check(got)
                mac = got['macs'][0]
                self.assertEqual((mac['status'], mac['state'], mac['stateDetail']), (status, state, detail))
                self.assertIn(mac['state'], bv.MAC_STATES)
        # The app's glossary words, 1:1.
        glossary = (NATIVE.parent / 'lib' / 'glossary.ts').read_text()
        block = glossary.split('export const MAC_STATES = [', 1)[1].split('] as const', 1)[0]
        words = tuple(m[0] or m[1] for m in re.findall(r"^\s*(?:'([^']*)'|\"([^\"]*)\"),", block, re.M))
        self.assertEqual(words, bv.MAC_STATES)
        bad = bv.build(machines(), snap(), CATALOG, NOW, '1.36.76')
        bad['macs'][0]['state'] = 'Asleep'
        self.assertRaises(ValueError, bv.check, bad)
        bad['macs'][0].update(state='Stopped', stateDetail='by you via https://x')
        self.assertRaises(ValueError, bv.check, bad)

    def test_alone_this_mac_gets_overviews_today(self):
        s = bv.build(machines(), snap(), CATALOG, NOW, '1.36.76')
        self.assertEqual(s['macs'][0]['todayUsd'], 0.75)
        self.assertEqual(s['fleet']['macsOnline'], 1)

    def test_stale_snapshot_sends_no_live_readings(self):
        s = bv.build(machines(), snap(at=NOW - 120), CATALOG, NOW, '1.36.76')
        self.assertIsNone(s['macs'][0]['tokensPerMin'])
        self.assertIsNone(s['macs'][0]['zone'])
        bv.check(s)

    def test_size_cap_and_at_most_eight_macs(self):
        many = [peer() for _ in range(12)]
        s = bv.build(machines(*many), snap(), CATALOG, NOW, '1.36.76')
        self.assertEqual(len(s['macs']), bv.MAX_MACS)
        body = bv.encode(s)
        self.assertLessEqual(len(body), bv.MAX_BYTES)
        big = json.loads(json.dumps(s))
        for mac in big['macs']:
            mac['model'] = 'M' * 99
        big['macs'] *= 6  # far over: encode drops Macs from the end until it fits
        trimmed = json.loads(bv.encode(big))
        self.assertLessEqual(len(bv.encode(big)), bv.MAX_BYTES)
        self.assertLess(len(trimmed['macs']), len(big['macs']))
        with self.assertRaises(ValueError):
            bv.check(big)  # more than eight Macs

    def test_check_refuses_anything_else(self):
        good = bv.build(machines(), snap(), CATALOG, NOW, '1.36.76')
        bad = [
            lambda s: s.update(extra=1),
            lambda s: s['fleet'].update(name='x'),
            lambda s: s['macs'][0].update(hostname='x'),
            lambda s: s['macs'][0].update(label='Andrew’s Mac'),
            lambda s: s['macs'][0].update(status='Stopped'),
            lambda s: s['macs'][0].update(zone='Hot'),
            lambda s: s['macs'][0].update(model='see https://x.y'),
            lambda s: s['macs'][0].update(nowUsdPerHour=float('nan')),
            lambda s: s['macs'][0].update(todayUsd=-1),
            lambda s: s.update(demand={'model': 'a@b', 'zone': 'Good'}),
            lambda s: s.update(v=2),
            lambda s: s.update(appVersion=None),
            lambda s: s.update(appVersion='dev'),
        ]
        bv.check(good)
        for change in bad:
            s = json.loads(json.dumps(good))
            change(s)
            with self.assertRaises(ValueError):
                bv.check(s)


class FlowTests(Offline):
    def test_on_sends_at_once_then_every_two_minutes(self):
        v, site, clock = view()
        self.assertEqual(v.status()['on'], False)
        status = v.action({'action': 'set', 'on': True})
        self.assertTrue(v.wake.is_set())  # the loop runs the first send right away
        token = v.token
        self.assertRegex(token, r'^[A-Za-z0-9_-]{43}$')
        self.assertEqual(status['link'], 'https://bloomgauge.io/v/' + token)
        self.assertEqual(status['sending'], 'waiting')
        delay = v.tick()
        self.assertEqual(site.methods(), ['PUT'])
        method, sent_token, body = site.requests[0]
        self.assertEqual(sent_token, token)
        bv.check(body)
        self.assertEqual(delay, bv.SEND_EVERY)
        self.assertEqual(v.status()['sending'], 'ok')
        self.assertEqual(v.status()['lastSentAt'], NOW)
        clock.now += 60
        self.assertEqual(v.tick(), 60)
        self.assertEqual(site.methods(), ['PUT'])  # not due yet
        clock.now += 60
        v.tick()
        self.assertEqual(site.methods(), ['PUT', 'PUT'])

    def test_new_link_deletes_the_old_one_first(self):
        v, site, clock = view()
        v.action({'action': 'set', 'on': True})
        v.tick()
        old = v.token
        clock.now += 5
        status = v.action({'action': 'new-link'})
        self.assertNotEqual(v.token, old)
        self.assertEqual(status['link'], 'https://bloomgauge.io/v/' + v.token)
        v.tick()
        self.assertEqual(
            [(m, t) for m, t, _ in site.requests],
            [('PUT', old), ('DELETE', old), ('PUT', v.token)],
        )
        self.assertEqual(v.revoke, [])

    def test_off_sends_one_delete_and_forgets_the_token(self):
        h = History(':memory:')
        v, site, clock = view(h)
        v.action({'action': 'set', 'on': True})
        v.tick()
        token = v.token
        status = v.action({'action': 'set', 'on': False})
        self.assertEqual((status['on'], status['link'], status['sending']), (False, None, None))
        self.assertIsNone(v.token)
        self.assertEqual(v.tick(), bv.IDLE_WAIT)
        self.assertEqual(site.requests[-1], ('DELETE', token, None))
        self.assertEqual(h.cache(bv.CACHE_KEY), {'on': False, 'token': None, 'revoke': []})
        self.assertNotIn(token, json.dumps(h.cache(bv.CACHE_KEY)))
        v.tick()
        self.assertEqual(site.methods(), ['PUT', 'DELETE'])  # once

    def test_a_delete_that_fails_is_tried_again_then_forgotten(self):
        h = History(':memory:')
        v, site, clock = view(h)
        v.action({'action': 'set', 'on': True})
        token = v.token
        v.action({'action': 'set', 'on': False})
        site.answers['DELETE'] = 503
        self.assertEqual(v.tick(), bv.SEND_EVERY)
        self.assertEqual(len(v.revoke), 1)
        # Kept across a relaunch, only to delete it.
        again, site2, _ = view(h, clock=clock)
        self.assertEqual(again.revoke[0]['token'], token)
        self.assertFalse(again.status()['on'])
        site2.answers['DELETE'] = 404  # already gone: done
        again.tick()
        self.assertEqual(again.revoke, [])
        # A day of failures: forgotten without another request.
        v.revoke = [{'token': token, 'since': clock.now}]
        clock.now += bv.REVOKE_FOR
        count = len(site.requests)
        v.tick()
        self.assertEqual(v.revoke, [])
        self.assertEqual(len(site.requests), count)

    def test_failures_never_raise_and_log_one_line_without_the_token(self):
        v, site, clock = view()
        v.action({'action': 'set', 'on': True})
        token = v.token
        logger = logging.getLogger('bloom')
        with self.assertLogs(logger, level='DEBUG') as logs:
            site.fail = urllib.error.URLError('no route to ' + token)  # never logged
            self.assertEqual(v.tick(), bv.SEND_EVERY)
            self.assertEqual(v.status()['sending'], 'failed')
            clock.now += bv.SEND_EVERY
            v.tick()  # the same failure again: no second line
            site.fail = None
            site.answers['PUT'] = 429
            clock.now += bv.SEND_EVERY
            v.tick()
            site.answers['PUT'] = 400
            clock.now += bv.SEND_EVERY
            v.tick()
            self.assertEqual(v.status()['sending'], 'refused')
        self.assertEqual(len(logs.output), 3)
        self.assertIn('no answer', logs.output[0])
        self.assertIn('429', logs.output[1])
        self.assertIn('400', logs.output[2])
        for line in logs.output:
            self.assertNotIn(token, line)
        site.answers['PUT'] = 204
        clock.now += bv.SEND_EVERY
        v.tick()
        self.assertEqual(v.status()['sending'], 'ok')

    def test_a_snapshot_that_cant_be_built_is_skipped_quietly(self):
        def broken(c, now, stop):
            raise RuntimeError('secret ' + 'x' * 43)

        v, site, clock = view(inputs=broken)
        v.action({'action': 'set', 'on': True})
        with self.assertLogs('bloom.browser_view', level='ERROR') as logs:
            self.assertEqual(v.tick(), bv.SEND_EVERY)
        self.assertEqual(site.requests, [])
        self.assertNotIn('secret', logs.output[0])
        self.assertIn('RuntimeError', logs.output[0])

    def test_refusals_show_and_other_answers_try_again(self):
        v, site, clock = view()
        v.action({'action': 'set', 'on': True})
        for status, shown in ((413, 'refused'), (415, 'refused'), (401, 'failed'),
                              (429, 'failed'), (503, 'failed'), (204, 'ok')):  # fmt: skip
            site.answers['PUT'] = status
            clock.now += bv.SEND_EVERY
            v.tick()
            self.assertEqual(v.status()['sending'], shown, status)

    def test_no_app_version_no_put(self):
        v, site, clock = view(version=None)
        v.version = None
        v.action({'action': 'set', 'on': True})
        with self.assertLogs('bloom.browser_view', level='ERROR') as logs:
            self.assertEqual(v.tick(), bv.SEND_EVERY)
            clock.now += bv.SEND_EVERY
            v.tick()
        self.assertEqual(site.requests, [])
        self.assertEqual(len(logs.output), 1)  # one line, not one a tick
        self.assertEqual(v.status()['sending'], 'waiting')

    def test_the_schedule_ignores_clock_changes(self):
        wall, mono = Clock(), Clock(1000.0)
        v, site, _ = view(clock=wall, mono=mono)
        v.action({'action': 'set', 'on': True})
        v.tick()
        wall.now -= 3600  # the clock is set back an hour: no pause
        mono.now += bv.SEND_EVERY
        v.tick()
        wall.now += 86400  # and forward a day: no burst
        self.assertEqual(v.tick(), bv.SEND_EVERY)
        self.assertEqual(site.methods(), ['PUT', 'PUT'])
        mono.now += bv.SEND_EVERY - 1
        self.assertEqual(v.tick(), 1)
        self.assertEqual(site.methods(), ['PUT', 'PUT'])
        # updatedAt is still the wall clock: what the site checks against its own time.
        self.assertEqual(site.requests[-1][2]['updatedAt'], int(NOW - 3600))

    def test_waits_for_the_first_snapshot(self):
        v, site, _ = view()
        v.c.snapshot = None
        v.action({'action': 'set', 'on': True})
        self.assertEqual(v.tick(), bv.FIRST_SNAPSHOT_WAIT)
        self.assertEqual(site.requests, [])

    def test_the_phone_sees_the_state_only(self):
        v, _, _ = view()
        v.action({'action': 'set', 'on': True})
        phone = v.status(remote=True)
        self.assertEqual(phone['on'], True)
        self.assertEqual(phone['canManage'], False)
        self.assertIsNone(phone['link'])
        self.assertNotIn(v.token, json.dumps(phone))
        with self.assertRaises(PermissionError):
            v.action({'action': 'set', 'on': False}, remote=True)
        with self.assertRaises(ValueError):
            v.action({'action': 'set', 'on': 'yes'})
        with self.assertRaises(ValueError):
            v.action({'action': 'new-link', 'token': 'mine'})

    def test_the_token_survives_a_relaunch(self):
        h = History(':memory:')
        v, _, clock = view(h)
        v.action({'action': 'set', 'on': True})
        again, site, _ = view(h, clock=clock)
        self.assertEqual(again.token, v.token)
        again.tick()
        self.assertEqual(site.requests[0][1], v.token)

    def test_loop_stops_on_quit(self):
        v, site, _ = view()
        stop = threading.Event()
        thread = threading.Thread(target=v.loop, args=(stop,), daemon=True)
        thread.start()
        v.action({'action': 'set', 'on': True})
        for _ in range(100):
            if site.requests:
                break
            time.sleep(0.01)
        self.assertEqual(site.methods(), ['PUT'])
        stop.set()
        v.close()
        thread.join(2)
        self.assertFalse(thread.is_alive())

    def test_the_real_transport_sends_only_to_the_endpoint(self):
        calls = []
        with mock.patch.object(bv.site_post, 'send', lambda *a: calls.append(a) or 204):
            self.assertEqual(bv._transport('PUT', 'A' * 43, b'{}'), 204)
            self.assertEqual(bv._transport('DELETE', 'A' * 43), 204)
            with self.assertRaises(ValueError):
                bv._transport('POST', 'A' * 43, b'{}')
            with self.assertRaises(ValueError):
                bv._transport('PUT', 'short', b'{}')
        (m1, url1, body1, h1, t1, ua1), (m2, url2, body2, h2, _, _) = calls
        bearer = {'Authorization': 'Bearer ' + 'A' * 43}
        self.assertEqual(
            (m1, url1, body1, t1, ua1), ('PUT', bv.ENDPOINT, b'{}', bv.TIMEOUT, bv.USER_AGENT)
        )
        self.assertEqual(h1, {**bearer, 'Content-Type': 'application/json'})
        self.assertEqual((m2, url2, body2, h2), ('DELETE', bv.ENDPOINT, None, bearer))

    def test_only_this_module_reads_the_token(self):
        # Diagnostics, problem reports and usage data never read the setting's record.
        for name in ('diagnostics.py', 'support_reports.py', 'usage_reporting.py',
                     'usage_integration.py', 'feature_counts.py', 'bloom_log.py'):  # fmt: skip
            self.assertNotIn('browser-view', (NATIVE / name).read_text(), name)
            self.assertNotIn('browser_view', (NATIVE / name).read_text(), name)


class CollectorTests(Offline):
    def test_a_real_collectors_snapshot_builds_and_passes(self):
        with tempfile.TemporaryDirectory() as root:
            c = Collector(root)
            try:
                c.collect(time.time())
                self.assertIsInstance(c.browser_view, bv.BrowserView)
                inputs = bv.collect_inputs(c, time.time())
                s = bv.build(*inputs, time.time(), '1.36.76')
                bv.check(s)
                self.assertEqual(len(s['macs']), 1)
                self.assertLessEqual(len(bv.encode(s)), bv.MAX_BYTES)
                self.assertNotIn('This Mac', bv.encode(s).decode())
            finally:
                c.close()


class RouteTests(Offline):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / 'index.html').write_text('dashboard')
        self.collector = Collector(self.root)
        self.collector.collect(time.time())
        self.site = Site()
        self.collector.browser_view.transport = self.site
        Handler.collector = self.collector
        Handler.static_root = self.root
        Handler.dev = False
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        )
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.collector.close()
        self.tmp.cleanup()

    def request(self, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            self.base + bv.PATH,
            data=data,
            headers={'Content-Type': 'application/json', **(headers or {})},
            method='POST' if data is not None else 'GET',
        )
        opener = urllib.request.OpenerDirector()
        for handler in (
            urllib.request.HTTPHandler(),
            urllib.request.HTTPDefaultErrorHandler(),
            urllib.request.HTTPErrorProcessor(),
        ):
            opener.add_handler(handler)
        try:
            with opener.open(req, timeout=5) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as error:
            raw = error.read()
            return error.code, json.loads(raw) if raw.startswith(b'{') else None

    def test_get_set_and_refusals(self):
        status, data = self.request()
        self.assertEqual(status, 200)
        self.assertEqual((data['available'], data['on'], data['link']), (True, False, None))
        # Without its own action header: refused.
        self.assertEqual(self.request({'action': 'set', 'on': True})[0], 403)
        status, data = self.request(
            {'action': 'set', 'on': True}, {'X-Bloom-Action': bv.ACTION}
        )
        self.assertEqual(status, 200)
        self.assertTrue(data['on'])
        self.assertRegex(data['link'], r'^https://bloomgauge\.io/v/[A-Za-z0-9_-]{43}$')
        status, data = self.request({'action': 'nope'}, {'X-Bloom-Action': bv.ACTION})
        self.assertEqual(status, 400)
        status, data = self.request({'action': 'set', 'on': False}, {'X-Bloom-Action': bv.ACTION})
        self.assertEqual((status, data['on']), (200, False))

    def test_the_phone_gets_state_only(self):
        handler = mock.Mock(
            path=bv.PATH, collector=self.collector, setup_preview=False, remote_view=True
        )
        handler.headers = email.message.Message()
        self.collector.browser_view.action({'action': 'set', 'on': True})
        self.assertTrue(bv.handle_get(handler, bv.PATH))
        sent = handler.respond_json.call_args.args[0]
        self.assertEqual((sent['on'], sent['link'], sent['canManage']), (True, None, False))
        handler.reset_mock()
        self.assertTrue(bv.handle_post(handler))
        self.assertEqual(handler.respond_json.call_args.args, (bv.MAC_ONLY, 403))
        handler.session_ok.assert_not_called()

    def test_the_link_needs_the_app_windows_cookie(self):
        handler = mock.Mock(
            path=bv.PATH, collector=self.collector, setup_preview=False, remote_view=False
        )
        handler.session_ok.return_value = False
        self.assertTrue(bv.handle_get(handler, bv.PATH))
        handler.session_refused.assert_called_once()
        handler.respond_json.assert_not_called()

    def test_setup_preview_has_no_setting(self):
        handler = mock.Mock(
            path=bv.PATH, collector=self.collector, setup_preview=True, remote_view=False
        )
        self.assertTrue(bv.handle_get(handler, bv.PATH))
        self.assertEqual(handler.respond_json.call_args.args[0], bv.UNAVAILABLE)
        self.assertFalse(bv.handle_get(handler, '/api/other'))

    def qr_handler(self, **kw):
        handler = mock.Mock(
            path=bv.QR_PATH, collector=self.collector, setup_preview=False, remote_view=False
        )
        handler.session_ok.return_value = True
        for key, value in kw.items():
            setattr(handler, key, value)
        return handler

    def test_the_qr_code_is_the_link_on_the_mac_only(self):
        # Off: no link, no code.
        handler = self.qr_handler()
        self.assertTrue(bv.handle_get(handler, bv.QR_PATH))
        handler.send_error.assert_called_once_with(404)
        view = self.collector.browser_view
        view.action({'action': 'set', 'on': True})
        link = view.status()['link']
        done = mock.Mock(stdout=b'\x89PNG-bytes')
        with mock.patch.object(bv.subprocess, 'run', return_value=done) as run:
            handler = self.qr_handler()
            self.assertTrue(bv.handle_get(handler, bv.QR_PATH))
        self.assertEqual(run.call_args.args[0][1], link)
        handler.send_response.assert_called_once_with(200)
        handler.wfile.write.assert_called_once_with(b'\x89PNG-bytes')
        sent = {call.args[0]: call.args[1] for call in handler.send_header.call_args_list}
        self.assertEqual(sent['Content-Type'], 'image/png')
        self.assertEqual(sent['Cache-Control'], 'no-store')
        # The phone, the setup preview and a window without the cookie never get it.
        for kw in ({'remote_view': True}, {'setup_preview': True}):
            handler = self.qr_handler(**kw)
            with mock.patch.object(bv.subprocess, 'run') as run:
                self.assertTrue(bv.handle_get(handler, bv.QR_PATH))
            run.assert_not_called()
            handler.send_error.assert_called_once_with(404)
        handler = self.qr_handler()
        handler.session_ok.return_value = False
        with mock.patch.object(bv.subprocess, 'run') as run:
            self.assertTrue(bv.handle_get(handler, bv.QR_PATH))
        run.assert_not_called()
        handler.session_refused.assert_called_once()
        # The helper missing (a run from source): 503, no crash.
        handler = self.qr_handler()
        with mock.patch.object(bv.subprocess, 'run', side_effect=OSError):
            self.assertTrue(bv.handle_get(handler, bv.QR_PATH))
        handler.send_error.assert_called_once_with(503)


if __name__ == '__main__':
    unittest.main()
