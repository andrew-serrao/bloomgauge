import copy, json, os, pathlib, tempfile, time, unittest
from datetime import datetime, timezone
from unittest.mock import Mock
from collector import Collector, APPLE_EPOCH
from history import History
from live_earnings import (
    LocalClock,
    STEADY_PACE_WINDOW,
    EarningsPulse,
    credit_rows,
    retry_delay,
    supplement_monitor,
)
from optimizer_store import OptimizerStore, device_id
from provider_sessions import ProviderSessions

T = 1788847200


def credit(i, amount=100, at=T + 100, model='a', provider='connection'):
    return {
        'id': i,
        'amount_micro_usd': amount,
        'created_at': datetime.fromtimestamp(at, timezone.utc).isoformat(),
        'model': model,
        'provider_id': provider,
        'completion_tokens': 10,
    }


def account(entries, identity='account'):
    return {
        'account_id': identity,
        'available_balance_micro_usd': 1234567,
        'total_micro_usd': 2345678,
        'count': len(entries),
        'earnings': entries,
    }


def monitor():
    return {
        '_account': 'account',
        '_recentEarningIDs': [5, 10],
        '_categorizedEarningIDs': [5, 10],
        'status': 'ok',
        'updatedAt': T + 100,
        'observedAt': T + 100,
        'coverageStartedAt': T,
        'gaps': 0,
        'hours': [
            {
                'at': T,
                'usd': 0.0005,
                'jobs': 2,
                'categories': {'a': 0.0005},
                'categoryJobs': {'a': 2},
            }
        ],
    }


