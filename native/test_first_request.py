"""The first paid request after a switch (first_request.py): the confirmations' one line, this
Mac's own history once it has 20 switches in a demand band, and R6's switch-cost wait term."""

import unittest
from types import SimpleNamespace

import excursions as ex
import first_request as fr
import demand_optimizer as do
import test_manager_excursions as tme
from history import History
from model_combinations import selection_key
from optimizer import Optimizer
from optimizer_store import OptimizerStore

NOW = 1_790_000_000.0
GEMMA = 'gemma-4-26b-qat-4bit'
GPT = 'gpt-oss-20b'
QWEN = 'qwen3.5-35b-a3b'
BUSY_TEXT = 'First paid request usually within 2 min; about 1 in 6 switches waits 10+ min.'
QUIET_TEXT = 'First paid request usually within about 5 min; about 1 in 4 waits 10+ min.'
QUEUED_TEXT = 'Requests are waiting for this model: work should start as soon as it’s loaded.'


def live(active=0, queued=0, warm=10):
    return {'active': active, 'queued': queued, 'warm': warm}


def waits(band, seconds):
    """Observations in one band (busy at pressure 0.8, quiet at 0.2)."""
    p = 0.8 if band == 'busy' else 0.2
    return [{'wait': s, 'pressure': p} for s in seconds]


class WordingTests(unittest.TestCase):
    def test_requests_waiting_for_the_model_start_work_as_it_loads(self):
        e = fr.estimate(live(active=2, queued=3, warm=10), None)
        self.assertEqual((e['kind'], e['source'], e['text']), ('queued', 'network', QUEUED_TEXT))
        self.assertEqual(e['queued'], 3)
        # Even a quiet model (0.5 per warm Mac is busy) and even with this Mac's own history.
        own = fr.summarize(waits('quiet', [60] * 30) + waits('busy', [60] * 30))
        e = fr.estimate(live(active=0, queued=1, warm=40), own)
        self.assertEqual((e['kind'], e['text']), ('queued', QUEUED_TEXT))
        # Requests waiting with no warm Mac at all: handed out the moment it loads.
        self.assertEqual(fr.estimate(live(active=0, queued=2, warm=0), None)['kind'], 'queued')

    def test_busy_and_quiet_lines_from_the_networks_switches(self):
        e = fr.estimate(live(active=5, queued=0, warm=10), None)  # 0.5 per warm Mac: busy
        self.assertEqual((e['kind'], e['source'], e['text']), ('busy', 'network', BUSY_TEXT))
        self.assertEqual(e['pressure'], 0.5)
        e = fr.estimate(live(active=4, queued=0, warm=10), None)  # 0.4: quiet
        self.assertEqual((e['kind'], e['source'], e['text']), ('quiet', 'network', QUIET_TEXT))
        # No capacity row, no warm Mac, or no data at all: the quiet line (the longer wait).
        for value in (None, {}, live(active=3, queued=0, warm=0)):
            with self.subTest(value=value):
                e = fr.estimate(value, None)
                self.assertEqual((e['kind'], e['text']), ('quiet', QUIET_TEXT))
                self.assertIsNone(e['pressure'])

    def test_the_demand_bands(self):
        self.assertEqual(fr.pressure(40, 10, 100), 0.5)
        self.assertEqual(fr.pressure(3, None, 2), 1.5)
        self.assertIsNone(fr.pressure(3, 1, 0))
        self.assertIsNone(fr.pressure(3, 1, None))
        self.assertEqual(
            [fr.band(p) for p in (0.5, 0.75, 4.0, 0.4999, 0.0, None, float('nan'))],
            ['busy', 'busy', 'busy', 'quiet', 'quiet', 'quiet', 'quiet'],
        )
        self.assertEqual(
            fr.live_demand({'active_requests': 4, 'queued_requests': 1, 'warm_providers': 9}),
            {'active': 4, 'queued': 1, 'warm': 9},
        )
        self.assertIsNone(fr.live_demand(None))
        self.assertIsNone(fr.live_demand({'id': 'x'}))


