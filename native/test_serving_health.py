"""Beta 54: OpenRouter's status for Darkbloom's endpoint per model (serving_health.py).

The reader (fresh, stale, null, missing, schema, ISO and epoch times, the pair rule, hysteresis,
a failed fetch keeping the last good reading until it is stale, the release switch), the stall
ladder's wait (restart and escape held, the test request and the Manager's exit not, the window
after an episode), StallControl's tick and its one calm notice, and a replay of Sun Oct 4's three Qwen3.8 episodes (serving_health_oct4_fixture.json: Darkbloom's rows
of BK Strategy Lab's OpenRouter poll). G11's side is test_guardian_serving_health (private).
Nothing here reaches bloomformac.com: every fetch is a stub.
"""

import json
import pathlib
import random
import threading
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock

import manager
import serving_health as sh
import stall_control
from history import History
from optimizer_store import OptimizerStore
from test_stall_recovery import FakeStore

FIXTURE = json.loads(
    (pathlib.Path(__file__).resolve().parent / 'serving_health_oct4_fixture.json').read_text()
)
QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp'
GEMMA = 'gemma-4-26b-qat-4bit'
PAIR = '@combo:["%s","%s"]' % tuple(sorted((GEMMA, QWEN)))
NOW = 1791124320.0  # Sun Oct 4 2026 09:32 CDT: OpenRouter's third Qwen3.8 mark
M = 60


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def entry(status=0, up30m=99.5, read_at=None, since=None, up5m=99.0):
    return {
        'or_slug': 'x/y',
        'status': status,
        'up5m': up5m,
        'up30m': up30m,
        'up1d': 99.0,
        'read_at': read_at,
        'degraded_since': since,
        'ok': status == 0 and (up30m is None or up30m >= 95),
    }


def doc(read_at, models, schema=1):
    return {'schema': schema, 'read_at': read_at, 'source': 'openrouter', 'models': models}


def reader(**kw):
    return sh.ServingHealth(rng=random.Random(7), **kw)


