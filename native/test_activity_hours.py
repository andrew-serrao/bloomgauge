"""Activity log › Hours: the hourly snapshot built from the minute tables."""

import threading
import types
import unittest

import activity_hours
import model_combinations
from activity_hours import ActivityHours, percentile
from disk_writes import DiskWrites
from energy import Energy
from history import History
from optimizer_store import OptimizerStore
from ttft_history import TtftHistory

HOUR = 1_790_002_800 // 3600 * 3600  # a whole hour
ACCOUNT, DEVICE = 'acct', 'dev'
GEMMA, QWEN = 'gemma-4-26b-qat-4bit', 'qwen3.6-35b'


def make(scope=(ACCOUNT, DEVICE), now=None):
    history = History(':memory:')
    store = OptimizerStore(history)
    Energy(store)
    TtftHistory(store)
    DiskWrites(store)
    hours = ActivityHours(store, lambda: scope, clock=lambda: now or HOUR + 3 * 3600)
    return store, hours


def db(store):
    return store.h.db


def ready(store, minute, model, jobs=0, seconds=60, tokens=0, busy=0):
    db(store).execute(
        'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
        (ACCOUNT, DEVICE, HOUR + minute * 60, model, seconds, jobs, tokens, busy),
    )


def credit(store, ident, minute, model, micro, prompt=None, output=None, provider='p1'):
    d = db(store)
    d.execute(
        'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
        (ACCOUNT, ident, provider, HOUR + minute * 60 + 5, model, micro, output or 0),
    )
    if prompt is not None:
        d.execute('INSERT INTO workload_tokens VALUES(?,?,?,?)', (ACCOUNT, ident, prompt, output))


def seed(store, covered=True):
    d = db(store)
    d.execute('INSERT INTO opt_identity VALUES(?,?)', (DEVICE, 'p1'))
    if covered:
        d.execute('INSERT INTO opt_coverage VALUES(?,?,?)', (ACCOUNT, HOUR - 600, HOUR + 7200))
    for minute in range(0, 50):  # 50 ready minutes, 10 of them with jobs
        ready(store, minute, GEMMA, jobs=1 if minute < 10 else 0, tokens=40 if minute < 10 else 0)
    for minute in range(50, 55):  # 5 minutes of a second model
        ready(store, minute, QWEN)
    for minute in range(55, 58):  # loaded, not ready
        d.execute(
            'INSERT INTO opt_residency VALUES(?,?,?,?,?)',
            (ACCOUNT, DEVICE, HOUR + minute * 60, QWEN, 60),
        )
    for second in range(0, 3600, 5):
        d.execute(
            'INSERT INTO samples VALUES(?,?,?,?,?,?,?)',
            (HOUR + second, 10, 20.0 + (second % 20), 50.0, 30.5, 61.0, 55.0 + (second > 3000)),
        )
    for i in range(10):
        credit(store, i + 1, i, GEMMA, 1000 + i * 100, prompt=500 + 100 * i, output=50 + i)
    d.execute(
        'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
        (ACCOUNT, 99, '', HOUR + 100, 'base_reward', 4000, 0),
    )
    d.commit()


class PercentileTests(unittest.TestCase):
    def test_nearest_rank(self):
        self.assertEqual(percentile([5, 1, 3], 0.5), 3)
        self.assertEqual(percentile(list(range(1, 11)), 0.9), 9)
        self.assertEqual(percentile([7], 0.9), 7)

    def test_nothing_is_none(self):
        self.assertIsNone(percentile([], 0.5))
        self.assertIsNone(percentile([None, float('nan')], 0.5))