class OwnHistoryTests(unittest.TestCase):
    def test_this_macs_own_switches_take_over_at_20_in_the_band(self):
        # 16 quick first jobs and 4 of 15 min: median 1 min, 1 in 5 waits 10+ min.
        busy = [60] * 16 + [900] * 4
        few = fr.summarize(waits('busy', busy[:19]) + waits('quiet', [300] * 30))
        e = fr.estimate(live(active=8, warm=10), few)
        self.assertEqual((e['source'], e['text']), ('network', BUSY_TEXT))
        enough = fr.summarize(waits('busy', busy) + waits('quiet', [300] * 5))
        e = fr.estimate(live(active=8, warm=10), enough)
        self.assertEqual(e['source'], 'mac')
        self.assertEqual(
            e['text'],
            'On this Mac, the first paid request usually comes within about 1 min; '
            'about 1 in 5 switches waits 10+ min.',
        )
        self.assertEqual((e['switches'], e['medianSeconds'], e['slowShare']), (20, 60, 0.2))
        # Each band on its own: 5 quiet switches are too few, so quiet keeps the network's line.
        e = fr.estimate(live(active=1, warm=10), enough)
        self.assertEqual((e['source'], e['text']), ('network', QUIET_TEXT))

    def test_switches_without_a_known_first_job_do_not_count(self):
        s = fr.summarize(waits('busy', [60] * 19 + [None] * 10))
        self.assertEqual(s['busy']['switches'], 19)
        self.assertEqual(fr.estimate(live(active=8, warm=10), s)['source'], 'network')

    def test_the_own_line_in_plain_words(self):
        quick = fr.summarize(waits('quiet', [30] * 24))
        self.assertEqual(
            fr.estimate(live(active=1, warm=10), quick)['text'],
            'On this Mac, the first paid request usually comes within a minute; '
            'none of its last 24 switches waited 10+ min.',
        )
        slow = fr.summarize(waits('quiet', [420] * 8 + [1200] * 12))
        self.assertEqual(
            fr.estimate(live(active=1, warm=10), slow)['text'],
            'On this Mac, the first paid request usually comes within about 20 min; '
            'more than half of its switches wait 10+ min.',
        )
        # Andrew's busy switches (Oct 2): median 1.1 min, 18 of 102 over 10 min.
        andrew = fr.summarize(waits('busy', [69] * 84 + [1500] * 18))
        self.assertEqual(
            fr.estimate(live(active=8, warm=10), andrew)['text'],
            'On this Mac, the first paid request usually comes within about 1 min; '
            'about 1 in 6 switches waits 10+ min.',
        )


