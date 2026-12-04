"""Device-scoped evidence for model selection. Never backfills invented run time."""

import hashlib, math, sqlite3, statistics
from datetime import datetime
from evidence_memo import EvidenceMemo
from history import changed_rows, epoch, held_rows
from model_combinations import members
import model_names
import tiny_jobs as tiny


def device_id(state):
    value = state.get('attestation_public_key')
    return hashlib.sha256(value.encode()).hexdigest() if isinstance(value, str) and value else ''


def device_tables(db):
    """History tables scoped to one Mac's device key: those with account and device columns."""
    names = [
        name
        for (name,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    return [
        name
        for name in names
        if {'account', 'device'}
        <= {row[1] for row in db.execute('PRAGMA table_info("%s")' % name.replace('"', '""'))}
    ]


def context(at):
    d = datetime.fromtimestamp(at)
    return (int(d.weekday() >= 5), d.hour // 4)


# Readings arrive about every 15 s but can run late when the provider CLI is
# slow. Within one verified warm session, a gap up to this long is still
# continuous warm time; a restart changes the session and breaks continuity.
CONTINUITY_SECONDS = 35


class OptimizerStore:
    def __init__(self, history):
        self.h = history
        # () -> (model ids, catalog) the event text may name beyond its own model (the running
        # app's Darkbloom catalog and home: Optimizer.event_names), or None.
        self.names = None
        with history.lock:
            history.db.executescript("""
            CREATE TABLE IF NOT EXISTS opt_identity(device TEXT,provider TEXT,PRIMARY KEY(device,provider));
            CREATE TABLE IF NOT EXISTS opt_device_keys(device TEXT PRIMARY KEY,host TEXT,first_at REAL,last_at REAL);
            CREATE TABLE IF NOT EXISTS opt_key_merges(account TEXT,merged_device TEXT,PRIMARY KEY(account,merged_device));
            CREATE TABLE IF NOT EXISTS opt_credits(account TEXT,id INTEGER,provider TEXT,at REAL,model TEXT,micro_usd INTEGER,tokens INTEGER,PRIMARY KEY(account,id));
            CREATE INDEX IF NOT EXISTS opt_credit_time ON opt_credits(account,at);
            CREATE TABLE IF NOT EXISTS opt_other_credits(account TEXT,id INTEGER,provider TEXT,at REAL,kind TEXT,micro_usd INTEGER,PRIMARY KEY(account,id));
            CREATE TABLE IF NOT EXISTS workload_tokens(account TEXT,id INTEGER,prompt_tokens INTEGER,output_tokens INTEGER,PRIMARY KEY(account,id));
            CREATE TABLE IF NOT EXISTS opt_coverage(account TEXT,start REAL,end REAL,PRIMARY KEY(account,start));
            CREATE TABLE IF NOT EXISTS opt_minutes(account TEXT,device TEXT,at INTEGER,model TEXT,seconds REAL,jobs REAL,tokens REAL,busy REAL,PRIMARY KEY(account,device,at,model));
            CREATE TABLE IF NOT EXISTS opt_ready_minutes(account TEXT,device TEXT,at INTEGER,model TEXT,seconds REAL,jobs REAL,tokens REAL,busy REAL,PRIMARY KEY(account,device,at,model));
            CREATE TABLE IF NOT EXISTS opt_residency(account TEXT,device TEXT,at INTEGER,model TEXT,seconds REAL,PRIMARY KEY(account,device,at,model));
            CREATE TABLE IF NOT EXISTS opt_network(at INTEGER,model TEXT,active REAL,queued REAL,warm REAL,routable REAL,PRIMARY KEY(model,at));
            CREATE INDEX IF NOT EXISTS opt_network_time ON opt_network(at);
            CREATE TABLE IF NOT EXISTS opt_events(id INTEGER PRIMARY KEY,account TEXT,device TEXT,at REAL,kind TEXT,model TEXT,detail TEXT,downtime REAL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS opt_event_scope ON opt_events(account,device,at);
            """)
        # One per connection: its triggers call back into whichever memo registered last.
        if getattr(history, 'evidence_memo', None) is None:
            history.evidence_memo = EvidenceMemo(history)
        self.memo = history.evidence_memo
        self.refresh_statistics()

    def refresh_statistics(self):
        # Statistics taken while tables were small make SQLite drive queries from
        # the wrong table (a 30-day evidence read took ~13 s). optimize re-analyzes
        # only tables whose size changed about tenfold; the limit bounds each scan.
        with self.h.lock:
            self.h.db.execute('PRAGMA analysis_limit=1000')
            if sqlite3.sqlite_version_info >= (3, 46):
                self.h.db.execute('PRAGMA optimize=0x10002').fetchall()
            else:
                # Older SQLite (a system Python when running from source) ignores
                # 0x10000 and skips tables this connection hasn't queried yet, so
                # apply the same rule here: every table whose size changed tenfold.
                for table in self._stale_tables():
                    self.h.db.execute('ANALYZE "%s"' % table.replace('"', '""'))
            self.h.db.commit()

    def _stale_tables(self):
        db = self.h.db
        tables = [
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        ]
        analyzed = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='sqlite_stat1'").fetchone():
            for table, stat in db.execute('SELECT tbl, stat FROM sqlite_stat1'):
                rows = int(str(stat).split()[0]) if str(stat).split() else 0
                analyzed[table] = max(analyzed.get(table, 0), rows)
        for table in tables:
            rows = db.execute('SELECT count(*) FROM "%s"' % table.replace('"', '""')).fetchone()[0]
            before = analyzed.get(table)
            if before is None:
                if rows:
                    yield table
            elif max(rows, 1) >= 10 * max(before, 1) or max(before, 1) >= 10 * max(rows, 1):
                yield table

    def identity(self, device, provider):
        if not device or not provider:
            return
        with self.h.lock:
            self.h.db.execute('INSERT OR IGNORE INTO opt_identity VALUES(?,?)', (device, provider))
            self.h.db.commit()

    def follow_key(self, account, device, host, now, batch=2000, merge=True):
        """One history across Darkbloom device-key changes (DESIGN-NEXT §2). Call when the
        provider roster verifies `device`, the key this Mac's Darkbloom uses now; Darkbloom
        makes a new key when it can't use its keychain one (on every start in the worst case),
        and history is kept per (account, device).

        Records the key with this Mac's hardware (`host`: optimizer.mac_host(); the first
        host stays), then (unless merge=False) moves this account's rows from every other key
        verified on this Mac to `device`, so everything read under the current key (the
        30-day home rule, learning, excursions, the ledger) sees the whole history. Never
        merged: a key first verified on another Mac (this Mac was set up from that Mac's
        backup), keys used before this was recorded, and keys Darkbloom dropped before the
        roster listed them.

        Every table with account and device columns (all this Mac's own; the list is pinned by
        a test), in batches so the collector isn't held up; opt_identity's provider ids are
        copied (credits attribute through them). A row whose key already exists under the new
        key (the restart minute, recorded under both, never a complete warm minute) stays
        behind. An old key counts as merged for an account (opt_key_merges) only after all
        its rows moved, so a quit midway resumes at the next verification; a key in use again
        gets its history back. Returns {table: rows moved}."""
        if not account or not device or not host:
            return {}
        with self.h.lock:
            db = self.h.db
            db.execute(
                """INSERT INTO opt_device_keys VALUES(?,?,?,?) ON CONFLICT(device)
                DO UPDATE SET last_at=excluded.last_at""",
                (device, host, now, now),
            )
            db.execute('DELETE FROM opt_key_merges WHERE merged_device=?', (device,))
            db.commit()
            if not merge or db.execute(
                'SELECT host FROM opt_device_keys WHERE device=?', (device,)
            ).fetchone()[0] != host:
                return {}
            old_keys = [
                r[0]
                for r in db.execute(
                    """SELECT device FROM opt_device_keys k WHERE host=? AND device!=? AND NOT EXISTS(
                    SELECT 1 FROM opt_key_merges m WHERE m.account=? AND m.merged_device=k.device)
                    ORDER BY last_at""",
                    (host, device, account),
                )
            ]
            tables = device_tables(db) if old_keys else []
        moved = {}
        for old in old_keys:
            for table in tables:
                count = self._move_rows(table, account, old, device, batch)
                if count:
                    moved[table] = moved.get(table, 0) + count
            with self.h.lock:
                db = self.h.db
                db.commit()
                try:
                    count = db.execute(
                        'INSERT OR IGNORE INTO opt_identity SELECT ?,provider FROM opt_identity WHERE device=?',
                        (device, old),
                    ).rowcount
                    db.execute('INSERT OR IGNORE INTO opt_key_merges VALUES(?,?)', (account, old))
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            if count:
                moved['opt_identity'] = moved.get('opt_identity', 0) + count
        return moved

    def _move_rows(self, table, account, old, new, batch):
        quoted = '"%s"' % table.replace('"', '""')
        after, total = -1, 0
        while True:
            with self.h.lock:
                db = self.h.db
                db.commit()  # a rollback below must undo only this batch
                try:
                    ids = [
                        r[0]
                        for r in db.execute(
                            'SELECT rowid FROM %s WHERE account=? AND device=? AND rowid>? ORDER BY rowid LIMIT ?'
                            % quoted,
                            (account, old, after, batch),
                        )
                    ]
                    if not ids:
                        return total
                    total += db.execute(
                        'UPDATE OR IGNORE %s SET device=? WHERE account=? AND device=? AND rowid>? AND rowid<=?'
                        % quoted,
                        (new, account, old, after, ids[-1]),
                    ).rowcount
                    db.commit()
                except BaseException:
                    db.rollback()
                    raise
            after = ids[-1]
            if len(ids) < batch:
                return total

    def other_credits(self, account, rows):
        """Keep the earnings rows that are no job and no base reward (earning_kinds.extra_rows:
        Sandbox jobs, referral rewards), apart from opt_credits so nothing reads them as a model.
        Returns the ids not held before."""
        if not rows:
            return set()
        with self.h.lock:
            held = {
                r[0]
                for r in self.h.db.execute(
                    'SELECT id FROM opt_other_credits WHERE account=? AND id IN (%s)'
                    % ','.join('?' * len(rows)),
                    [account, *(r['id'] for r in rows)],
                )
            }
            self.h.db.executemany(
                'INSERT OR REPLACE INTO opt_other_credits VALUES(?,?,?,?,?,?)',
                [
                    (account, r['id'], r['_provider'], r['at'], r['kind'], r['microUsd'])
                    for r in rows
                ],
            )
            self.h.db.commit()
        return {r['id'] for r in rows} - held

    def credits(self, account, entries, now):
        rows = [
            (
                account,
                x['id'],
                x.get('provider_id', ''),
                epoch(x['created_at']),
                x.get('model', 'Unknown'),
                x['amount_micro_usd'],
                x.get('completion_tokens', 0),
            )
            for x in entries
        ]
        with self.h.lock:
            # A poll returns the newest 1,000 credits again: only rows new to the tables or
            # different from the held ones are written (each rewrite dirties its pages).
            held = changed_rows(
                self.h.db,
                'opt_credits',
                ('id', 'provider', 'at', 'model', 'micro_usd', 'tokens'),
                account,
                rows,
            )
            self.h.db.executemany(
                'INSERT OR REPLACE INTO opt_credits VALUES(?,?,?,?,?,?,?)', held.write
            )
            from workload import token_count

            # The upsert below keeps the held count where the new one is missing; an entry that
            # leaves the row as it is is not written.
            counts = held_rows(
                self.h.db,
                'workload_tokens',
                ('id', 'prompt_tokens', 'output_tokens'),
                account,
                [x['id'] for x in entries],
            )
            changes = []
            for x in entries:
                new = (token_count(x.get('prompt_tokens')), token_count(x.get('completion_tokens')))
                old = counts.get(x['id'])
                merged = (
                    new
                    if old is None
                    else tuple(o if n is None else n for n, o in zip(new, old[1:]))
                )
                if old is None or merged != old[1:]:
                    changes.append((account, x['id'], *new))
                    counts[x['id']] = (x['id'], *merged)
            self.h.db.executemany(
                """INSERT INTO workload_tokens VALUES(?,?,?,?) ON CONFLICT(account,id) DO UPDATE SET
              prompt_tokens=COALESCE(excluded.prompt_tokens,workload_tokens.prompt_tokens),
              output_tokens=COALESCE(excluded.output_tokens,workload_tokens.output_tokens)""",
                changes,
            )
            # Overlapping latest-N polls establish continuous coverage, including idle time.
            start = min((r[3] for r in rows), default=now)
            overlaps = self.h.db.execute(
                'SELECT start,end FROM opt_coverage WHERE account=? AND end>=? AND start<=?',
                (account, start, now),
            ).fetchall()
            if not rows:
                # Consecutive empty account responses include observed idle time.
                overlaps = self.h.db.execute(
                    'SELECT start,end FROM opt_coverage WHERE account=? ORDER BY end DESC LIMIT 1',
                    (account,),
                ).fetchall()
            end = now
            if overlaps:
                start = min(start, min(r['start'] for r in overlaps))
                end = max(end, max(r['end'] for r in overlaps))
                self.h.db.execute(
                    'DELETE FROM opt_coverage WHERE account=? AND end>=? AND start<=?',
                    (account, start, end),
                )
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_coverage VALUES(?,?,?)', (account, start, end)
            )
            self.h.db.commit()

    def sample(self, account, device, start, end, model, jobs, tokens, busy, all_warm=False):
        # Explicit proof is supplied only after both daemon endpoints pass the
        # shared readiness gate. Old opt_minutes have no such provenance.
        if (
            not all_warm
            or not account
            or not device
            or not model
            or not 0 < end - start <= CONTINUITY_SECONDS
        ):
            return
        duration = end - start
        with self.h.lock:
            while start < end:
                minute = int(start // 60) * 60
                stop = min(end, minute + 60)
                seconds = stop - start
                fraction = seconds / duration
                self.h.db.execute(
                    """INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(account,device,at,model) DO UPDATE SET
                seconds=seconds+excluded.seconds,jobs=jobs+excluded.jobs,tokens=tokens+excluded.tokens,busy=busy+excluded.busy""",
                    (
                        account,
                        device,
                        minute,
                        model,
                        seconds,
                        jobs * fraction,
                        tokens * fraction,
                        seconds * bool(busy),
                    ),
                )
                if len(members(model)) == 2 and all_warm:
                    self.h.db.execute(
                        """INSERT INTO opt_residency VALUES(?,?,?,?,?) ON CONFLICT(account,device,at,model)
                        DO UPDATE SET seconds=seconds+excluded.seconds""",
                        (account, device, minute, model, seconds),
                    )
                start = stop

    def network(self, at, models):
        rows = []
        for m in models:
            values = [
                m.get(k)
                for k in (
                    'active_requests',
                    'queued_requests',
                    'warm_providers',
                    'routable_providers',
                )
            ]
            if isinstance(m.get('id'), str) and all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(v)
                and v >= 0
                for v in values
            ):
                rows.append((int(at), m['id'], *values))
        with self.h.lock:
            self.h.db.executemany('INSERT OR IGNORE INTO opt_network VALUES(?,?,?,?,?,?)', rows)
            self.h.db.commit()

    def event(self, account, device, at, kind, model, detail, downtime=0):
        detail = OptimizerStore.shown(self, detail, model)  # also for test fakes that reuse event
        with self.h.lock:
            self.h.db.execute(
                'INSERT INTO opt_events(account,device,at,kind,model,detail,downtime) VALUES(?,?,?,?,?,?,?)',
                (account, device, at, kind, model, detail, max(0, downtime)),
            )
            self.h.db.commit()

    def shown(self, detail, model):
        """`detail` with models by their display names (beta 57: every stored event, from any
        lane): the event's own model, plus the ids self.names gives. A leading "Loading <id>"
        stays raw; idempotent over text already named (manager.log_event); never fails an event
        write over a name (the raw text)."""
        try:
            ids, catalog = (), None
            names = getattr(self, 'names', None)
            if callable(names):
                ids, catalog = names()
            return model_names.event_text(detail, {model, *(ids or ())}, catalog)
        except Exception:
            return detail

    def served_minutes(self, device, model, start):
        """Complete verified ready minutes this device served `model` alone since `start`.

        Any account: it proves the runtime ran here. Same complete-minute rule as evidence().
        """
        with self.h.lock:
            return self.h.db.execute(
                """SELECT COUNT(*) FROM opt_ready_minutes WHERE device=? AND model=? AND at>=?
                AND seconds>=59.999999 AND seconds<=60.000001""",
                (device, model, start),
            ).fetchone()[0]

    def tiny_jobs(self, account, device, now, seconds=tiny.WINDOW_SECONDS):
        """tiny_jobs.summarize over this Mac's paid jobs in the last `seconds` (base rewards and
        refunds left out); None without an identity."""
        if not account or not device:
            return None
        with self.h.lock:
            row = self.h.db.execute(
                """SELECT COUNT(*),COALESCE(SUM(c.micro_usd<=?),0) FROM opt_credits c
                WHERE c.account=? AND c.at>=? AND c.at<=? AND c.model!='base_reward'
                AND typeof(c.micro_usd) IN ('integer','real') AND c.micro_usd>=0
                AND c.provider IN (SELECT provider FROM opt_identity WHERE device=?)""",
                (tiny.TINY_MICRO_USD, account, now - seconds, now, device),
            ).fetchone()
            base = self.h.db.execute(
                """SELECT COUNT(*),COALESCE(SUM(micro_usd),0)/1000000.0 FROM credits
                WHERE account=? AND at>=? AND at<=? AND model='base_reward'""",
                (account, now - seconds, now),
            ).fetchone()
        return tiny.summarize(row[0], row[1], seconds, base[1], base[0])

    def evidence(self, account, device, start, end, now):
        # A 2-minute settlement lag plus verified poll coverage prevents a fresh, unpaid
        # minute from becoming evidence of zero revenue. Require a complete warm
        # minute so a cold boundary cannot contribute its whole-minute credits.
        end = min(end, now - 120)
        # Ready minutes are whole minutes (sample()), so the window reads exactly the minutes
        # first..last: at>=start and at+60<=end. Credits and residency only count inside them.
        first = math.ceil(start / 60) * 60
        last = math.floor((end - 60) / 60) * 60
        key = (account, device, first, last)
        memo = getattr(self, 'memo', None)
        # On the writer the read sees every write; on a read_view snapshot, the state taken
        # just before its snapshot began. Any other connection: no reuse.
        if memo is None:
            before = None
        elif self.h is memo.h:
            before = memo.state()
        else:
            before = getattr(self.h, 'snapshot', None)
        groups = memo.get(key, before[0]) if before else None
        if groups is None:
            groups = self._evidence_groups(account, device, first, last)
            if before:
                memo.put(key, groups, before)
        with self.h.lock:
            delays = self.h.db.execute(
                """SELECT model,SUM(downtime) AS seconds FROM opt_events WHERE account=? AND device=? AND at>=? AND at<? GROUP BY model""",
                (account, device, start, end),
            ).fetchall()
        return self._evidence_output(groups, delays, now)

    def _evidence_groups(self, account, device, first, last):
        """Per-model totals of the verified warm minutes first..last (inclusive) and their
        credits. Shared between callers through self.memo: never modified once built."""
        start, end = first, last + 60
        with self.h.lock:
            db = self.h.db
            rows = db.execute(
                """SELECT m.* FROM opt_ready_minutes m WHERE account=? AND device=? AND at>=? AND at+60<=? AND seconds>=59.999999 AND seconds<=60.000001
              AND EXISTS(SELECT 1 FROM opt_coverage c WHERE c.account=m.account AND c.start<=m.at AND c.end>=m.at+60) ORDER BY at""",
                (account, device, start, end),
            ).fetchall()
            # A provider list built once, not a JOIN or EXISTS: with stale statistics
            # those loop every known provider per credit or per window (~13 s / 30 days).
            credits = db.execute(
                """SELECT CAST(c.at/60 AS INT)*60 AS at,c.model,SUM(c.micro_usd)/1000000.0 AS usd,
              COUNT(*)-COALESCE(SUM(c.micro_usd>=0 AND c.micro_usd<=?),0) AS paidJobs,
              COALESCE(SUM(c.micro_usd>=0 AND c.micro_usd<=?),0) AS tinyJobs
              FROM opt_credits c WHERE c.account=? AND c.at>=? AND c.at<? AND c.model!='base_reward'
              AND c.provider IN (SELECT provider FROM opt_identity WHERE device=?)
              GROUP BY CAST(c.at/60 AS INT),c.model""",
                (tiny.TINY_MICRO_USD, tiny.TINY_MICRO_USD, account, start, end, device),
            ).fetchall()
            residency = {
                (r['at'], r['model']): r['seconds']
                for r in db.execute(
                    'SELECT at,model,seconds FROM opt_residency WHERE account=? AND device=? AND at>=? AND at<?',
                    (account, device, start, end),
                )
            }
        paid = {(r['at'], r['model']): r for r in credits}
        groups = {}
        for r in rows:
            # The nearly complete minute is the denominator. Include actual credited
            # inference revenue for that exact provider, concrete model and minute only.
            g = groups.setdefault(
                r['model'],
                {
                    'seconds': 0,
                    'usd': 0,
                    'jobs': 0,
                    'tinyJobs': 0,
                    'localJobs': 0,
                    'tokens': 0,
                    'busy': 0,
                    'dates': set(),
                    'blocks': {},
                    'contexts': {},
                    'minutes': [],
                    'warmSeconds': 0,
                    'perModel': {},
                },
            )
            p = {'usd': 0, 'paidJobs': 0, 'tinyJobs': 0}
            for model in members(r['model']):
                credit = paid.get((r['at'], model), {'usd': 0, 'paidJobs': 0, 'tinyJobs': 0})
                p['usd'] += credit['usd']
                p['paidJobs'] += credit['paidJobs']
                p['tinyJobs'] += credit['tinyJobs']
                share = g['perModel'].setdefault(model, {'usd': 0, 'jobs': 0})
                share['usd'] += credit['usd']
                share['jobs'] += credit['paidJobs']
            g['warmSeconds'] += min(r['seconds'], residency.get((r['at'], r['model']), 0))
            g['seconds'] += r['seconds']
            g['usd'] += p['usd']
            g['jobs'] += p['paidJobs']
            g['tinyJobs'] += p['tinyJobs']
            g['localJobs'] += r['jobs']
            g['tokens'] += r['tokens']
            g['busy'] += r['busy']
            g['dates'].add(datetime.fromtimestamp(r['at']).date().isoformat())
            block = int(r['at'] // 7200)
            g['blocks'][block] = g['blocks'].get(block, 0) + r['seconds']
            key = context(r['at'])
            c = g['contexts'].setdefault(key, {'seconds': 0, 'usd': 0})
            c['seconds'] += r['seconds']
            c['usd'] += p['usd']
            g['minutes'].append(
                {
                    'at': r['at'],
                    'usd': p['usd'],
                    'seconds': r['seconds'],
                    'paidJobs': p['paidJobs'],
                    'tinyJobs': p['tinyJobs'],
                    'requests': r['jobs'],
                    'tokens': r['tokens'],
                    'busy': r['busy'],
                }
            )
        return groups

    def _evidence_output(self, groups, delays, now):
        """evidence()'s result: fresh dicts and lists on every call, so no caller can change
        another's (or the memo's) copy."""
        costs = {r['model']: r['seconds'] for r in delays}
        output = {}
        for model, g in groups.items():
            seconds = g['seconds']
            cost = costs.get(model, 0)
            rate = g['usd'] * 3600 / seconds
            c = g['contexts'].get(context(now), {'seconds': 0, 'usd': 0})
            weight = min(0.5, c['seconds'] / 14400) if c['seconds'] >= 3600 else 0
            contextual = c['usd'] * 3600 / c['seconds'] if c['seconds'] else rate
            full_blocks = sum(s >= 5400 for s in g['blocks'].values())
            tested = seconds >= 21600 and len(g['dates']) >= 2 and full_blocks >= 3
            eligible = tested and g['jobs'] >= 20
            output[model] = {
                'hours': seconds / 3600,
                'usd': g['usd'],
                'jobs': g['jobs'],
                'tinyJobs': g['tinyJobs'],
                'localJobs': round(g['localJobs']),
                'tokens': round(g['tokens']),
                'usdPerHour': rate,
                'jobsPerHour': g['jobs'] * 3600 / seconds,
                'tokensPerSecond': g['tokens'] / seconds,
                'busyPercent': g['busy'] * 100 / seconds,
                'days': len(g['dates']),
                'blocks': full_blocks,
                'switchMinutes': cost / 60,
                'tested': tested,
                'eligible': eligible,
                'score': (1 - weight) * rate + weight * contextual,
                'contextHours': c['seconds'] / 3600,
                'bothWarmPercent': g['warmSeconds'] * 100 / seconds
                if len(members(model)) == 2
                else None,
                'perModel': {m: dict(v) for m, v in g['perModel'].items()},
                'timeSlots': [
                    {
                        'weekend': bool(k[0]),
                        'hour': k[1] * 4,
                        'hours': v['seconds'] / 3600,
                        'usdPerHour': v['usd'] * 3600 / v['seconds'],
                    }
                    for k, v in sorted(g['contexts'].items())
                ],
                'minutes': [dict(m) for m in g['minutes']],
            }
        return output

    def summary(self, account, device, start, end, now):
        evidence = self.evidence(account, device, start, end, now)
        with self.h.lock:
            rows = self.h.db.execute(
                """SELECT model,AVG(active) AS active,AVG(queued) AS queued,AVG(warm) AS warm,
                AVG((active+queued)/MAX(1,warm)) AS pressure,COUNT(*) AS samples,MIN(at) AS first,MAX(at) AS last
                FROM opt_network WHERE at>=? AND at<=? GROUP BY model""",
                (start, end),
            ).fetchall()
            recent = self.h.db.execute(
                """SELECT model,AVG(active+queued) AS recentLoad,AVG((active+queued)/MAX(1,warm)) AS recentPressure,COUNT(*) AS recentSamples,
                MAX(at)-MIN(at) AS recentSpan FROM opt_network WHERE at>=? AND at<=? GROUP BY model""",
                (now - 1800, now),
            ).fetchall()
            events = self.h.db.execute(
                'SELECT at,kind,model,detail,downtime FROM opt_events WHERE account=? AND device=? ORDER BY at DESC LIMIT 40',
                (account, device),
            ).fetchall()
            coverage = self.h.db.execute(
                'SELECT MIN(at),MAX(at) FROM opt_ready_minutes WHERE account=? AND device=?',
                (account, device),
            ).fetchone()
        demand = {r['model']: dict(r) for r in rows}
        for r in recent:
            if r['model'] in demand:
                demand[r['model']].update(dict(r))
        return evidence, demand, [dict(r) for r in events], list(coverage)

    def chart(self, account, device, model, start, end, now):
        evidence = self.evidence(account, device, start, end, now).get(model, {})
        minutes = evidence.get('minutes', [])
        with self.h.lock:
            rows = self.h.db.execute(
                'SELECT at,active,queued,warm FROM opt_network WHERE model=? AND at>=? AND at<=? ORDER BY at',
                (model, start, end),
            ).fetchall()
        all_times = [r['at'] for r in rows] + [r['at'] for r in minutes]
        if not all_times:
            return {
                'samples': [],
                'bucketSeconds': 60,
                'coverageStart': None,
                'coverageEnd': None,
                'count': 0,
            }
        low, high = min(all_times), max(all_times)
        step = max(60, math.ceil((high - low) / 300 / 60) * 60)
        groups = {}
        for r in rows:
            key = int(r['at'] // step) * step
            g = groups.setdefault(key, {'load': [], 'pressure': [], 'usd': 0, 'seconds': 0})
            g['load'].append(r['active'] + r['queued'])
            g['pressure'].append((r['active'] + r['queued']) / max(1, r['warm']))
        for r in minutes:
            key = int(r['at'] // step) * step
            g = groups.setdefault(key, {'load': [], 'pressure': [], 'usd': 0, 'seconds': 0})
            g['usd'] += r['usd']
            g['seconds'] += r['seconds']
        samples = []
        previous = None
        for at, g in sorted(groups.items()):
            if previous is not None and at - previous > step * 2:
                samples.append(
                    {
                        'at': previous + step,
                        'activeRequests': None,
                        'pressure': None,
                        'usdPerHour': None,
                    }
                )
            samples.append(
                {
                    'at': at,
                    'activeRequests': statistics.mean(g['load']) if g['load'] else None,
                    'pressure': statistics.mean(g['pressure']) if g['pressure'] else None,
                    'usdPerHour': g['usd'] * 3600 / g['seconds'] if g['seconds'] else None,
                }
            )
            previous = at
        return {
            'samples': samples,
            'bucketSeconds': step,
            'coverageStart': low,
            'coverageEnd': high,
            'count': len(all_times),
        }