class Stub:
    """A transport that answers from a list (status, body or exception) and records nothing."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, req):
        self.requests.append(req)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, body = answer
        return status, None if body is None else json.dumps(body).encode()


class TimeTests(unittest.TestCase):
    def test_iso_and_epoch_are_both_read(self):
        t = 1791124320.0
        for value in (
            t,
            int(t),
            t * 1000,  # milliseconds
            str(int(t)),
            iso(t),
            '2026-10-04T14:32:00.000Z',
            '2026-10-04T14:32:00+00:00',
            '2026-10-04T09:32:00-05:00',
            '2026-10-04 14:32:00',  # no offset: UTC
        ):
            with self.subTest(value=value):
                self.assertAlmostEqual(sh.parse_time(value), t)
        self.assertAlmostEqual(sh.parse_time('2026-10-04T14:32:00.25Z'), t + 0.25)
        for bad in (None, True, '', 'soon', '2026-13-04T00:00:00Z', [], float('nan'), 'x' * 80):
            with self.subTest(bad=bad):
                self.assertIsNone(sh.parse_time(bad))


class ReaderTests(unittest.TestCase):
    def test_the_rules(self):
        cases = (
            ('normal', entry(), 'ok'),
            ('degraded', entry(status=-2, up30m=93.6), 'unhealthy'),
            ('another bad status', entry(status=-1, up30m=99.9), 'unhealthy'),
            ('low uptime, status 0', entry(up30m=94.9), 'unhealthy'),
            ('uptime exactly 95', entry(up30m=95.0), 'ok'),
            ('up30m null: status counts', entry(up30m=None), 'ok'),
            ('up30m null and degraded', entry(status=-2, up30m=None), 'unhealthy'),
            ('status null', entry(status=None, up30m=50.0), 'unknown'),
            ('status not a number', entry(status='degraded'), 'unknown'),
        )
        for name, e, want in cases:
            with self.subTest(name):
                r = reader()
                self.assertTrue(r.ingest(doc(NOW, {QWEN: {**e, 'read_at': NOW}}), NOW))
                self.assertEqual(r.state(QWEN, NOW + 60), want)

    def test_stale_future_missing_or_wrong_schema_is_unknown_never_a_hold(self):
        r = reader()
        r.ingest(doc(NOW, {QWEN: entry(status=-2, read_at=NOW)}), NOW)
        self.assertEqual(r.state(QWEN, NOW + 15 * M), 'unhealthy')
        self.assertEqual(r.state(QWEN, NOW + 15 * M + 1), 'unknown')  # the file is stale
        self.assertEqual(r.state(GEMMA, NOW), 'unknown')  # not in the file
        self.assertEqual(r.state(None, NOW), 'unknown')
        self.assertEqual(r.state('', NOW), 'unknown')
        self.assertIsNone(r.view(GEMMA, NOW))
        # The model's own reading is old while the file is new (the site's last good copy).
        r = reader()
        r.ingest(doc(NOW, {QWEN: entry(status=-2, read_at=NOW - 16 * M)}), NOW)
        self.assertEqual(r.state(QWEN, NOW), 'unknown')
        # Far in the future of this Mac's clock: not trusted.
        r = reader()
        r.ingest(doc(NOW + 6 * M, {QWEN: entry(status=-2, read_at=NOW + 6 * M)}), NOW)
        self.assertEqual(r.state(QWEN, NOW), 'unknown')
        # No read_at anywhere.
        r = reader()
        r.ingest(doc(None, {QWEN: entry(status=-2)}), NOW)
        self.assertEqual(r.state(QWEN, NOW), 'unknown')
        # A file of another schema, or not a file at all, is refused: the last good one stays.
        r = reader()
        r.ingest(doc(NOW, {QWEN: entry(status=-2, read_at=NOW)}), NOW)
        for bad in (doc(NOW, {QWEN: entry()}, schema=2), {'schema': 1}, [], None, 'x'):
            self.assertFalse(r.ingest(bad, NOW + 60))
        self.assertEqual(r.state(QWEN, NOW + 60), 'unhealthy')
        # A model the next file no longer lists is unknown at once.
        r.ingest(doc(NOW + 300, {GEMMA: entry(read_at=NOW + 300)}), NOW + 300)
        self.assertEqual(r.state(QWEN, NOW + 300), 'unknown')

    def test_iso_and_epoch_read_at_in_the_file(self):
        times = ((iso(NOW), iso(NOW)), (NOW, iso(NOW)), (iso(NOW), NOW * 1000), (NOW, None))
        for top, own in times:
            with self.subTest(top=top, own=own):
                r = reader()
                r.ingest(doc(top, {QWEN: entry(status=-2, read_at=own)}), NOW)
                self.assertEqual(r.state(QWEN, NOW + 14 * M), 'unhealthy')
                self.assertEqual(r.state(QWEN, NOW + 16 * M), 'unknown')
                self.assertAlmostEqual(r.view(QWEN, NOW)['readAt'], NOW)

    def feed(self, r, at, status, up30m=90.0, own=None, since=None):
        r.ingest(doc(at, {QWEN: entry(status, up30m, own if own is not None else at, since)}), at)

    def test_back_to_ok_only_after_two_healthy_readings(self):
        r = reader()
        self.feed(r, NOW, -2, since=iso(NOW - 120))
        self.assertEqual(r.view(QWEN, NOW)['degradedSince'], NOW - 120)  # the site's, when given
        self.feed(r, NOW + 600, 0, 99.0)
        self.assertEqual(r.state(QWEN, NOW + 600), 'unhealthy')  # one healthy reading
        # The site republishing the same OpenRouter reading (same model read_at) doesn't count.
        self.feed(r, NOW + 900, 0, 99.0, own=NOW + 600)
        self.assertEqual(r.state(QWEN, NOW + 900), 'unhealthy')
        self.assertIsNone(r.ended_episode(QWEN, NOW + 900))
        self.feed(r, NOW + 1200, 0, 99.0)
        self.assertEqual(r.state(QWEN, NOW + 1200), 'ok')
        self.assertEqual(
            r.ended_episode(QWEN, NOW + 1200),
            {'model': QWEN, 'since': NOW - 120, 'end': NOW + 1200},
        )
        self.assertIsNone(r.ended_episode(QWEN, NOW + 1200 + sh.ENDED_SECONDS + 1))
        # A bad reading between the two healthy ones starts the count over.
        r = reader()
        self.feed(r, NOW, -2)
        self.feed(r, NOW + 600, 0, 99.0)
        self.feed(r, NOW + 1200, 0, 94.0)
        self.feed(r, NOW + 1800, 0, 99.0)
        self.assertEqual(r.state(QWEN, NOW + 1800), 'unhealthy')
        self.assertEqual(r.view(QWEN, NOW + 1800)['degradedSince'], NOW)  # no site time: first seen
        self.feed(r, NOW + 2400, 0, 99.0)
        self.assertEqual(r.state(QWEN, NOW + 2400), 'ok')
        # A status null in between is no evidence either way: unknown, and the latch stays.
        r = reader()
        self.feed(r, NOW, -2)
        self.feed(r, NOW + 600, None)
        self.assertEqual(r.state(QWEN, NOW + 600), 'unknown')
        self.feed(r, NOW + 1200, 0, 99.0)
        self.assertEqual(r.state(QWEN, NOW + 1200), 'unhealthy')
        # A long gap drops the latch: one healthy reading an hour later is ok.
        r = reader()
        self.feed(r, NOW, -2)
        self.feed(r, NOW + 3601, 0, 99.0)
        self.assertEqual(r.state(QWEN, NOW + 3601), 'ok')

    def test_a_pair_is_unhealthy_if_any_member_is_ok_only_if_all_are(self):
        def pair(q, g):
            r = reader()
            files = {k: {**v, 'read_at': NOW} for k, v in ((QWEN, q), (GEMMA, g)) if v}
            r.ingest(doc(NOW, files), NOW)
            return r.state(PAIR, NOW), (r.view(PAIR, NOW) or {}).get('model')

        self.assertEqual(pair(entry(-2), entry()), ('unhealthy', QWEN))
        self.assertEqual(pair(entry(), entry(up30m=80.0)), ('unhealthy', GEMMA))
        # A missing member can't clear it.
        self.assertEqual(pair(entry(-2), None), ('unhealthy', QWEN))
        self.assertEqual(pair(entry(), entry()), ('ok', QWEN))  # the first member
        self.assertEqual(pair(entry(), None)[0], 'unknown')
        self.assertEqual(pair(entry(), entry(status=None)), ('unknown', GEMMA))

    def test_hysteresis_is_kept_only_for_listed_or_latched_models(self):
        r = reader()
        r.ingest(doc(NOW, {QWEN: entry(-2, read_at=NOW), GEMMA: entry(read_at=NOW)}), NOW)
        self.assertEqual(set(r.track), {QWEN, GEMMA})
        r.ingest(doc(NOW + 300, {'other': entry(read_at=NOW + 300)}), NOW + 300)
        self.assertEqual(set(r.track), {QWEN, 'other'})  # Qwen latched: kept; Gemma dropped
        r.ingest(doc(NOW + 600, {QWEN: entry(0, 99.0, NOW + 600)}), NOW + 600)
        self.assertEqual(r.state(QWEN, NOW + 600), 'unhealthy')  # its latch survived the gap
        self.assertEqual(set(r.track), {QWEN})

    def test_view_for_copy(self):
        r = reader()
        r.ingest(doc(NOW, {QWEN: entry(-2, 93.64, NOW)}), NOW)
        self.assertEqual(
            r.view(QWEN, NOW + 60),
            {'state': 'unhealthy', 'status': -2, 'up30m': 93.64, 'degradedSince': NOW,
             'clearedAt': None, 'readAt': NOW, 'model': QWEN},  # fmt: skip
        )
        r.ingest(doc(NOW + 300, {QWEN: entry(0, 99.0, NOW + 300)}), NOW + 300)
        self.assertEqual(r.view(QWEN, NOW + 300)['degradedSince'], NOW)  # still in the episode

    def test_words(self):
        view = {'state': 'unhealthy', 'status': -2, 'up30m': 93.6, 'degradedSince': NOW}
        view['model'] = QWEN
        at = sh.clock_time(NOW)
        self.assertEqual(at, manager.clock(NOW))  # '9:32 AM', as the notices' '(at ...)' suffix
        self.assertEqual(
            sh.notice_text(view),
            'OpenRouter has marked Darkbloom’s Qwen 3.8 27B MTP as degraded since %s, so it is '
            'sending fewer requests. BloomGauge is waiting rather than restarting Darkbloom. '
            'Nothing on this Mac needs fixing.' % at,
        )
        # The catalog's display name where the app has it.
        catalog = [{'id': QWEN, 'display_name': 'Qwen 3.8 27B'}, {'id': GEMMA, 'name': GEMMA}]
        self.assertTrue(sh.notice_text(view, catalog).startswith(
            'OpenRouter has marked Darkbloom’s Qwen 3.8 27B as degraded'))  # fmt: skip
        self.assertEqual(sh.label(GEMMA, catalog), 'Gemma 4 26B')  # no better name: id_label
        self.assertEqual(sh.label(QWEN, None), 'Qwen 3.8 27B MTP')
        # The app's names (lib/model-label.ts idLabel/modelName), one per model.
        for model, name in (
            ('qwen3.5-35b-a3b', 'Qwen 3.5 35B A3B'),
            ('gpt-oss-20b', 'GPT-OSS 20B'),
            ('qwen3.6-35b-a3b-vl-mtp-mxfp8', 'Qwen 3.6 35B A3B VL MTP'),
            ('Qwen3.5-9B', 'Qwen 3.5 9B'),
        ):
            self.assertEqual(sh.label(model), name)
        # Every id in the shared cases reads the same here and in lib/model-label.ts idLabel.
        with open(pathlib.Path(__file__).with_name('model_label_cases.json'), encoding='utf-8') as f:
            for model, name in json.load(f)['cases']:
                self.assertEqual(sh.id_label(model), name, model)
        # A catalog name is spaced like optimizer.spaced_catalog and lib/model-label.ts modelName.
        self.assertEqual(sh.label('x', [{'id': 'x', 'display_name': 'Qwen3.5 9B'}]), 'Qwen 3.5 9B')
        # Only an unhealthy view has words.
        for state in ('ok', 'unknown', None):
            self.assertIsNone(sh.describe({**view, 'state': state}))
            self.assertIsNone(sh.notice_text({**view, 'state': state}))
        self.assertIsNone(sh.describe(None))
        low = sh.describe({**view, 'status': 0, 'up30m': 87.9})
        self.assertIn('answering only 87% of its requests over the last 30 minutes', low)
        for text in (sh.notice_text(view), low, sh.describe({**view, 'degradedSince': None})):
            self.assertNotIn('alarm', text.lower())
            self.assertNotIn('your Mac', text)
            self.assertNotIn('Terminal', text)
            self.assertNotIn('darkbloom ', text.lower().replace('darkbloom’', ''))


class FetchTests(unittest.TestCase):
    def test_a_failed_fetch_keeps_the_last_good_reading_until_it_is_stale(self):
        good = doc(iso(NOW), {QWEN: entry(-2, 90.0, iso(NOW))})
        stub = Stub((200, good), OSError('offline'), (500, None), (200, None), (200, {'schema': 9}))
        r = reader(transport=stub)
        self.assertTrue(r.refresh(NOW))
        for i, error in enumerate(('unavailable', 'http', 'http', 'invalid'), 1):
            self.assertFalse(r.refresh(NOW + i * 60))
            self.assertEqual(r.status(NOW + i * 60)['error'], error)
        self.assertEqual(r.state(QWEN, NOW + 15 * M), 'unhealthy')
        self.assertEqual(r.state(QWEN, NOW + 16 * M), 'unknown')
        self.assertEqual(r.status(NOW)['fetchedAt'], NOW)
        # Every request was the same fixed GET: no query, no body, only the fixed headers.
        for req in stub.requests:
            self.assertEqual(req.full_url, sh.ENDPOINT)
            self.assertIsNone(req.data)
            self.assertEqual(req.get_method(), 'GET')
            self.assertEqual({k.lower(): v for k, v in req.header_items()},
                             {k.lower(): v for k, v in sh.HEADERS.items()})  # fmt: skip

    def test_polling_every_five_minutes_with_jitter_and_slower_before_the_site_serves_it(self):
        r = reader(transport=Stub((200, doc(NOW, {})), (404, None), (503, None)))
        first = r.due(NOW)
        self.assertTrue(NOW <= first <= NOW + sh.FIRST_JITTER)
        r.refresh(NOW)
        poll = NOW + sh.POLL_SECONDS
        self.assertTrue(poll - sh.POLL_JITTER <= r.due(NOW) <= poll + sh.POLL_JITTER)
        for t in (NOW + 300, NOW + 600):
            r.refresh(t)
            self.assertEqual(r.status(t)['error'], 'not_ready')
            self.assertGreaterEqual(r.due(t), t + sh.NOT_READY_SECONDS - sh.POLL_JITTER)

    def test_the_loop_runs_until_stopped(self):
        stop = threading.Event()
        clock = [NOW]
        stub = Stub(*[(200, doc(NOW, {QWEN: entry(read_at=NOW)}))] * 3)

        def answer(req):
            out = Stub.__call__(stub, req)
            if not stub.answers:
                stop.set()
            clock[0] += 400
            return out

        r = sh.ServingHealth(transport=answer, clock=lambda: clock[0], rng=random.Random(1))
        def wait(seconds):
            clock[0] += seconds

        with mock.patch.object(stop, 'wait', side_effect=wait):
            r.loop(stop)
        self.assertEqual(len(stub.requests), 3)

    def test_the_real_transport_refuses_any_other_request(self):
        import urllib.request

        for req in (
            urllib.request.Request(sh.ENDPOINT + '?mac=1'),
            urllib.request.Request(sh.ENDPOINT, data=b'x'),
            urllib.request.Request('https://example.com/'),
        ):
            with self.assertRaises(ValueError):
                sh._transport(req)

    def test_the_release_switch(self):
        """False: release and beta builds neither fetch nor hold; personal builds and runs from
        source still do (guardian_heartbeat.override_allowed)."""
        self.assertIs(sh.SERVING_HEALTH_ENABLED, True)
        with mock.patch.object(sh, 'SERVING_HEALTH_ENABLED', False), mock.patch.object(
            sh, '_build_allows', False
        ):
            r = reader(transport=Stub())
            self.assertFalse(r.enabled)
            self.assertEqual(r.due(NOW), float('inf'))
            r.ingest(doc(NOW, {QWEN: entry(-2, read_at=NOW)}), NOW)
            self.assertEqual(r.state(QWEN, NOW), 'unknown')
        with mock.patch.object(sh, 'SERVING_HEALTH_ENABLED', False), mock.patch.object(
            sh, '_build_allows', True
        ):
            self.assertTrue(reader().enabled)
        self.assertFalse(reader(network_enabled=False).enabled)  # the app's network setting


def unhealthy_reader(now=NOW, model=QWEN):
    r = reader()
    r.jitter = 0.0
    r.ingest(doc(now, {model: entry(-2, 90.0, now)}), now)
    return r


def result(step, trigger='peers', model=QWEN, start=NOW - 30 * M):
    return {
        'step': step,
        'status': 'stalled',
        'trigger': trigger,
        'model': model,
        'reason': 'No work reached this Mac.',
        'episodeStart': start,
    }


class StallWaitTests(unittest.TestCase):
    def test_a_repeat_test_request_keeps_its_marker_for_g11(self):  # 58
        import stall_recovery

        self.assertEqual(sh.REPEAT_WORDS, stall_recovery.REPEAT_PROBE_WORDS)
        health = unhealthy_reader()
        r = {**result('probe'), 'waiting': 'restart', 'restartAt': NOW + 600,
             'reason': 'Peers. ' + sh.REPEAT_WORDS + ' No work.'}  # fmt: skip
        held = sh.stall_wait(r, health, NOW + 60)
        self.assertEqual(held['step'], 'probe')
        self.assertTrue(held['reason'].startswith(sh.REPEAT_WORDS + ' OpenRouter'))
        first = sh.stall_wait({**r, 'reason': 'No work.'}, health, NOW + 60)
        self.assertNotIn(sh.REPEAT_WORDS, first['reason'])

    def test_restart_and_escape_wait_while_openrouter_has_the_model_marked(self):
        health = unhealthy_reader()
        for step in ('restart', 'escape'):
            with self.subTest(step):
                held = sh.stall_wait(result(step), health, NOW + 60, holds_escape=True)
                self.assertIsNone(held['step'])
                self.assertEqual(held['servingHealth']['model'], QWEN)
                self.assertIn('OpenRouter has marked Darkbloom’s Qwen 3.8 27B', held['reason'])
                self.assertIn('Not restarting' if step == 'restart' else 'Not switching models',
                              held['reason'])  # fmt: skip
        # A pair with an unhealthy member waits too.
        self.assertIsNone(sh.stall_wait(result('restart', model=PAIR), health, NOW + 60)['step'])
        # Leaving stays allowed: the escape is held only where it would become a hold anyway.
        self.assertEqual(sh.stall_wait(result('escape'), health, NOW + 60), result('escape'))

    def test_what_still_goes(self):
        health = unhealthy_reader()
        for r in (
            result('probe'),  # the test request: free, and it shows whether routing works
            result('escape', trigger='drought'),  # the Manager's exit: leaving is allowed
            result('restart', trigger='user'),  # you asked for it
            result('restart', trigger='base'),  # B23: Darkbloom's eligibility, not OR's traffic
            result('hold'),
            result(None),
            result('restart', model=GEMMA),  # another model
        ):
            with self.subTest(step=r['step'], trigger=r['trigger'], model=r['model']):
                self.assertEqual(sh.stall_wait(r, health, NOW + 60), r)
        self.assertEqual(sh.stall_wait(result('restart'), None, NOW), result('restart'))
        broken = SimpleNamespace(state=Mock(side_effect=RuntimeError('x')))
        self.assertEqual(sh.stall_wait(result('restart'), broken, NOW), result('restart'))
        # The fetch thread cleared it between readings: the view says ok, so nothing is held
        # (adversary re-review: describe() is None then, and 'None + str' used to raise).
        cleared = SimpleNamespace(
            state=Mock(return_value=sh.UNHEALTHY),
            view=Mock(return_value={'state': 'ok', 'model': QWEN, 'status': 0, 'up30m': 99.0}),
            ended_episode=Mock(return_value=None),
        )
        self.assertEqual(sh.stall_wait(result('restart'), cleared, NOW + 60), result('restart'))

    def test_ok_or_unknown_holds_nothing(self):
        r = reader()
        r.ingest(doc(NOW, {QWEN: entry(read_at=NOW)}), NOW)
        self.assertEqual(sh.stall_wait(result('restart'), r, NOW + 60), result('restart'))
        stale = unhealthy_reader()
        self.assertEqual(sh.stall_wait(result('restart'), stale, NOW + 16 * M), result('restart'))

    def test_after_an_episode_a_silence_from_before_its_end_waits_ten_minutes_plus_jitter(self):
        health = unhealthy_reader()
        for i in (1, 2):
            health.ingest(doc(NOW + i * 600, {QWEN: entry(0, 99.0, NOW + i * 600)}), NOW + i * 600)
        end = NOW + 1200
        self.assertEqual(health.state(QWEN, end), 'ok')
        health.jitter = 90.0
        held = sh.stall_wait(result('restart'), health, end + 600 + 89)
        self.assertIsNone(held['step'])
        self.assertEqual(held['servingEnded']['end'], end)
        self.assertIn('Not restarting yet', held['reason'])
        self.assertEqual(sh.stall_wait(result('restart'), health, end + 690), result('restart'))
        later = result('restart', start=end + 60)  # work stopped after it ended: not held
        self.assertEqual(sh.stall_wait(later, health, end + 120), later)
        probe = result('probe')
        self.assertEqual(sh.stall_wait(probe, health, end + 60), probe)


class TickTests(unittest.TestCase):
    """StallControl.tick: the restart waits, one calm notice per episode, the Manager can still
    leave, and the restart goes once the model is healthy again."""

    def setUp(self):
        self.h = History(':memory:')
        OptimizerStore(self.h)
        self.store = FakeStore(self.h)
        self.health = unhealthy_reader()
        self.o = SimpleNamespace(
            store=self.store,
            home='/tmp',
            lock=threading.RLock(),
            detail='',
            last_demand_decision=None,
            tracking=lambda raw, now, cleared=True: {'counting': True},
            dispatch_stall_restart=Mock(return_value=True),
            serving_health=self.health,
        )
        self.control = stall_control.StallControl(
            self.o, keychain=lambda: None, route=Mock(), local=Mock()
        )
        self.live = {'account': 'acct', 'device': 'mac'}
        self.next = result('restart')
        self.control.evaluate = lambda *a, **k: dict(self.next)

    def tearDown(self):
        self.h.close()

    def tick(self, now, settings=None):
        raw = {'advertised_models': [QWEN], 'started_at': NOW - 3600}
        return self.control.tick(
            now, settings or {'mode': 'demand'}, self.live, raw, QWEN, [], {}
        )

    def kinds(self):
        return [e[0] for e in self.store.events]

    def test_the_restart_waits_with_one_calm_notice(self):
        self.assertFalse(self.tick(NOW + 60))
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertIsNone(self.control.status['step'])
        self.assertIn('Waiting for OpenRouter', self.control.status['reason'])
        self.assertEqual(self.kinds(), [sh.EVENT_KIND])
        self.assertEqual(self.store.events[0][2], sh.notice_text(self.health.view(QWEN, NOW + 60)))
        for t in (NOW + 120, NOW + 600):
            self.tick(t)
        self.assertEqual(self.kinds(), [sh.EVENT_KIND])  # once per episode
        # After a relaunch (a new StallControl) the activity log still says it went.
        again = stall_control.StallControl(
            self.o, keychain=lambda: None, route=Mock(), local=Mock()
        )
        again.evaluate = self.control.evaluate
        raw = {'advertised_models': [QWEN]}
        again.tick(NOW + 700, {'mode': 'demand'}, self.live, raw, QWEN, [], {})
        self.assertEqual(self.kinds(), [sh.EVENT_KIND])
        # It is pushed as news, not a problem: quiet hours hold it.
        push = Mock()
        push.enqueue_notice.return_value = True
        push.has_event.return_value = False
        self.control.send_pending('acct', 'mac', push, NOW + 120)
        push.enqueue_notice.assert_called_once()
        args, kwargs = push.enqueue_notice.call_args
        self.assertEqual(args[2], sh.NOTICE_TITLE)
        self.assertEqual(kwargs, {'urgent': False})
        self.control.send_pending('acct', 'mac', push, NOW + 180)
        push.enqueue_notice.assert_called_once()

    def test_the_managers_exit_still_goes(self):
        self.next = result('escape', trigger='drought')
        self.next['drought'] = {'since': NOW - 1800, 'level': 'cell', 'peers': 4, 'seconds': 1800}
        trip = {'target': QWEN, 'startedAt': NOW - 3600, 'kind': 'evidence'}
        self.tick(NOW + 60, {'mode': 'demand', 'manager': {'excursion': trip}})
        self.assertEqual(self.kinds(), ['stall-escape'])
        self.assertEqual(self.control.drought(NOW + 60)['model'], QWEN)

    def test_under_the_manager_the_escape_that_would_be_a_hold_waits(self):
        self.next = result('escape')
        self.next['taken'] = ['probe']
        self.tick(NOW + 60)  # Manager on: its escape would be a "stopped trying" hold
        self.assertEqual(self.kinds(), [sh.EVENT_KIND])  # no 'stall-hold'

    def test_in_the_old_demand_mode_the_escape_still_goes(self):
        self.next = result('escape')
        self.tick(NOW + 60, {'mode': 'demand', 'demandPolicy': {'managerStrategy': 0}})
        self.assertEqual(self.kinds(), ['stall-escape'])  # leaving stays allowed
        self.o.dispatch_stall_restart.assert_not_called()
        # Its restart still waits.
        self.store.events.clear()
        self.next = result('restart')
        legacy = {'mode': 'demand', 'demandPolicy': {'managerStrategy': 0}}
        self.assertFalse(self.tick(NOW + 120, legacy))
        self.o.dispatch_stall_restart.assert_not_called()

    def test_a_relaunch_mid_episode_sends_no_second_notice(self):
        """No degraded_since from the site: each reader dates the episode from its own first
        reading, so the relaunch's view has a later 'since' than the first notice."""
        def fresh_reader(t):
            r = reader()
            r.ingest(doc(t, {QWEN: entry(-2, 90.0, t)}), t)
            return r

        self.o.serving_health = fresh_reader(NOW)
        self.tick(NOW + 60)
        self.assertEqual(self.kinds(), [sh.EVENT_KIND])
        later = NOW + 40 * M  # BloomGauge relaunched: a new reader and a new StallControl
        self.o.serving_health = fresh_reader(later)
        self.assertEqual(self.o.serving_health.view(QWEN, later)['degradedSince'], later)
        again = stall_control.StallControl(
            self.o, keychain=lambda: None, route=Mock(), local=Mock()
        )
        again.evaluate = self.control.evaluate
        raw = {'advertised_models': [QWEN]}
        again.tick(later + 60, {'mode': 'demand'}, self.live, raw, QWEN, [], {})
        self.assertEqual(self.kinds(), [sh.EVENT_KIND])
        # Another model's episode is its own.
        self.o.serving_health = unhealthy_reader(later, GEMMA)
        self.next = result('restart', model=GEMMA)
        again.tick(later + 120, {'mode': 'demand'}, self.live, raw, GEMMA, [], {})
        self.assertEqual(self.kinds(), [sh.EVENT_KIND, sh.EVENT_KIND])

    def test_quiet_hours_drop_the_notice(self):
        """The alerts channel refuses it in quiet hours (urgent=False): it is retried only while
        NOTICE_FRESH_SECONDS fresh, then dropped, never sent late."""
        self.tick(NOW + 60)
        push = Mock()
        push.enqueue_notice.return_value = False  # Channel.enqueue_notice: QUIET
        push.has_event.return_value = False
        self.control.send_pending('acct', 'mac', push, NOW + 120)
        self.assertEqual(push.enqueue_notice.call_count, 1)
        self.assertEqual(push.enqueue_notice.call_args[1], {'urgent': False})
        push.enqueue_notice.return_value = True  # quiet hours over, hours later
        late = NOW + 60 + stall_control.NOTICE_FRESH_SECONDS + 1
        self.control.send_pending('acct', 'mac', push, late)
        self.assertEqual(push.enqueue_notice.call_count, 1)

    def test_the_restart_goes_once_the_model_is_healthy_again_and_its_window_passed(self):
        self.next = result('restart', start=NOW - 30 * M)
        for i in (1, 2):
            t = NOW + i * 600
            self.health.ingest(doc(t, {QWEN: entry(0, 99.0, t)}), t)
        end = NOW + 1200
        self.assertFalse(self.tick(end + 60))  # inside the window after it
        self.o.dispatch_stall_restart.assert_not_called()
        self.assertTrue(self.tick(end + sh.AFTER_SECONDS + 1))
        self.o.dispatch_stall_restart.assert_called_once()

    def test_without_a_reader_nothing_changes(self):
        del self.o.serving_health
        self.assertTrue(self.tick(NOW + 60))
        self.assertEqual(self.kinds(), [])