class BuildTests(unittest.TestCase):
    def build(self, store, hours):
        from demand_baselines import read_view

        with read_view(store) as view:
            return hours.build(view, ACCOUNT, DEVICE, HOUR)

    def test_minutes_are_counted_once_even_with_two_models(self):
        store, hours = make()
        seed(store)
        row, models, covered = self.build(store, hours)
        data = dict(zip(activity_hours.HOUR_FIELDS, row))
        self.assertTrue(covered)
        self.assertEqual(data['ready_min'], 55)  # 50 Gemma + 5 Qwen
        self.assertEqual(data['serving_min'], 10)
        self.assertEqual(data['loading_min'], 3)  # loaded, never ready
        self.assertEqual(data['awake_min'], 60)

    def test_machine_readings(self):
        store, hours = make()
        seed(store)
        data = dict(zip(activity_hours.HOUR_FIELDS, self.build(store, hours)[0]))
        self.assertEqual(data['mem_gb_max'], 30.5)
        self.assertEqual(data['cpu_temp_max'], 61.0)
        self.assertEqual(data['gpu_temp_max'], 56.0)
        self.assertEqual(data['gpu_max'], 50.0)
        self.assertGreater(data['cpu_avg'], 20)

    def test_pay_and_request_sizes_per_model(self):
        store, hours = make()
        seed(store)
        row, models, _ = self.build(store, hours)
        by_model = {m[1]: dict(zip(activity_hours.MODEL_FIELDS, m)) for m in models}
        gemma = by_model[GEMMA]
        self.assertEqual(gemma['ready_min'], 50)
        self.assertEqual(gemma['serving_min'], 10)
        self.assertEqual(gemma['requests'], 10)
        self.assertEqual(gemma['paid_jobs'], 10)
        self.assertEqual(gemma['paid_micro'], sum(1000 + i * 100 for i in range(10)))
        self.assertEqual(gemma['prompt_p50'], 900)  # 500..1400 step 100, nearest rank
        self.assertEqual(gemma['prompt_p90'], 1300)
        self.assertEqual(gemma['prompt_tokens'], sum(500 + 100 * i for i in range(10)))
        data = dict(zip(activity_hours.HOUR_FIELDS, row))
        self.assertEqual(data['paid_micro'], gemma['paid_micro'])
        self.assertEqual(data['base_micro'], 4000)
        qwen = by_model[QWEN]
        self.assertEqual((qwen['ready_min'], qwen['loaded_min'], qwen['paid_micro']), (5, 8, 0))

    def test_live_last_60_minutes_for_models_loaded_30_of_them(self):
        store, hours = make()
        seed(store)
        until, models = hours.live(HOUR + 3600 + activity_hours.LIVE_SETTLE)
        self.assertEqual(until, HOUR + 3600)
        self.assertEqual(models, [{'model': GEMMA, 'loaded_min': 50, 'paid_micro': sum(1000 + i * 100 for i in range(10)),
                                   'paid_jobs': 10, 'max_job_micro': 1900}])  # qwen's 8 minutes are under 30
        self.assertEqual(db(store).execute('SELECT count(*) FROM activity_hours').fetchone()[0], 0)  # never saved
        store, hours = make()
        seed(store, covered=False)
        self.assertIsNone(hours.live(HOUR + 3600 + activity_hours.LIVE_SETTLE))

    def test_other_macs_credits_are_not_this_macs(self):
        store, hours = make()
        seed(store)
        credit(store, 500, 3, GEMMA, 777777, provider='someone-else')
        db(store).commit()
        row, models, _ = self.build(store, hours)
        self.assertEqual(dict(zip(activity_hours.HOUR_FIELDS, row))['paid_micro'], 14500)

    def test_pay_is_unknown_not_zero_when_the_feed_did_not_cover_the_hour(self):
        store, hours = make()
        seed(store, covered=False)
        row, models, covered = self.build(store, hours)
        data = dict(zip(activity_hours.HOUR_FIELDS, row))
        self.assertFalse(covered)
        self.assertIsNone(data['paid_micro'])
        self.assertIsNone(data['base_micro'])
        self.assertTrue(all(m[12] is None and m[13] is None for m in models))
        self.assertEqual(data['ready_min'], 55)  # the readings do not need the feed

    def test_a_partly_covered_hour_is_not_covered(self):
        store, hours = make()
        seed(store)
        db(store).execute('DELETE FROM opt_coverage')
        db(store).execute(
            'INSERT INTO opt_coverage VALUES(?,?,?)', (ACCOUNT, HOUR - 600, HOUR + 1800)
        )
        self.assertFalse(self.build(store, hours)[2])

    def test_a_short_minute_is_not_ready(self):
        store, hours = make()
        db(store).execute(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            (ACCOUNT, DEVICE, HOUR, GEMMA, 30, 0, 0, 0),
        )
        row, models, _ = self.build(store, hours)
        self.assertEqual(dict(zip(activity_hours.HOUR_FIELDS, row))['ready_min'], 0)

    def test_an_hour_with_nothing_recorded_is_none(self):
        store, hours = make()
        self.assertIsNone(self.build(store, hours))

    def test_a_model_name_the_event_log_would_refuse_is_left_out(self):
        store, hours = make()
        ready(store, 0, 'LEAK@example.com', jobs=1)
        ready(store, 1, GEMMA)
        row, models, _ = self.build(store, hours)
        self.assertEqual([m[1] for m in models], [GEMMA])
        self.assertEqual(dict(zip(activity_hours.HOUR_FIELDS, row))['ready_min'], 2)

    def test_a_pairs_minutes_count_for_both_models(self):
        store, hours = make()
        d = db(store)
        d.execute('INSERT INTO opt_identity VALUES(?,?)', (DEVICE, 'p1'))
        d.execute('INSERT INTO opt_coverage VALUES(?,?,?)', (ACCOUNT, HOUR - 600, HOUR + 7200))
        pair = model_combinations.selection_key([QWEN, GEMMA])
        for minute in range(0, 40):
            ready(store, minute, pair, jobs=2 if minute < 10 else 0)
        d.execute(
            'INSERT INTO opt_residency VALUES(?,?,?,?,?)',
            (ACCOUNT, DEVICE, HOUR + 45 * 60, pair, 60),
        )
        credit(store, 1, 3, GEMMA, 700)
        credit(store, 2, 4, QWEN, 300)
        d.commit()
        row, models, _ = self.build(store, hours)
        by_model = {m[1]: dict(zip(activity_hours.MODEL_FIELDS, m)) for m in models}
        self.assertEqual(sorted(by_model), sorted([GEMMA, QWEN]))
        for name, micro in ((GEMMA, 700), (QWEN, 300)):
            item = by_model[name]
            self.assertEqual((item['ready_min'], item['loaded_min']), (40, 41))
            self.assertEqual((item['serving_min'], item['requests']), (10, 10))
            self.assertEqual((item['paid_jobs'], item['paid_micro']), (1, micro))
        data = dict(zip(activity_hours.HOUR_FIELDS, row))
        self.assertEqual(
            (data['ready_min'], data['serving_min'], data['paid_micro']), (40, 10, 1000)
        )

    def test_power_battery_ttft_and_disk(self):
        store, hours = make()
        seed(store)
        d = db(store)
        for minute in range(60):
            d.execute(
                'INSERT INTO energy_minutes VALUES(?,?,?,?,?,?,?,?)',
                (
                    ACCOUNT,
                    DEVICE,
                    HOUR + minute * 60,
                    1,
                    'Battery Power' if minute < 6 else 'AC Power',
                    60,
                    0.0005,
                    0,
                ),
            )
        for minute in range(10):
            d.execute(
                "INSERT INTO ttft_samples VALUES('mac','',?,?)", (HOUR + minute * 60, 100 + minute)
            )
        d.execute(
            'INSERT INTO disk_writes VALUES(?,?,?,?)', (HOUR + 300, 300, 2_000_000, 5_000_000)
        )
        d.commit()
        data = dict(zip(activity_hours.HOUR_FIELDS, self.build(store, hours)[0]))
        self.assertEqual(data['power_w_avg'], 30.0)  # 0.0005 kWh in a minute is 30 W
        self.assertEqual(data['battery_min'], 6)
        self.assertEqual(data['ttft_p50_ms'], 104.0)
        self.assertEqual(data['ttft_p90_ms'], 108.0)
        self.assertEqual(data['disk_darkbloom_mb'], 2.0)
        self.assertEqual(data['disk_mac_mb'], 5.0)

    def test_optional_tables_missing_is_fine(self):
        history = History(':memory:')
        store = OptimizerStore(history)  # no energy, ttft or disk tables
        hours = ActivityHours(store, lambda: (ACCOUNT, DEVICE))
        seed(store)
        row, models, _ = self.build(store, hours)
        data = dict(zip(activity_hours.HOUR_FIELDS, row))
        self.assertIsNone(data['power_w_avg'])
        self.assertIsNone(data['ttft_p50_ms'])
        self.assertEqual(data['ready_min'], 55)