class LiveCreditTests(unittest.TestCase):
    def test_credit_validation_and_integer_precision(self):
        rows = credit_rows([credit(1, 1), credit(2, -2), credit(1, 1)])
        self.assertEqual([r['microUsd'] for r in rows], [1, -2])
        for bad in (
            {'id': True},
            {'id': 2**54},
            {'amount_micro_usd': 0.1},
            {'completion_tokens': {}},
            {'completion_tokens': 2**80},
            {'model': ''},
        ):
            with self.assertRaises(ValueError):
                credit_rows([{**credit(1), **bad}])
        with self.assertRaises(ValueError):
            credit_rows([credit(1, 1), credit(1, 2)])

    def test_reconcile_new_money_once_and_monitor_catches_up(self):
        m = monitor()
        rows = credit_rows(
            [credit(10, 300), credit(11, 123, T + 110), credit(12, 250, T + 115, 'base_reward')]
        )
        a = supplement_monitor(m, rows, T + 140, T + 140)
        self.assertEqual(round(a['hours'][0]['usd'] * 1e6), 873)
        self.assertEqual(a['hours'][0]['jobs'], 3)
        self.assertEqual(a['hours'][0]['categoryJobs'], {'a': 3, 'base_reward': 1})
        self.assertEqual(m['hours'][0]['usd'], 0.0005)
        self.assertEqual(supplement_monitor(m, rows, T + 140, T + 141)['hours'], a['hours'])
        m.update(
            hours=a['hours'],
            observedAt=T + 140,
            updatedAt=T + 140,
            _recentEarningIDs=[5, 10, 11, 12],
            _categorizedEarningIDs=[5, 10, 11, 12],
        )
        self.assertEqual(supplement_monitor(m, rows, T + 160, T + 160)['hours'], a['hours'])
        self.assertFalse(any(k.startswith('_') for k in a))

    def test_late_lower_id_is_not_a_max_id_cursor_and_forgotten_ids_are_excluded(self):
        rows = credit_rows([credit(9, 123, T + 110), credit(1, 999, T + 20), credit(10, 300)])
        a = supplement_monitor(monitor(), rows, T + 140, T + 140)
        self.assertEqual(round(a['hours'][0]['usd'] * 1e6), 623)

    def test_total_and_category_id_sets_reconcile_independently(self):
        m = monitor()
        m['_recentEarningIDs'].append(11)
        m['hours'][0].update(usd=0.000623, jobs=3)
        a = supplement_monitor(
            m, credit_rows([credit(10, 300), credit(11, 123, T + 110)]), T + 140, T + 140
        )
        self.assertEqual(round(a['hours'][0]['usd'] * 1e6), 623)
        self.assertEqual(round(a['hours'][0]['categories']['a'] * 1e6), 623)
        self.assertEqual(a['hours'][0]['jobs'], 3)

    def test_unknown_category_job_denominator_stays_unknown_even_for_zero_money(self):
        m = monitor()
        m['hours'][0]['categories'] = {'a': 0}
        m['hours'][0].pop('categoryJobs')
        a = supplement_monitor(m, credit_rows([credit(11, 100, T + 110)]), T + 140, T + 140)
        self.assertNotIn('a', a['hours'][0]['categoryJobs'])

    def test_missing_ids_cannot_guess_a_double_count_prone_overlay(self):
        m = monitor()
        m.pop('_recentEarningIDs')
        a = supplement_monitor(m, credit_rows([credit(11)]), T + 140, T + 140)
        self.assertEqual(a['hours'], m['hours'])
        self.assertEqual(a['liveCredits']['status'], 'waiting')

    def test_gap_preserves_money_without_fabricating_complete_coverage(self):
        a = supplement_monitor(
            monitor(),
            credit_rows([credit(10, 300), credit(11, 100, T + 150)]),
            T + 180,
            T + 180,
            T + 160,
            T + 140,
        )
        self.assertEqual(round(a['hours'][0]['usd'] * 1e6), 600)
        self.assertEqual(a['status'], 'partial')
        self.assertEqual(a['gaps'], 1)
        self.assertEqual(a['coverageIntervals'][-1], {'start': T + 100, 'end': T + 140})

    def test_retry_after_seconds_dates_and_exponential_backoff(self):
        self.assertEqual(retry_delay(1), 40)
        self.assertGreaterEqual(retry_delay(9), 900)
        self.assertEqual(retry_delay(1, '7200'), 7200)
        header = datetime.fromtimestamp(T + 180, timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT')
        self.assertEqual(retry_delay(1, header, T), 180)
        self.assertEqual(retry_delay(1, 'bad'), 40)
        self.assertEqual(retry_delay(1, 'nan'), 40)
        self.assertGreaterEqual(retry_delay(1, auth=True), 60)


class PulseTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.store = OptimizerStore(self.h)
        self.projection = Mock()
        self.projection.evidence.return_value = []
        self.pulse = EarningsPulse(self.h, self.projection)
        self.raw = {'attestation_public_key': 'this-device'}
        self.session = {
            'id': 1,
            'models': ['a'],
            'startedAt': T,
            'status': 'active',
            'endedAt': None,
            'performance': {'status': 'counting', 'segmentStartedAt': T},
        }
        self.h.db.execute(
            'CREATE TABLE IF NOT EXISTS session_ready_intervals(session INTEGER,start REAL,end REAL,PRIMARY KEY(session,start))'
        )
        self.h.db.execute('INSERT INTO session_ready_intervals VALUES(?,?,?)', (1, T, T + 1000))
        self.earnings = {'status': 'ok', 'updatedAt': T + 120, 'sourceAsOf': T + 100}

    def tearDown(self):
        self.h.close()

    def ingest(self, entries, at=T + 120, as_of=None):
        end = (
            max(at - 20, max((r['at'] for r in credit_rows(entries) if r['at'] <= at), default=0))
            if as_of is None
            else as_of
        )
        new = self.h.save_credits('account', entries, end)
        self.store.credits('account', entries, end)
        self.pulse.ingest('account', credit_rows(entries), new, at)
        self.earnings.update(updatedAt=at, sourceAsOf=end)

    def snapshot(self, at=T + 120, connection='connection'):
        return self.pulse.snapshot('account', self.raw, self.session, self.earnings, connection, at)

    def test_first_sync_and_duplicate_polls_do_not_animate_backfill(self):
        self.ingest([credit(1, 100, T + 50)])
        self.assertEqual(self.snapshot()['events'], [])
        self.ingest([credit(1, 100, T + 50), credit(2, 123, T + 130)], T + 140)
        self.assertEqual([r['id'] for r in self.snapshot(T + 140)['events']], [2])
        self.ingest([credit(1, 100, T + 50), credit(2, 123, T + 130)], T + 160)
        self.assertEqual([r['id'] for r in self.snapshot(T + 160)['events']], [2])

    def test_source_timestamps_define_pace_not_arrival_burst(self):
        self.ingest([credit(1, 100, T + 20), credit(2, 200, T + 80)])
        a = self.snapshot()
        w = a['windows']['60']
        self.assertEqual(w['end'], T + 100)
        self.assertEqual(w['seconds'], 60)
        self.assertAlmostEqual(w['ratePerHour'], 0.0002 * 60)
        self.assertEqual(self.snapshot(T + 130)['windows']['60'], w)

    def test_uncovered_new_session_is_unavailable_not_zero(self):
        self.ingest([], T + 120)
        self.session['startedAt'] = T + 100
        w = self.snapshot()['windows']['60']
        self.assertEqual(w['seconds'], 0)
        self.assertIsNone(w['ratePerHour'])

    def test_observed_idle_reads_eventually_form_zero_pace(self):
        self.ingest([], T + 40)
        self.snapshot(T + 40)
        self.ingest([], T + 80)
        self.assertEqual(self.snapshot(T + 80)['windows']['60']['ratePerHour'], 0)

    def test_other_devices_models_rewards_and_old_sessions_are_excluded(self):
        self.ingest(
            [
                credit(1, 100, T + 80),
                credit(2, 999, T + 80, provider='other'),
                credit(3, 999, T + 80, model='b'),
                credit(4, 999, T + 80, model='base_reward'),
                credit(5, 999, T - 5),
            ]
        )
        a = self.snapshot()
        self.assertEqual(a['sessionMicroUsd'], 100)
        self.assertEqual(a['windows']['60']['microUsd'], 100)
        self.assertNotIn('this-device', json.dumps(a))
        self.assertNotIn('"connection"', json.dumps(a))

    def test_coordinator_reconnect_preserves_session_income_and_saved_mapping(self):
        self.ingest([credit(1, 100, T + 50)])
        self.assertEqual(self.snapshot()['sessionMicroUsd'], 100)
        self.ingest([credit(1, 100, T + 50), credit(2, 200, T + 130, provider='new')], T + 160)
        self.assertEqual(self.snapshot(T + 160, 'new')['sessionMicroUsd'], 300)
        self.pulse = EarningsPulse(self.h, self.projection)
        self.ingest([credit(2, 200, T + 130, provider='new')], T + 180)
        self.assertEqual(self.snapshot(T + 180, 'new')['sessionMicroUsd'], 300)

    def test_model_or_service_session_change_excludes_the_previous_session(self):
        self.ingest([credit(1, 100, T + 50)])
        self.snapshot()
        self.session.update(id=2, startedAt=T + 120, models=['b'])
        self.session['performance']['segmentStartedAt'] = T + 120
        self.h.db.execute(
            'INSERT INTO session_ready_intervals VALUES(?,?,?)', (2, T + 120, T + 180)
        )
        self.ingest([credit(1, 100, T + 50), credit(2, 200, T + 130, model='b')], T + 160)
        self.assertEqual(self.snapshot(T + 160)['sessionMicroUsd'], 200)
        self.assertEqual([x['id'] for x in self.snapshot(T + 160)['events']], [2])

    def test_saved_income_survives_expired_identity_and_missing_daemon(self):
        self.ingest([credit(1, 100, T + 50)])
        self.snapshot()
        self.session.update(status='ended', endedAt=T + 75)
        self.assertEqual(self.snapshot(connection=None)['sessionMicroUsd'], 100)
        self.raw = {}
        self.pulse = EarningsPulse(self.h, self.projection)
        a = self.snapshot(connection=None)
        self.assertEqual(a['sessionMicroUsd'], 100)
        self.assertEqual(a['events'], [])
        self.assertIsNone(a['windows']['60']['ratePerHour'])
        self.session['id'] = 2
        self.assertIsNone(self.snapshot(connection=None)['sessionMicroUsd'])

    def test_missing_identity_never_registers_or_borrows_another_device(self):
        self.ingest([credit(1, 100, T + 50)])
        self.snapshot()
        self.raw = {'attestation_public_key': 'other-device'}
        self.assertIsNone(self.snapshot(connection=None)['sessionMicroUsd'])
        self.raw = {}
        self.assertIsNone(self.snapshot()['windows']['60']['ratePerHour'])
        self.assertEqual(
            self.h.db.execute('SELECT COUNT(*) FROM pulse_connections').fetchone()[0], 1
        )

    def test_stale_offline_unmatched_dont_show_a_live_rate(self):
        self.ingest([credit(1, 100, T + 50)])
        self.snapshot()
        self.assertIsNone(self.snapshot(T + 180)['windows']['60']['ratePerHour'])
        self.assertIsNone(self.snapshot(connection=None)['windows']['60']['ratePerHour'])
        self.session.update(status='ended', endedAt=T + 75)
        self.ingest([credit(1, 100, T + 50), credit(2, 500, T + 80)], T + 140)
        a = self.snapshot(T + 140)
        self.assertEqual(a['sessionMicroUsd'], 100)
        self.assertEqual(a['events'], [])
        self.assertIsNone(a['windows']['60']['ratePerHour'])

    def test_baseline_uses_earlier_exact_model_runtime_and_idle(self):
        self.projection.evidence.return_value = [
            {'at': T - 3600, 'seconds': 1800, 'usd': 0.075},
            {'at': T - 1800, 'seconds': 1800, 'usd': 0},
            {'at': T + 1, 'seconds': 60, 'usd': 99},
        ]
        self.ingest([])
        a = self.snapshot()['baseline']
        self.assertEqual(a['ratePerHour'], 0.075)
        self.assertEqual(a['hours'], 1)

    def four_model_mac(self):
        """JMe's M5 Ultra (Oct 3): Gemma earning alongside three Qwens. Session 1 ran the same
        four models for two hours at a steady $0.30/hour; session 2 has run one hour since,
        steady small credits plus three long requests that all finished in its last five
        minutes. The hour comes to about $0.29, as the hourly bars and hour-end estimate say."""
        models = ['gemma', 'qwen-a', 'qwen-b', 'qwen-c']
        ProviderSessions(self.h, tempfile.gettempdir())
        for sid in (1, 2):
            self.h.db.execute(
                'INSERT INTO provider_sessions VALUES(?,?,?)',
                (sid, 'this-mac', json.dumps({'models': models})),
            )
        self.h.db.execute('DELETE FROM session_ready_intervals')
        self.h.db.execute('INSERT INTO session_ready_intervals VALUES(?,?,?)', (1, T, T + 7200))
        self.h.db.execute(
            'INSERT INTO session_ready_intervals VALUES(?,?,?)', (2, T + 7200, T + 11200)
        )
        self.h.db.execute(
            'INSERT INTO pulse_connections VALUES(?,?,?,?)',
            ('account', 1, device_id(self.raw), 'connection'),
        )
        start = T + 7200
        self.session.update(id=2, models=models, startedAt=start)
        self.session['performance']['segmentStartedAt'] = start
        earlier = [credit(k, 5000, T + 60 * k + 30, models[k % 4]) for k in range(120)]
        steady = [credit(200 + k, 3500, start + 60 * k + 30, models[k % 4]) for k in range(60)]
        long_requests = [
            credit(300 + k, 25000, start + 3360 + 60 * k, 'qwen-a') for k in range(3)
        ]
        self.ingest(earlier, start + 10)
        self.ingest(earlier + steady + long_requests, start + 3620)
        return self.snapshot(start + 3620)

    def test_a_few_long_requests_finishing_together_cannot_triple_the_steady_pace(self):
        a = self.four_model_mac()
        w = a['windows']
        # The trigger: five minutes holds three long requests' pay and reads it as an hour's.
        self.assertEqual(w['300']['microUsd'], 5 * 3500 + 75000)
        self.assertAlmostEqual(w['300']['ratePerHour'], 1.11)
        # The steady pace: the last 30 warm minutes, about the hour's level.
        self.assertEqual(STEADY_PACE_WINDOW, '1800')
        self.assertEqual(w['1800']['seconds'], 1800)
        self.assertAlmostEqual(w['1800']['ratePerHour'], 0.36)
        self.assertAlmostEqual(w['3600']['ratePerHour'], 0.285)
        hour = a['sessionMicroUsd'] / 1e6
        self.assertAlmostEqual(hour, 0.285)
        self.assertGreater(w['300']['ratePerHour'], 3.5 * hour)
        self.assertLess(w['1800']['ratePerHour'], 1.3 * hour)
        # Four models: each credit counts once, and the baseline is the same four-model set's
        # own history (all four models' money over its warm time), not one model's.
        self.assertEqual(a['models'], ['gemma', 'qwen-a', 'qwen-b', 'qwen-c'])
        self.assertEqual(a['baseline']['scope'], 'model')
        self.assertAlmostEqual(a['baseline']['ratePerHour'], 0.30, delta=0.005)
        self.assertGreater(w['300']['ratePerHour'] / a['baseline']['ratePerHour'], 3.5)
        self.assertLess(w['1800']['ratePerHour'] / a['baseline']['ratePerHour'], 1.25)

    def test_each_window_counts_its_paid_jobs_and_names_the_newest(self):
        """The Overview's "Last hour" line reads the hour's job count and last paid job here: the
        pulse's events only hold the last two minutes (the 1.63 consistency audit)."""
        w = self.four_model_mac()['windows']
        start = T + 7200
        self.assertEqual(w['300']['jobs'], 8)  # five steady credits and the three long requests
        self.assertEqual(w['3600']['lastAt'], start + 60 * 59 + 30)  # the last steady credit
        self.assertGreater(w['3600']['jobs'], w['300']['jobs'])
        self.assertEqual(w['3600']['jobs'], 60 + 3)  # the session's steady credits and long requests

    def test_each_window_splits_off_the_jobs_that_paid_next_to_nothing(self):
        """Tiny jobs (tiny_jobs.py: paid 2 micro-dollars or less) are counted apart in each window
        so the Overview can say how much of "paid jobs" was a 1-token wave."""
        self.ingest([credit(9, 100, T + 40), credit(1, 1, T + 50), credit(2, 2, T + 60), credit(3, 100, T + 70), credit(4, 3, T + 80)])
        w = self.snapshot()['windows']['3600']
        self.assertEqual((w['jobs'], w['tiny'], w['tinyMicroUsd']), (4, 2, 3))

    def test_the_steady_window_says_how_much_of_it_a_new_session_has_covered(self):
        self.ingest([credit(1, 100, T + 50), credit(2, 200, T + 80)])
        w = self.snapshot()['windows']
        self.assertEqual(set(w), {'60', '300', '1800', '3600'})
        # Covered since the first saved credit: 50 warm seconds, not 30 minutes.
        self.assertEqual(w['1800']['seconds'], 50)
        self.assertEqual(w['1800']['microUsd'], 200)
        self.assertEqual(w['300'], w['1800'])
        # Read again only when a poll brings new credits; a reader's copy is its own.
        w['1800']['microUsd'] = -1
        self.assertEqual(self.snapshot(T + 125)['windows']['1800']['microUsd'], 200)
        self.ingest(
            [credit(1, 100, T + 50), credit(2, 200, T + 80), credit(3, 400, T + 110)], T + 140
        )
        self.assertEqual(self.snapshot(T + 140)['windows']['1800']['microUsd'], 600)

    def test_api_rollover_cannot_remove_overlaid_confirmed_money(self):
        m = monitor()
        self.ingest([credit(10, 300), credit(11, 123, T + 110)], T + 140, T + 120)
        a = self.pulse.monitor_snapshot(m, 'account', self.earnings, T + 140)
        self.ingest([credit(12, 200, T + 150)], T + 180, T + 160)
        b = self.pulse.monitor_snapshot(m, 'account', self.earnings, T + 180)
        self.assertEqual(round(a['hours'][0]['usd'] * 1e6), 623)
        self.assertEqual(round(b['hours'][0]['usd'] * 1e6), 823)
        self.assertEqual(b['status'], 'partial')

    def test_overlay_account_guard_and_internal_keys(self):
        self.ingest([credit(11, 200)])
        a = self.pulse.monitor_snapshot(monitor(), 'another', self.earnings, T + 120)
        self.assertEqual(a['hours'], [])
        self.assertFalse(any(k.startswith('_') for k in a))


class LiveCollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.c = Collector(self.root)
        self.c.sessions.probe = Mock(return_value=True)

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.tmp.cleanup()

    def test_api_receipt_uses_request_start_for_cache_coverage(self):
        self.c.accept_earnings(account([]), T + 150, T + 100)
        self.assertEqual(self.c.earnings['sourceAsOf'], T + 80)
        self.assertEqual(self.c.earnings['updatedAt'], T + 150)

    def test_bad_credit_cannot_partially_write_the_ledger(self):
        for bad in ({'amount_micro_usd': 'bad'}, {'completion_tokens': 2**80}):
            raw = account([credit(1), {**credit(2), **bad}])
            with self.assertRaises(ValueError):
                self.c.accept_earnings(raw, T + 150)
            self.assertEqual(
                self.c.history.db.execute('SELECT COUNT(*) FROM credits').fetchone()[0], 0
            )

    def test_sandbox_and_unnamed_pay_stay_out_of_the_credit_ledgers(self):
        # Sandbox-safe (Oct 30): a Sandbox job, a referral reward and a row with no model are
        # money, but no model earned them. None may fail the poll or land in a credit ledger.
        raw = account(
            [
                credit(1),
                credit(2, 5000, model='base_reward', provider=''),
                credit(3, 90000, model='sandbox-linux'),
                {**credit(4, 7000), 'model': None, 'kind': 'sandbox_job'},
                {**credit(5, 300), 'model': 'referral_reward'},
                {**credit(6, 400), 'model': None},
            ]
        )
        self.c.accept_earnings(raw, T + 150)
        db = self.c.history.db
        self.assertEqual(
            sorted(r[0] for r in db.execute('SELECT model FROM credits')), ['a', 'base_reward']
        )
        self.assertEqual(
            sorted(r[0] for r in db.execute('SELECT model FROM opt_credits')), ['a', 'base_reward']
        )
        kept = dict(db.execute('SELECT id,kind FROM opt_other_credits').fetchall())
        self.assertEqual(kept, {3: 'sandbox', 4: 'sandbox', 5: 'other', 6: 'other'})
        shown = [e['model'] for e in self.c.earnings['entries']]
        self.assertIn('Sandbox job', shown)
        self.assertNotIn(None, shown)
        # The next poll repeats the rows: nothing is new and nothing doubles.
        self.c.accept_earnings(raw, T + 160)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM opt_other_credits').fetchone()[0], 4)

    def test_account_change_clears_old_monitor_even_when_file_missing(self):
        self.c.accept_earnings(account([credit(1)]), T + 120)
        self.c.monitor = monitor()
        self.c.accept_earnings(account([credit(2)], 'second-account'), T + 140)
        self.c.collect(T + 140)
        self.assertEqual(len(self.c.snapshot['monitor']['hours']), 1)
        self.assertAlmostEqual(self.c.snapshot['monitor']['hours'][0]['usd'], 0.0001)
        self.assertEqual(self.c.snapshot['monitor']['hours'][0]['jobs'], 1)
        self.assertEqual(self.c.snapshot['monitor']['source'], 'BloomGauge confirmed API ledger')
        self.assertNotIn('_account', self.c.snapshot['monitor'])

    def test_without_monitor_uses_exact_account_ledger_and_preserves_signed_credits(self):
        self.c.accept_earnings(
            account([credit(1, 100), credit(2, -20), credit(3, 70, model='base_reward')]), T + 140
        )
        self.c.collect(T + 140)
        m = self.c.snapshot['monitor']
        self.assertAlmostEqual(sum(h['usd'] for h in m['hours']), 0.00015)
        self.assertEqual(sum(h['jobs'] for h in m['hours']), 2)
        self.assertEqual(m['source'], 'BloomGauge confirmed API ledger')
        self.assertEqual(m['liveCredits']['added'], 0)
        self.c.collect(T + 141)
        self.assertAlmostEqual(sum(h['usd'] for h in self.c.snapshot['monitor']['hours']), 0.00015)

    def test_without_coverage_hourly_ledger_does_not_invent_observed_time(self):
        self.c.history.save_credits('account', [credit(1)], None)
        m = self.c.pulse.api_hourly_snapshot(
            'account', {'status': 'stale', 'updatedAt': T + 140}, T + 140
        )
        self.assertIsNone(m['observedAt'])
        self.assertEqual(m['status'], 'stale')
        self.assertEqual(m['gaps'], 1)
        self.assertGreaterEqual(m['coverageIntervals'][0]['end'], T + 140)

    def test_a_quit_app_leaves_one_located_gap_for_the_period_totals_to_flag(self):
        """Oct 26 (JMe): the app was quit overnight. The first poll afterwards reaches back only a
        few minutes on a busy account, so the hours in between have no record: one gap, with its
        place, for the Pulse and Earnings detail totals to read "at least"."""
        first = [credit(i, 100, T + 60 * i) for i in range(1, 11)]
        self.c.accept_earnings(account(first), T + 640)
        back = T + 640 + 17 * 3600
        second = [credit(100 + i, 100, back - 1800 + 60 * i) for i in range(30)]
        self.c.accept_earnings(account(second), back + 20)
        self.c.collect(back + 20)
        m = self.c.snapshot['monitor']
        # Each poll proved its own stretch; the stretch between them is the gap.
        self.assertEqual(m['coverageIntervals'], [{'start': T + 620, 'end': back - 1800}])
        self.assertEqual(m['gaps'], 1)
        self.assertEqual(round(sum(h['usd'] for h in m['hours']) * 1e6), 100 * 40)
        # Polls that overlap (a short restart) leave no gap.
        self.c.accept_earnings(
            account(second + [credit(200 + i, 100, back + 60 * i) for i in range(3)]), back + 300
        )
        self.c.collect(back + 300)
        self.assertEqual(len(self.c.snapshot['monitor']['coverageIntervals']), 1)

    def test_every_snapshot_earnings_input_uses_the_same_reconciled_ledger(self):
        folder = self.root / 'Library/Application Support/Darkbloom Monitor'
        folder.mkdir(parents=True)
        path = folder / 'activity-history.json'
        path.write_text(
            json.dumps(
                {
                    'accountID': 'account',
                    'coverageStartedAt': T - APPLE_EPOCH,
                    'lastIngestedAt': T + 100 - APPLE_EPOCH,
                    'recentEarningIDs': [5, 10],
                    'categorizedEarningIDs': [5, 10],
                    'hours': [
                        {
                            'hour': T - APPLE_EPOCH,
                            'jobs': 2,
                            'microUSD': 500,
                            'earningsByCategory': {'a': {'microUSD': 500, 'entries': 2}},
                        }
                    ],
                }
            )
        )
        provider = self.root / '.darkbloom'
        provider.mkdir()
        (provider / 'daemon-state.json').write_text(
            json.dumps(
                {
                    'pid': 10,
                    'started_at': T,
                    'written_at': T + 140,
                    'attestation_public_key': 'this-device',
                    'advertised_models': ['a'],
                    'current_model': 'a',
                    'stats': {'requests_served': 4, 'tokens_generated': 100},
                }
            )
        )
        self.c.accept_earnings(account([credit(10, 300), credit(11, 123, T + 110)]), T + 140)
        self.c.collect(T + 140)
        a = self.c.snapshot
        self.assertEqual(round(a['monitor']['hours'][0]['usd'] * 1e6), 623)
        self.assertEqual(round(a['forecast']['earnings']['actual'] * 1e6), 623)
        self.assertEqual(a['earnings']['revision'], 1)
        self.assertNotIn('_recentEarningIDs', a['monitor'])
        self.c.collect(T + 141)
        self.assertEqual(self.c.snapshot['forecast']['at'], T + 141)


class LedgerHoursTests(unittest.TestCase):
    """api_hourly_snapshot re-totals only changed hours (LedgerHours); the result must equal
    re-totalling every credit, through backfills, late credits, rewrites and clock changes."""

    def full(self, history, account, now):
        from live_earnings import LedgerHours

        hours, first = LedgerHours(history).read(account, now)
        return copy.deepcopy(list(hours.values())), first

    def check_zone(self, zone, seed):
        import random
        from live_earnings import LedgerHours

        rng = random.Random(seed)
        h = History(':memory:')
        ledger = LedgerHours(h)
        next_id, now = 1, 1762066800 - 40000  # US clocks go back at 1762066800 (Nov 2 2025)
        seen = []
        for step in range(400):
            now += rng.choice((20, 20, 20, 60, 900))
            batch = []
            for _ in range(rng.choice((0, 0, 1, 2, 5))):
                kind = rng.random()
                at = (
                    now - rng.uniform(0, 30)
                    if kind < 0.7
                    else now - rng.uniform(0, 5 * 86400)  # a backfilled older credit
                    if kind < 0.9
                    else now + rng.uniform(0, 600)  # a credit dated ahead of this clock
                )
                batch.append(
                    credit(
                        next_id, rng.randint(-50, 900), at, rng.choice(('a', 'b', 'base_reward'))
                    )
                )
                next_id += 1
            if seen and rng.random() < 0.03:
                # Darkbloom sends a held credit again with another amount.
                batch.append({**rng.choice(seen), 'amount_micro_usd': rng.randint(1, 900)})
            if batch:
                h.save_credits('acct', batch, now)
                seen += batch
            if rng.random() < 0.02:
                h.save_credits('other', [credit(10**6 + step, 5, now)], now)
            got_hours, got_first = ledger.read('acct', now)
            want_hours, want_first = self.full(h, 'acct', now)
            self.assertEqual(list(got_hours.values()), want_hours, (zone, step))
            self.assertEqual(got_first, want_first, (zone, step))

    def test_incremental_hours_equal_a_full_read(self):
        saved = os.environ.get('TZ')
        try:
            for seed, zone in enumerate(
                ('America/Chicago', 'Australia/Adelaide', 'Asia/Kolkata', 'UTC')
            ):
                os.environ['TZ'] = zone
                time.tzset()
                self.check_zone(zone, seed)
        finally:
            if saved is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = saved
            time.tzset()

    def test_only_changed_hours_are_read_again(self):
        from live_earnings import LedgerHours

        h = History(':memory:')
        h.save_credits('acct', [credit(i, 100, T - 86400 + 60 * i) for i in range(1, 500)], T)
        ledger = LedgerHours(h)
        before, _ = ledger.read('acct', T + 20)
        statements = []
        h.db.set_trace_callback(statements.append)
        h.save_credits('acct', [credit(900, 100, T + 30)], T + 40)
        statements.clear()
        after, _ = ledger.read('acct', T + 40)
        read = [s for s in statements if 'FROM credits' in s]
        self.assertEqual(len(read), 1)
        # Only from the hour of the last read; older hour dicts are the same objects.
        self.assertNotIn('-inf', read[0].lower())
        old = [at for at in before if at < T - 3600]
        self.assertTrue(old)
        self.assertTrue(all(after[at] is before[at] for at in old))

    def test_a_rewritten_or_forgotten_change_reads_every_credit(self):
        h = History(':memory:')
        h.save_credits('acct', [credit(1, 100, T)], T)
        seq, _, whole = h.credit_changes('acct', None)
        self.assertTrue(whole)
        h.save_credits('acct', [credit(1, 200, T)], T + 20)
        self.assertTrue(h.credit_changes('acct', seq)[2])
        seq = h.credit_changes('acct', seq)[0]
        h.save_credits('acct', [credit(2, 100, T - 7200)], T + 40)
        self.assertEqual(h.credit_changes('acct', seq)[1:], (T - 7200, False))
        import history

        for i in range(history.CREDIT_LOG_KEEP + 1):
            h.save_credits('acct', [credit(10 + i, 100, T)], T + 60)
        self.assertTrue(h.credit_changes('acct', seq)[2])


if __name__ == '__main__':
    unittest.main()


class LocalClockTests(unittest.TestCase):
    def test_matches_the_system_clock_through_clock_changes(self):
        from datetime import date

        saved = os.environ.get('TZ')
        try:
            for zone in ('America/Chicago', 'Australia/Lord_Howe', 'Europe/London', 'Asia/Kolkata'):
                os.environ['TZ'] = zone
                time.tzset()
                clock = LocalClock()
                # Every 7 minutes across a year, plus every minute around the autumn and spring changes.
                moments = list(range(1735689600, 1735689600 + 366 * 86400, 420))
                for change in (1741500000, 1762000000, 1743900000, 1759500000):
                    moments += range(change - 4 * 86400, change + 4 * 86400, 60)
                for at in moments:
                    local = datetime.fromtimestamp(at).astimezone()
                    day, hour, weekday = clock.parts(at)
                    self.assertEqual(date.fromordinal(day + 719163), local.date(), (zone, at))
                    self.assertEqual((hour, weekday), (local.hour, local.weekday()), (zone, at))
        finally:
            if saved is None:
                os.environ.pop('TZ', None)
            else:
                os.environ['TZ'] = saved
            time.tzset()