class Oct4ReplayTests(unittest.TestCase):
    """Sun Oct 4: OpenRouter marked Darkbloom's Qwen3.8 degraded 03:52-05:12, 06:12-07:12 and
    from 09:32 (polls every 10 min). The site rebuilds every 5 minutes from the latest poll; the
    app reads it every 5 minutes."""

    POLLS = {m: rows for m, rows in FIXTURE['rows'].items()}
    FIRST = 1791103920  # 03:52, the first -2
    CLEARS = (1791109920, 1791117120)  # 05:32 and 07:32: the second healthy poll after each
    MARKS = (1791103920, 1791112320, 1791124320)  # 03:52, 06:12, 09:32

    def file_at(self, t):
        models = {}
        for model, rows in self.POLLS.items():
            seen = [r for r in rows if r[0] <= t]
            if seen:
                at, status, up5m, up30m, up1d = seen[-1]
                models[model] = {
                    'or_slug': FIXTURE['orSlug'][model],
                    'status': status,
                    'up5m': up5m,
                    'up30m': up30m,
                    'up1d': up1d,
                    'read_at': iso(at),
                    'degraded_since': None,
                    'ok': None,
                }
        return doc(iso(t), models)

    def replay(self):
        r = reader()
        r.jitter = 0.0
        start = self.POLLS[QWEN][0][0] + 30
        end = self.POLLS[QWEN][-1][0] + 60
        out, t = [], start
        while t <= end:
            r.ingest(self.file_at(t), t)
            out.append((t, r.state(QWEN, t), r.state(GEMMA, t), r.ended_episode(QWEN, t)))
            t += 300
        return out, r

    def test_the_three_episodes_and_nothing_else(self):
        steps, r = self.replay()
        spans, open_at = [], None
        for t, qwen, gemma, _ in steps:
            # Gemma: never. Unknown where a poll is missing (two polls 20 min apart go stale).
            self.assertIn(gemma, ('ok', 'unknown'), sh.clock_time(t))
            if qwen == 'unhealthy' and open_at is None:
                open_at = t
            elif qwen != 'unhealthy' and open_at is not None:
                spans.append((open_at, t))
                open_at = None
            self.assertNotEqual(qwen, 'unknown', sh.clock_time(t))
        spans.append((open_at, None))
        self.assertEqual(len(spans), 3)
        for (began, ended), mark in zip(spans, self.MARKS):
            self.assertTrue(mark <= began < mark + 300, (sh.clock_time(began), sh.clock_time(mark)))
        for (_, ended), clear in zip(spans, self.CLEARS):
            self.assertTrue(
                clear <= ended < clear + 300, (sh.clock_time(ended), sh.clock_time(clear))
            )
        ends = sorted({e['end'] for _, _, _, e in steps if e})
        self.assertEqual(ends, list(map(float, self.CLEARS)))

    def test_the_ladder_on_a_quiet_qwen_mac(self):
        """A Qwen3.8 Mac quiet from 04:00: its restart waits through the first episode and the
        10 minutes after it, then may go; the test request is never held."""
        r = reader()
        r.jitter = 0.0
        quiet = 1791104400.0  # 04:00
        decisions = []
        t = quiet
        while t <= self.CLEARS[0] + 1200:
            r.ingest(self.file_at(t), t)
            decisions.append((t, sh.stall_wait(result('restart', start=quiet), r, t)['step']))
            self.assertEqual(sh.stall_wait(result('probe', start=quiet), r, t)['step'], 'probe')
            t += 60
        held = [t for t, step in decisions if step is None]
        free = [t for t, step in decisions if step == 'restart']
        self.assertEqual(min(free), self.CLEARS[0] + sh.AFTER_SECONDS)  # 05:42
        self.assertTrue(all(t < self.CLEARS[0] + sh.AFTER_SECONDS for t in held))


if __name__ == '__main__':
    unittest.main()
