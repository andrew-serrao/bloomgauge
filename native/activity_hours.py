"""Hourly snapshots: one row per hour that says what this Mac did and earned, built from the
minute tables BloomGauge already keeps. Local only; Activity log › Hours reads it.

Two tables in the history database, kept 30 days (retention.py):
- activity_hours: the Mac for that hour: minutes ready, serving and loading, CPU, GPU, memory and
  temperature, power and battery, first-token time, what was written to disk, the base reward.
- activity_hour_models: the hour per model: ready and loaded minutes, requests, tokens, request
  sizes, pay, and the network's load for the model (the public feed this Mac already reads).

Nothing here is read from a new source and nothing is sent anywhere. A closed hour is built once
(an hour whose pay is not covered by the earnings feed yet is built again on the next pass, and
the newest few are always rebuilt, since credits arrive minutes late). The first pass fills in up
to the last 30 days from the tables that already hold them.

What an hour does not say: whether the provider was stopped or had no model loaded (the minutes
that were neither ready nor loading); the event log has the moments it changed. Memory is the
GB in use, because macOS memory pressure and swap are not read anywhere today.
"""

import logging
import math
import sqlite3
import time

import bloom_events
import manager_usage
import model_combinations
from demand_baselines import read_view

log = logging.getLogger('bloom.activity_hours')

HOUR = 3600
KEEP_SECONDS = 30 * 86400
SETTLE_SECONDS = 15 * 60  # an hour is built this long after it closes
REBUILD_HOURS = 3  # the newest closed hours are rebuilt on every pass: credits arrive late
RECENT_HOURS = 48  # an hour this recent is rebuilt while its pay is not covered yet
EVERY_SECONDS = 600
FIRST_PASS_SECONDS = 90
PER_PASS = 48  # hours built in one pass; the rest of a first backfill waits for the next
FULL_MINUTE = 59.999999  # a minute counts as ready only when all of it was
MAX_MODELS = 12  # models kept per hour (the ones with the most ready minutes)
# Live pay (Andrew, Oct 30: "the faster the updates, the better for the picking"): the last hour
# rolled to now, sent about every 5 minutes (activity_sharing.py), for models loaded 30+ minutes of
# it (a run's first minutes pay high, Oct 29).
LIVE_WINDOW = HOUR
LIVE_SETTLE = 45  # credits post 11 s after a job (median; max 21 s, Oct 30 on Andrew's Mac) + a 20 s earnings poll
LIVE_MIN_LOADED = 30

HOUR_COLUMNS = (
    ('hour', 'INTEGER PRIMARY KEY'),
    ('built', 'INTEGER'),
    ('awake_min', 'INTEGER'),  # minutes with at least one reading
    ('ready_min', 'INTEGER'),  # minutes a model was verified ready
    ('serving_min', 'INTEGER'),  # minutes that served a request
    ('loading_min', 'INTEGER'),  # minutes a model was loaded but not yet ready
    ('cpu_avg', 'REAL'),
    ('gpu_avg', 'REAL'),
    ('gpu_max', 'REAL'),
    ('mem_gb_avg', 'REAL'),
    ('mem_gb_max', 'REAL'),
    ('cpu_temp_max', 'REAL'),
    ('gpu_temp_max', 'REAL'),
    ('power_w_avg', 'REAL'),
    ('battery_min', 'INTEGER'),
    ('ttft_p50_ms', 'REAL'),
    ('ttft_p90_ms', 'REAL'),
    ('disk_darkbloom_mb', 'REAL'),
    ('disk_mac_mb', 'REAL'),
    ('base_micro', 'INTEGER'),  # the base reward, in millionths of a dollar; null: not covered
    ('paid_micro', 'INTEGER'),  # paid jobs, all models; null: not covered
    # What this row is about, so a row stands alone once rows from many Macs sit together. New
    # columns go last: an older table gets them added in place (ActivityHours.__init__).
    ('schema', 'INTEGER'),  # SCHEMA when the row was built
    ('chip', 'TEXT'),  # chip family, "M5 Pro" (usage metadata: "Other" when not an M1-M5 name)
    ('memory_gb', 'INTEGER'),  # installed memory, GB; null: not read yet
    ('os_major', 'INTEGER'),  # macOS major version; 0: unknown
    ('app_version', 'TEXT'),  # BloomGauge version
    # Minutes of the hour in each way of running (manager_usage.py, Nov 2): the Manager on the
    # best model, the Manager on your pick, Manual (Manager off), paused. All null: not recorded
    # (a build before them, or an hour from before the first tick that wrote them).
    ('mgr_best_min', 'INTEGER'),
    ('mgr_pick_min', 'INTEGER'),
    ('mgr_manual_min', 'INTEGER'),
    ('mgr_paused_min', 'INTEGER'),
)
MODEL_COLUMNS = (
    ('hour', 'INTEGER'),
    ('model', 'TEXT'),
    ('ready_min', 'INTEGER'),
    ('loaded_min', 'INTEGER'),
    ('serving_min', 'INTEGER'),
    ('requests', 'REAL'),
    ('prompt_tokens', 'INTEGER'),  # null: the earnings feed did not give them
    ('output_tokens', 'INTEGER'),
    ('prompt_p50', 'INTEGER'),
    ('prompt_p90', 'INTEGER'),
    ('output_p50', 'INTEGER'),
    ('output_p90', 'INTEGER'),
    ('paid_jobs', 'INTEGER'),
    ('paid_micro', 'INTEGER'),
    ('net_active', 'REAL'),
    ('net_queued', 'REAL'),
    ('net_warm', 'REAL'),
    ('net_routable', 'REAL'),
)
SCHEMA = 1
HOUR_FIELDS = tuple(name for name, _ in HOUR_COLUMNS)
MODEL_FIELDS = tuple(name for name, _ in MODEL_COLUMNS)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def attempt(db, sql, params=()):
    """The rows of an optional source (a table a lighter build or an old history may not have), or
    an empty list."""
    try:
        return db.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def percentile(values, share):
    """Nearest-rank percentile of a list of numbers (share 0.5 is the median), or None."""
    values = sorted(v for v in values if number(v))
    if not values:
        return None
    return values[min(len(values) - 1, max(0, math.ceil(share * len(values)) - 1))]