class UpdateTests(unittest.TestCase):
    def test_a_closed_hour_is_saved_and_read_back_with_its_models(self):
        store, hours = make(now=HOUR + 2 * 3600)
        seed(store)
        self.assertEqual(hours.update(), 1)
        rows = hours.rows(HOUR - 3600)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['hour'], HOUR)
        self.assertEqual([m['model'] for m in rows[0]['models']], [GEMMA, QWEN])

    def test_the_hour_still_open_or_settling_is_not_built(self):
        store, hours = make(now=HOUR + 3600 + 600)  # the hour closed 10 minutes ago
        seed(store)
        self.assertEqual(hours.update(), 0)

    def test_no_scope_builds_nothing(self):
        store, hours = make(scope=('', ''))
        seed(store)
        self.assertEqual(hours.update(), 0)

    def test_pay_that_arrives_late_is_picked_up(self):
        store, hours = make(now=HOUR + 2 * 3600)
        seed(store, covered=False)
        hours.update()
        self.assertIsNone(hours.rows(HOUR)[0]['paid_micro'])
        db(store).execute('INSERT INTO opt_coverage VALUES(?,?,?)', (ACCOUNT, HOUR, HOUR + 3600))
        db(store).commit()
        hours.update()
        self.assertEqual(hours.rows(HOUR)[0]['paid_micro'], 14500)

    def test_an_hour_is_replaced_not_doubled(self):
        store, hours = make(now=HOUR + 2 * 3600)
        seed(store)
        hours.update()
        hours.update()
        self.assertEqual(db(store).execute('SELECT COUNT(*) FROM activity_hours').fetchone()[0], 1)
        self.assertEqual(
            db(store).execute('SELECT COUNT(*) FROM activity_hour_models').fetchone()[0], 2
        )

    def test_backfill_goes_newest_first_and_resumes(self):
        store, hours = make(now=HOUR + 60 * 3600)
        d = db(store)
        d.execute('INSERT INTO opt_identity VALUES(?,?)', (DEVICE, 'p1'))
        for back in range(5):  # one ready minute in each of five hours
            d.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                (ACCOUNT, DEVICE, HOUR + back * 3600, GEMMA, 60, 0, 0, 0),
            )
        d.commit()
        # The hours between the data and the last two days hold nothing: three a pass, newest
        # first, each looked at once; then the five hours with data, three then two.
        written = [hours.update(limit=3) for _ in range(5)]
        self.assertEqual(written, [0, 0, 3, 2, 0])

    def test_the_report_lists_the_last_hours_newest_last(self):
        store, hours = make(now=HOUR + 2 * 3600)
        seed(store)
        hours.update()
        report = hours.report(HOUR + 2 * 3600, hours=3)
        self.assertTrue(report['available'])
        self.assertEqual([h['hour'] for h in report['hours']], [HOUR])
        self.assertEqual(report['keepDays'], 30)

    def test_a_disabled_build_reports_unavailable(self):
        store, hours = make()
        hours.enabled = False
        self.assertEqual(hours.report(HOUR), {'available': False})

    def test_reads_while_a_pass_writes_do_not_fail(self):
        store, hours = make(now=HOUR + 2 * 3600)
        seed(store)
        errors = []

        def reader():
            try:
                for _ in range(20):
                    hours.rows(HOUR - 3600)
            except Exception as error:  # pragma: no cover
                errors.append(error)

        thread = threading.Thread(target=reader)
        thread.start()
        for _ in range(5):
            hours.update()
        thread.join()
        self.assertEqual(errors, [])