class WaitTermTests(unittest.TestCase):
    def test_without_history_the_measured_defaults(self):
        for s in (None, {}, fr.summarize([]), fr.summarize(waits('busy', [60] * 19))):
            with self.subTest(s=s):
                self.assertEqual(fr.wait_seconds(s, 'busy'), 330)  # 5.5 min
                self.assertEqual(fr.wait_seconds(s, 'quiet'), 480)  # 8 min
                self.assertEqual(fr.tail_seconds(s, 'busy'), 330 - 105)
                self.assertEqual(fr.tail_seconds(s, 'quiet'), 480 - 105)
        # The old pooled term stays as named defaults (~11.4 min in all; the starved-home lane's).
        self.assertEqual(fr.DEFAULT_P50_SECONDS, ex.FIRST_JOB_P50_SECONDS)
        self.assertAlmostEqual(ex.FIRST_JOB_TAIL_SECONDS, 578.4, places=1)
        self.assertAlmostEqual(do.FIRST_JOB_SECONDS / 60, 11.4, places=1)
        self.assertEqual(do.FIRST_JOB_DEFAULT_SECONDS, 480)

    def test_with_history_this_macs_own_mean_each_wait_capped_at_an_hour(self):
        # 19 waits of a minute and one of 1.5 h (counted as 1 h): mean (19 x 60 + 3600) / 20.
        s = fr.summarize(waits('busy', [60] * 19 + [5400]) + waits('quiet', [240] * 5))
        self.assertAlmostEqual(fr.wait_seconds(s, 'busy'), (19 * 60 + 3600) / 20)
        self.assertEqual(fr.wait_seconds(s, 'quiet'), 480)  # 5 quiet switches: the default
        # The tail subtracts this Mac's pooled median (25 switches: 60 s), not the default's.
        self.assertEqual(fr.p50_seconds(s), 60)
        self.assertAlmostEqual(fr.tail_seconds(s, 'busy'), (19 * 60 + 3600) / 20 - 60)
        self.assertEqual(fr.tail_seconds(s, 'quiet'), 480 - 60)
        # Never below zero (a Mac whose every first job comes at once).
        fast = fr.summarize(waits('busy', [10] * 20) + waits('quiet', [400] * 20))
        self.assertEqual(fr.tail_seconds(fast, 'busy'), 0.0)

    def test_switch_cost_charges_each_legs_tail_in_its_band(self):
        dead = {QWEN: 179, GEMMA: 115}
        tail = {QWEN: 225, GEMMA: 375}  # QWEN busy, gemma (home) quiet: defaults
        cost = ex.switch_cost(QWEN, 0.2, 0.108, 0.047, 48, GEMMA, dead, 0.01, tail)
        expected = (
            0.2 * ((179 + 225) / 60 + 5) / 60
            + 0.108 * ((115 + 375) / 60 + 5) / 60
            + 2 * 1.0 * 16 / 8640
            + (0.047 + 0.01) * 9 / 60 * (0.108 + 16 / 720)
        )
        self.assertAlmostEqual(cost, expected)
        # No tails (the starved-home lane, an unreadable history): the pooled ~578 s, as before.
        old = ex.switch_cost(QWEN, 0.2, 0.108, 0.047, 48, GEMMA, dead, 0.01)
        self.assertAlmostEqual(
            old - expected,
            (0.2 * (578.4 - 225) + 0.108 * (578.4 - 375)) / 3600,
            places=4,
        )
        self.assertEqual(ex.tail_seconds(QWEN, {QWEN: None}), ex.FIRST_JOB_TAIL_SECONDS)
        self.assertEqual(ex.tail_seconds(QWEN, {QWEN: 0}), 0)

    def test_the_shown_switch_cost_charges_the_band_wait(self):
        base, pred = {'upper': 0.1}, {'lower': 0.3}
        busy = do.earnings_value(base, pred, 73, 330)
        self.assertAlmostEqual(busy['cost'], 0.3 * (73 + 330) / 3600)
        none = do.earnings_value(base, pred, 73)
        self.assertAlmostEqual(none['cost'], 0.3 * (73 + 480) / 3600)

    def test_the_measured_wait_only_ever_lets_more_moves_through(self):
        """Since Oct 6 (excursions.py's one rule) the gain bar is the round trip / 2 h + $0.01/h
        alone: the share-of-home part (ratio >= 2) that bound first is gone, so the wait decides at
        the margin. Every measured tail here (0-375 s) is under the pooled one (~578 s), so the
        honest wait can let a slightly smaller gain through (R6's intent) and never holds back a
        move the pooled wait allowed."""
        let_through = 0
        for home in (0.05, 0.06, 0.08, 0.108, 0.15, 0.25, 0.5):
            for dead in (60, 300, 600):
                for memory in (16, 48, 128):
                    for p_fail in (0.01, 0.047, 0.25):
                        for tail in (0, 225, 375):
                            for i in range(150, 401, 5):
                                predicted = home * i / 100
                                d = {QWEN: dead, GEMMA: dead}
                                t = {QWEN: tail, GEMMA: tail}
                                old = ex.switch_cost(
                                    QWEN, predicted, home, p_fail, memory, GEMMA, d
                                )
                                new = ex.switch_cost(
                                    QWEN, predicted, home, p_fail, memory, GEMMA, d, None, t
                                )
                                gain = predicted - home
                                before = gain >= ex.required_gain(home, old)
                                after = gain >= ex.required_gain(home, new)
                                self.assertTrue(after or not before, (home, dead, memory, p_fail, tail, i))
                                let_through += after and not before
        self.assertGreater(let_through, 0)

    def test_the_managers_evaluation_reads_the_tails_and_decides_the_same(self):
        s = tme.state()
        dead = {QWEN: 179, GEMMA: 115}
        for ratio in (1.45, 1.9, 2.0, 2.05, 2.4, 3.0):
            with self.subTest(ratio=ratio):
                cand = [tme.evidence(ratio=ratio)]
                before = tme.rows_by_model(
                    tme.decide(s, tme.context(candidates=cand, deadSeconds=dead), tme.NOW)
                )[QWEN]
                tails = {QWEN: 225.0, GEMMA: 375.0}
                ctx = tme.context(candidates=cand, deadSeconds=dead, firstJobTailSeconds=tails)
                after = tme.rows_by_model(tme.decide(s, ctx, tme.NOW))[QWEN]
                self.assertEqual(
                    (after['why'], after['eligible']), (before['why'], before['eligible'])
                )
                predicted = after['gainUsdPerHour'] + tme.HOME_RATE
                cost = ex.switch_cost(
                    QWEN, predicted, tme.HOME_RATE, 0.047, 48, GEMMA, dead, 0.01, tails
                )
                self.assertAlmostEqual(after['costUsd'], cost, places=4)
                self.assertLess(after['costUsd'], before['costUsd'])


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.store.identity('mac', 'p')
        self.store.identity('other-mac', 'q')
        self.n = 0

    def switched(self, at, model, device='mac'):
        self.store.event('acct', device, at, 'switched', model, 'x')

    def paid(self, at, model, provider='p', usd=90):
        self.n += 1
        with self.h.lock:
            self.h.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('acct', self.n, provider, at, model, usd, 10),
            )
            self.h.db.commit()

    def demand(self, at, model, active, queued, warm):
        with self.h.lock:
            for k in range(10):  # every 30 s over the 5 minutes before `at`
                self.h.db.execute(
                    'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                    (int(at) - 300 + 30 * k, model, active, queued, warm, warm),
                )
            self.h.db.commit()

    def test_waits_come_from_this_macs_switches_and_paid_jobs(self):
        t = NOW - 86400
        self.switched(t, GEMMA)
        self.demand(t, GEMMA, 80, 20, 100)  # 1.0 per warm Mac: busy
        self.paid(t + 30, 'base_reward')  # a base reward is no job
        self.paid(t + 40, GEMMA, provider='q')  # another Mac on the account
        self.paid(t + 50, GEMMA, usd=0)  # nothing paid
        self.paid(t + 70, GEMMA)  # 70 s
        self.switched(t + 3600, GPT)  # quiet, no readings: no job before the next switch
        self.switched(t + 4000, QWEN)
        self.demand(t + 4000, QWEN, 2, 0, 20)  # 0.1: quiet
        self.paid(t + 4000 + 7300, QWEN)  # after 2 h: not this switch's
        pair = selection_key([GEMMA, GPT])
        self.switched(t + 20000, pair)  # a pair: left out
        self.paid(t + 20010, GEMMA)
        self.switched(t + 30000, GEMMA, device='other-mac')  # another Mac's switch
        self.switched(NOW - 31 * 86400, GPT)  # older than 30 days
        self.paid(NOW - 31 * 86400 + 10, GPT)
        self.switched(NOW - 60, GPT)  # open, not paid yet: unknown
        with self.h.lock:
            obs = fr.observations(self.h.db, 'acct', 'mac', NOW)
        got = [
            (o['model'], o['wait'], None if o['pressure'] is None else round(o['pressure'], 2))
            for o in obs
        ]
        self.assertEqual(
            got,
            [(GEMMA, 70, 1.0), (GPT, None, None), (QWEN, None, 0.1), (GPT, None, None)],
        )
        s = fr.summarize(obs)
        self.assertEqual((s['busy']['switches'], s['quiet']['switches']), (1, 0))

    def test_summary_is_cached_and_the_wait_term_follows_the_band_now(self):
        t = NOW - 20 * 86400
        for i in range(20):  # 20 busy gemma switches, first job after 2 min
            at = t + i * 7200
            self.switched(at, GEMMA)
            self.demand(at, GEMMA, 60, 0, 100)
            self.paid(at + 120, GEMMA)
        s = fr.summary(self.h, 'acct', 'mac', NOW)
        self.assertEqual(s['busy']['switches'], 20)
        self.assertEqual(fr.wait_seconds(s, 'busy'), 120)
        # Cached for CACHE_SECONDS; a new switch shows up after that.
        self.switched(NOW - 600, GEMMA)
        self.demand(NOW - 600, GEMMA, 60, 0, 100)
        self.paid(NOW - 600 + 1200, GEMMA)
        self.assertIs(fr.summary(self.h, 'acct', 'mac', NOW + 60), s)
        later_now = NOW + fr.CACHE_SECONDS + 1
        later = fr.summary(self.h, 'acct', 'mac', later_now)
        self.assertEqual(later['busy']['switches'], 21)
        # The band now: gemma busy over the last 5 minutes, QWEN without readings (quiet).
        self.demand(later_now, GEMMA, 90, 10, 100)
        w = fr.waits(self.h, 'acct', 'mac', [GEMMA, QWEN], later_now)
        self.assertAlmostEqual(w[GEMMA], (20 * 120 + 1200) / 21)
        self.assertEqual(w[QWEN], 480)
        tails = ex.ExcursionData(SimpleNamespace(h=self.h)).first_job_tails(
            'acct', 'mac', [GEMMA, QWEN], later_now
        )
        self.assertAlmostEqual(tails[GEMMA], (20 * 120 + 1200) / 21 - 120)
        self.assertEqual(tails[QWEN], 480 - 120)
        # Without an account or device, or an unreadable history: the defaults.
        self.assertEqual(fr.summary(self.h, '', 'mac', NOW)['busy']['switches'], 0)
        broken = fr.summary(SimpleNamespace(lock=None), 'acct', 'mac', NOW)
        self.assertEqual(broken['all']['switches'], 0)