def whole(value):
    return int(round(value)) if number(value) else None


def rounded(value, places=1):
    return round(float(value), places) if number(value) else None


class ActivityHours:
    def __init__(self, store, scope, enabled=True, clock=time.time, context=None):
        """`scope()` gives this Mac's (account, device), or ('', '') while unknown. `context()`
        gives {'chip', 'memory_gb', 'os_major', 'app_version'} for the rows built now; each row
        keeps the values it was built with."""
        self.store = store
        self.scope = scope
        self.context = context or (lambda: {})
        self.enabled = enabled
        self.clock = clock
        self.empty = {}  # (account, device) -> hours that held no reading, not looked at again
        with store.h.lock:
            store.h.db.executescript(
                'CREATE TABLE IF NOT EXISTS activity_hours(%s);'
                % ','.join('%s %s' % column for column in HOUR_COLUMNS)
                + 'CREATE TABLE IF NOT EXISTS activity_hour_models(%s,PRIMARY KEY(hour,model));'
                % ','.join('%s %s' % column for column in MODEL_COLUMNS)
            )
            self.migrate(store.h.db)
            store.h.db.commit()

    @staticmethod
    def migrate(db):
        """Add the columns an older table lacks (they are all last, so the positional insert
        still lines up), and the indexes and the flat view that pooled analysis reads."""
        have = {r[1] for r in db.execute('PRAGMA table_info(activity_hours)')}
        for name, kind in HOUR_COLUMNS:
            if name not in have:
                db.execute('ALTER TABLE activity_hours ADD COLUMN %s %s' % (name, kind))
        # By model across time ("how did this model pay in these hours"); the primary keys already
        # serve a day or an hour. built: what changed since a given moment.
        db.execute(
            'CREATE INDEX IF NOT EXISTS activity_hour_models_by_model '
            'ON activity_hour_models(model,hour)'
        )
        db.execute('CREATE INDEX IF NOT EXISTS activity_hours_built ON activity_hours(built)')
        # One row per hour and model with the Mac's columns beside it (model columns prefixed
        # model_, except model itself): the shape the CSV has and a forecast fit wants.
        model_cols = ','.join(
            'm.%s AS %s' % (n, n if n == 'model' else 'model_' + n)
            for n in MODEL_FIELDS
            if n != 'hour'
        )
        db.execute('DROP VIEW IF EXISTS activity_hour_rows')
        db.execute(
            'CREATE VIEW activity_hour_rows AS SELECT h.*,%s FROM activity_hours h '
            'LEFT JOIN activity_hour_models m ON m.hour=h.hour' % model_cols
        )

    # -- building -------------------------------------------------------------------------

    def build(self, view, account, device, hour):
        """The row of one closed hour and its model rows, or None when nothing was recorded."""
        db = view.h.db
        end = hour + HOUR
        context = self.context() or {}
        ready = db.execute(
            'SELECT at,model,seconds,jobs,tokens,busy FROM opt_ready_minutes WHERE account=? '
            'AND device=? AND at>=? AND at<?',
            (account, device, hour, end),
        ).fetchall()
        resident = db.execute(
            'SELECT at,model,seconds FROM opt_residency WHERE account=? AND device=? AND at>=? '
            'AND at<? AND seconds>0',
            (account, device, hour, end),
        ).fetchall()
        samples = db.execute(
            'SELECT cpu,gpu,memory,cpu_temp,gpu_temp,at FROM samples WHERE at>=? AND at<?',
            (hour, end),
        ).fetchall()
        if not ready and not resident and not samples:
            return None
        covered = self.covered(db, account, hour, end)
        usage = manager_usage.minutes(db, hour, end)

        ready_minutes, serving_minutes, per_model = set(), set(), {}

        def entry(model):
            return per_model.setdefault(
                model,
                {'ready': set(), 'loaded': set(), 'serving': set(), 'requests': 0.0},
            )

        def names(selection):
            # A minute served by a pair is stored under the pair's key ('@combo:[...]'), which
            # is no model name: count it for each of the two models (Oct 29: pair Macs sent
            # hours with ready minutes and no model rows, so their pay was lost).
            found = [bloom_events.safe_model(m) for m in model_combinations.members(selection)]
            return [m for m in found if m]

        for row in ready:
            if not number(row['seconds']) or row['seconds'] < FULL_MINUTE:
                continue
            models = names(row['model'])
            minute = int(row['at'] // 60)
            ready_minutes.add(minute)
            serving = number(row['jobs']) and row['jobs'] >= 0.5
            for model in models:
                item = entry(model)
                item['ready'].add(minute)
                item['loaded'].add(minute)  # a ready model is a loaded one
                if serving:
                    # A pair's counters are the Mac's, not each model's: its jobs are split
                    # evenly (paid_jobs, from the credits, is exact per model).
                    item['serving'].add(minute)
                    item['requests'] += row['jobs'] / len(models)
            if serving:
                serving_minutes.add(minute)
        loaded_minutes = set()
        for row in resident:
            minute = int(row['at'] // 60)
            loaded_minutes.add(minute)
            for model in names(row['model']):
                entry(model)['loaded'].add(minute)
        awake = {int(row['at'] // 60) for row in samples} | ready_minutes | loaded_minutes

        def column(index):
            return [row[index] for row in samples if number(row[index])]

        def mean(values):
            return rounded(sum(values) / len(values)) if values else None

        cpu, gpu, mem = column(0), column(1), column(2)
        cpu_temp, gpu_temp = column(3), column(4)
        power = next(
            iter(
                attempt(
                    db,
                    "SELECT SUM(kwh),SUM(seconds),SUM(CASE WHEN power_source IN ('Battery Power',"
                    "'UPS Power') THEN seconds ELSE 0 END) FROM energy_minutes WHERE account=? "
                    'AND device=? AND at>=? AND at<?',
                    (account, device, hour, end),
                )
            ),
            None,
        )
        watts = (
            rounded(power[0] * 3.6e6 / power[1])
            if power and number(power[0]) and power[1]
            else None
        )
        ttft = [
            r[0]
            for r in attempt(
                db,
                "SELECT ms FROM ttft_samples WHERE source='mac' AND at>=? AND at<?",
                (hour, end),
            )
        ]
        disk = next(
            iter(
                attempt(
                    db,
                    'SELECT SUM(darkbloom),SUM(mac) FROM disk_writes WHERE at>? AND at<=?',
                    (hour, end),
                )
            ),
            None,
        )
        mine = (
            "c.account=? AND c.at>=? AND c.at<? AND c.model!='base_reward' AND c.provider IN "
            '(SELECT provider FROM opt_identity WHERE device=?)'
        )
        pay = {}
        sizes = {}
        if covered:
            for model, jobs, micro in db.execute(
                'SELECT c.model,COUNT(*),COALESCE(SUM(c.micro_usd),0) FROM opt_credits c WHERE '
                + mine
                + ' GROUP BY c.model',
                (account, hour, end, device),
            ):
                pay[model] = (jobs, micro)
            for model, prompt, output in attempt(
                db,
                'SELECT c.model,w.prompt_tokens,w.output_tokens FROM opt_credits c JOIN '
                'workload_tokens w ON w.account=c.account AND w.id=c.id WHERE ' + mine,
                (account, hour, end, device),
            ):
                sizes.setdefault(model, []).append((prompt, output))
            base = db.execute(
                'SELECT COALESCE(SUM(micro_usd),0) FROM opt_credits WHERE account=? AND at>=? '
                "AND at<? AND model='base_reward'",
                (account, hour, end),
            ).fetchone()[0]
        else:
            base = None
        network = {
            r[0]: r[1:]
            for r in attempt(
                db,
                'SELECT model,AVG(active),AVG(queued),AVG(warm),AVG(routable) FROM opt_network '
                'WHERE at>=? AND at<? GROUP BY model',
                (hour, end),
            )
        }
        models = []
        for model, item in per_model.items():
            jobs, micro = pay.get(model, (None, None)) if covered else (None, None)
            if covered and model not in pay:
                jobs, micro = 0, 0
            prompts = [p for p, _ in sizes.get(model, []) if number(p)]
            outputs = [o for _, o in sizes.get(model, []) if number(o)]
            net = network.get(model) or (None,) * 4
            models.append(
                (
                    hour,
                    model,
                    len(item['ready']),
                    len(item['loaded']),
                    len(item['serving']),
                    rounded(item['requests']),
                    sum(prompts) if prompts else None,
                    sum(outputs) if outputs else None,
                    whole(percentile(prompts, 0.5)),
                    whole(percentile(prompts, 0.9)),
                    whole(percentile(outputs, 0.5)),
                    whole(percentile(outputs, 0.9)),
                    jobs,
                    micro,
                    *(rounded(v, 2) for v in net),
                )
            )
        models.sort(key=lambda m: (-m[2], -m[3], m[1]))
        models = models[:MAX_MODELS]
        paid = sum(m[13] for m in models if m[13] is not None) if covered else None
        row = (
            hour,
            int(self.clock()),
            len(awake),
            len(ready_minutes),
            len(serving_minutes),
            len(loaded_minutes - ready_minutes),
            mean(cpu),
            mean(gpu),
            rounded(max(gpu)) if gpu else None,
            rounded(sum(mem) / len(mem), 2) if mem else None,
            rounded(max(mem), 2) if mem else None,
            rounded(max(cpu_temp)) if cpu_temp else None,
            rounded(max(gpu_temp)) if gpu_temp else None,
            watts,
            int(round((power[2] or 0) / 60)) if power and number(power[2]) else None,
            rounded(percentile(ttft, 0.5), 0),
            rounded(percentile(ttft, 0.9), 0),
            rounded((disk[0] or 0) / 1e6, 1) if disk and disk[0] is not None else None,
            rounded((disk[1] or 0) / 1e6, 1) if disk and disk[1] is not None else None,
            whole(base),
            paid,
            SCHEMA,
            context.get('chip') if isinstance(context.get('chip'), str) else None,
            whole(context.get('memory_gb')),
            whole(context.get('os_major')),
            context.get('app_version') if isinstance(context.get('app_version'), str) else None,
            *(
                (usage.get(c, 0) for c in manager_usage.CHOICES)
                if usage
                else (None,) * len(manager_usage.CHOICES)
            ),
        )
        return row, models, covered

    @staticmethod
    def covered(db, account, start, end):
        """True when the earnings feed's coverage spans the whole hour, so a missing credit
        means no pay rather than no reading."""
        edge = start
        for a, b in db.execute(
            'SELECT start,end FROM opt_coverage WHERE account=? AND end>? AND start<? '
            'ORDER BY start',
            (account, start, end),
        ):
            if a > edge:
                return False
            edge = max(edge, b)
        return edge >= end - 1

    def live(self, now=None):
        """This Mac's last LIVE_WINDOW seconds, ending LIVE_SETTLE before `now` (credits of the last
        few seconds may not be recorded yet): (until, [{model, loaded_min, paid_micro, paid_jobs,
        max_job_micro}]) for the models loaded LIVE_MIN_LOADED+ minutes of it, or None when the
        earnings feed doesn't cover the whole window. Built like an hour (`build`), never saved."""
        now = self.clock() if now is None else now
        account, device = self.scope()
        if not self.enabled or not account or not device:
            return None
        until = int(now - LIVE_SETTLE)
        start = until - LIVE_WINDOW
        with read_view(self.store) as view:
            built = self.build(view, account, device, start)
            if built is None:
                return until, []
            _, models, covered = built
            if not covered:
                return None
            biggest = dict(
                view.h.db.execute(
                    "SELECT c.model,MAX(c.micro_usd) FROM opt_credits c WHERE c.account=? AND c.at>=? "
                    "AND c.at<? AND c.model!='base_reward' AND c.provider IN "
                    '(SELECT provider FROM opt_identity WHERE device=?) GROUP BY c.model',
                    (account, start, until, device),
                ).fetchall()
            )
        out = []
        for m in models:
            if m[3] < LIVE_MIN_LOADED or m[12] is None or m[13] is None:
                continue
            out.append({'model': m[1], 'loaded_min': m[3], 'paid_micro': int(m[13]),
                        'paid_jobs': int(m[12]), 'max_job_micro': int(biggest.get(m[1]) or 0)})
        return until, out

    def save(self, row, models):
        with self.store.h.lock:
            db = self.store.h.db
            db.execute(
                'INSERT OR REPLACE INTO activity_hours VALUES(%s)' % ','.join('?' * len(row)), row
            )
            db.execute('DELETE FROM activity_hour_models WHERE hour=?', (row[0],))
            db.executemany(
                'INSERT INTO activity_hour_models VALUES(%s)' % ','.join('?' * len(MODEL_COLUMNS)),
                models,
            )
            db.commit()

    def update(self, now=None, limit=PER_PASS):
        """Build the closed hours that are missing, plus the newest few again and any recent hour
        whose pay was not covered yet. Hours older than two days are backfilled `limit` a pass,
        newest first. Returns how many hours were written."""
        now = self.clock() if now is None else now
        account, device = self.scope()
        if not account or not device:
            return 0
        newest = int((now - SETTLE_SECONDS) // HOUR) * HOUR - HOUR  # last hour closed and settled
        oldest = int((now - KEEP_SECONDS) // HOUR) * HOUR
        known_empty = self.empty.setdefault((account, device), set())
        with read_view(self.store) as view:
            have = {
                r[0]: r[1] for r in view.h.db.execute('SELECT hour,paid_micro FROM activity_hours')
            }
            recent_todo, older_todo = [], []
            for hour in range(oldest, newest + 1, HOUR):
                recent = hour > newest - RECENT_HOURS * HOUR
                if hour in known_empty and not recent:
                    continue
                if (
                    hour not in have
                    or hour > newest - REBUILD_HOURS * HOUR
                    or (have[hour] is None and recent)
                ):
                    (recent_todo if recent else older_todo).append(hour)
            # The recent hours are always looked at; the older backfill takes `limit` a pass.
            todo = older_todo[-limit:] + recent_todo
            built = [(h, self.build(view, account, device, h)) for h in todo]
        count = 0
        for hour, result in built:
            if result is None:
                known_empty.add(hour)
                continue
            known_empty.discard(hour)
            self.save(result[0], result[1])
            count += 1
        return count

    def loop(self, stop):
        """Update every 10 minutes until `stop` is set."""
        if stop.wait(FIRST_PASS_SECONDS):
            return
        while True:
            try:
                self.update()
            except Exception:
                log.exception('Hourly snapshot failed')
            if stop.wait(EVERY_SECONDS):
                return

    # -- reading --------------------------------------------------------------------------

    def rows(self, since, until=None):
        """Hour rows (oldest first) from `since`, each with its 'models'."""
        until = until if until is not None else 4102444800
        with self.store.h.lock:
            db = self.store.h.db
            hours = db.execute(
                'SELECT * FROM activity_hours WHERE hour>=? AND hour<? ORDER BY hour',
                (int(since), int(until)),
            ).fetchall()
            models = db.execute(
                'SELECT * FROM activity_hour_models WHERE hour>=? AND hour<? ORDER BY hour,'
                'ready_min DESC,model',
                (int(since), int(until)),
            ).fetchall()
        by_hour = {}
        for row in models:
            by_hour.setdefault(row['hour'], []).append(dict(row))
        return [{**dict(row), 'models': by_hour.get(row['hour'], [])} for row in hours]

    def report(self, now, hours=24):
        """GET /api/activity/hours: the last `hours` closed hours, newest last."""
        if not self.enabled:
            return {'available': False}
        hours = max(1, min(int(hours), KEEP_SECONDS // HOUR))
        since = int(now // HOUR) * HOUR - hours * HOUR
        return {
            'available': True,
            'keepDays': KEEP_SECONDS // 86400,
            'hours': self.rows(since),
        }