class StorageTests(unittest.TestCase):
    def test_a_row_carries_the_macs_context(self):
        store, hours = make(now=HOUR + 2 * 3600)
        hours.context = lambda: {
            'chip': 'M5 Pro',
            'memory_gb': 48.0,
            'os_major': 26,
            'app_version': '1.65.0',
        }
        seed(store)
        hours.update()
        row = hours.rows(HOUR - 3600)[0]
        self.assertEqual(
            (row['schema'], row['chip'], row['memory_gb'], row['os_major'], row['app_version']),
            (activity_hours.SCHEMA, 'M5 Pro', 48, 26, '1.65.0'),
        )

    def test_a_context_that_is_not_known_is_null_not_wrong(self):
        store, hours = make(now=HOUR + 2 * 3600)
        hours.context = lambda: {'chip': 5, 'memory_gb': 'lots', 'os_major': None}
        seed(store)
        hours.update()
        row = hours.rows(HOUR - 3600)[0]
        self.assertEqual(
            (row['chip'], row['memory_gb'], row['os_major'], row['app_version']), (None,) * 4
        )

    def test_an_older_table_gets_the_new_columns_in_place(self):
        history = History(':memory:')
        store = OptimizerStore(history)
        columns = [
            c
            for c in activity_hours.HOUR_COLUMNS
            if c[0] not in ('schema', 'chip', 'memory_gb', 'os_major', 'app_version')
            and not c[0].startswith('mgr_')
        ]
        history.db.execute(
            'CREATE TABLE activity_hours(%s)' % ','.join('%s %s' % c for c in columns)
        )
        history.db.execute('INSERT INTO activity_hours(hour,built,ready_min) VALUES(1,2,3)')
        history.db.commit()
        ActivityHours(store, lambda: ('', ''))
        names = [r[1] for r in history.db.execute('PRAGMA table_info(activity_hours)')]
        self.assertEqual(names, list(activity_hours.HOUR_FIELDS))
        self.assertEqual(
            history.db.execute('SELECT ready_min,chip FROM activity_hours').fetchone()[:], (3, None)
        )
        ActivityHours(store, lambda: ('', ''))  # twice is fine

    def test_the_lookups_a_forecast_fit_makes_use_an_index(self):
        store, hours = make()

        def plan(sql):
            return ' '.join(str(r[3]) for r in db(store).execute('EXPLAIN QUERY PLAN ' + sql))

        self.assertIn(
            'activity_hour_models_by_model',
            plan("SELECT hour,paid_micro FROM activity_hour_models WHERE model='x' AND hour>=0"),
        )
        self.assertIn(
            'activity_hours_built', plan('SELECT hour FROM activity_hours WHERE built>=0')
        )
        self.assertNotIn('SCAN activity_hours', plan('SELECT * FROM activity_hours WHERE hour>=0'))

    def test_the_flat_view_has_one_row_per_hour_and_model(self):
        store, hours = make(now=HOUR + 2 * 3600)
        seed(store)
        hours.update()
        rows = db(store).execute('SELECT * FROM activity_hour_rows ORDER BY model').fetchall()
        self.assertEqual([r['model'] for r in rows], [GEMMA, QWEN])
        first = rows[0]
        self.assertEqual(first['hour'], HOUR)
        self.assertEqual(first['model_ready_min'], 50)
        self.assertEqual(first['ready_min'], 55)  # the Mac's own column, beside the model's
        self.assertIn('chip', first.keys())
        self.assertEqual(len(set(first.keys())), len(first.keys()))


if __name__ == '__main__':
    unittest.main()