class ApiTests(unittest.TestCase):
    """GET /api/model-control rows and the Manager's planned change carry the line."""

    def fake(self, capacity, updated=NOW - 5):
        h = History(':memory:')
        self.addCleanup(h.close)
        snapshot = {'status': 'ok', 'updatedAt': updated, 'data': {'models': capacity}}
        return SimpleNamespace(h=h, network=SimpleNamespace(snapshot=lambda key: snapshot))

    def test_rows_read_the_public_capacity_the_app_already_polls(self):
        o = self.fake(
            [
                {'id': GEMMA, 'active_requests': 70, 'queued_requests': 0, 'warm_providers': 100},
                {'id': GPT, 'active_requests': 5, 'queued_requests': 2, 'warm_providers': 40},
                {'id': QWEN, 'active_requests': 3, 'queued_requests': 0, 'warm_providers': 30},
            ]
        )
        estimate = Optimizer.first_request_estimator(o, {'account': 'acct', 'device': 'mac'}, NOW)
        self.assertEqual(estimate(GEMMA)['text'], BUSY_TEXT)
        self.assertEqual(estimate(GPT)['text'], QUEUED_TEXT)
        self.assertEqual(estimate(QWEN)['text'], QUIET_TEXT)
        self.assertEqual(estimate('not-listed')['text'], QUIET_TEXT)
        self.assertIsNone(estimate(selection_key([GEMMA, GPT])))  # a pair: no line
        # Capacity older than 2 minutes says nothing about now: the quiet line.
        stale = self.fake([{'id': GPT, 'queued_requests': 2, 'warm_providers': 40}], NOW - 600)
        estimate = Optimizer.first_request_estimator(stale, {}, NOW)
        self.assertEqual(estimate(GPT)['text'], QUIET_TEXT)

    def test_the_model_controls_rows_carry_it_on_the_fake_darkbloom(self):
        from fake_darkbloom import user_mac

        mac = user_mac(version='0.9.16')
        self.addCleanup(mac.stop)
        mac.network.demand = {
            GEMMA: {'active': 60, 'queued': 0, 'warm': 100},
            GPT: {'active': 5, 'queued': 2, 'warm': 40},
            QWEN: {'active': 3, 'queued': 0, 'warm': 30},
        }
        mac.launch()
        mac.run(120)
        mac.refresh_ui()
        for remote in (False, True):  # the Mac and the phone
            with self.subTest(remote=remote):
                view = mac.app.manual_snapshot(remote=remote)
                rows = {m['id']: m for m in view['models']}
                self.assertEqual(rows[GPT]['firstRequest']['text'], QUEUED_TEXT)
                self.assertEqual(rows[QWEN]['firstRequest']['text'], QUIET_TEXT)
                self.assertEqual(rows[GEMMA]['firstRequest']['text'], BUSY_TEXT)
                self.assertEqual(rows[GEMMA]['firstRequest']['source'], 'network')
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    unittest.main()
