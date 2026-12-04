"""Reuse of OptimizerStore.evidence()'s per-minute aggregation between callers.

A 30-day evidence read costs about half a second (a 45k-row scan plus Python grouping), and
the Manager, Pays now, the projection, alerts and baselines each ask for it every minute with
slightly different windows. The aggregation depends only on rows whose minute lies in the
window's whole minutes [first, last], so it is kept per (account, device, first, last) and
dropped the moment any row it could have read changes:

- SQLite triggers on the writer connection report every insert, update and delete in the
  tables the aggregation reads, with the row's minute. Every write path is covered, including
  ones added later, without each one having to remember to invalidate.
- A change to a minute at or before `last` drops the entry. A change after `last` (the minute
  being sampled right now) cannot affect it and leaves it.
- Coverage and identity changes, and any commit from another connection (PRAGMA data_version),
  drop everything.
- A result is stored only if no change it could depend on is still uncommitted when its read
  began, so a snapshot that misses an uncommitted row is never kept.
"""

import threading

# Tables evidence() groups from. opt_events (switch downtime) is read fresh on every call.
MINUTE_TABLES = ('opt_ready_minutes', 'opt_residency', 'opt_credits')
WHOLE_TABLES = ('opt_coverage', 'opt_identity')
LIMIT = 4  # windows kept; one 30-day window is ~45k small dicts


class EvidenceMemo:
    def __init__(self, history):
        self.h = history  # the writer; a read view's copy of the store shares this object
        self.lock = threading.Lock()
        self.entries = {}  # key -> (groups, data_version)
        self.seq = 0  # bumped on every change the triggers report
        self.pending = None  # earliest minute changed since the writer was last seen committed
        self.everything = False  # an uncommitted coverage/identity change
        self.install()

    def install(self):
        db = self.h.db
        with self.h.lock:
            db.create_function('bg_evidence_changed', 1, self.changed)
            for table in MINUTE_TABLES:
                # opt_ready_minutes and opt_residency hold whole minutes; a credit counts in the
                # minute its time falls in (CAST(at/60 AS INT)*60 in evidence()).
                for op, row in (('INSERT', 'NEW'), ('UPDATE', 'NEW'), ('DELETE', 'OLD')):
                    minute = f'CAST({row}.at/60 AS INT)*60'
                    if op == 'UPDATE':  # a row moved to another minute changes both
                        minute = f'MIN(CAST(OLD.at/60 AS INT)*60,CAST(NEW.at/60 AS INT)*60)'
                    db.execute(
                        f'CREATE TEMP TRIGGER IF NOT EXISTS bg_ev_{table}_{op.lower()} AFTER {op} '
                        f'ON main.{table} BEGIN SELECT bg_evidence_changed({minute}); END'
                    )
            for table in WHOLE_TABLES:
                for op in ('INSERT', 'UPDATE', 'DELETE'):
                    db.execute(
                        f'CREATE TEMP TRIGGER IF NOT EXISTS bg_ev_{table}_{op.lower()} AFTER {op} '
                        f'ON main.{table} BEGIN SELECT bg_evidence_changed(NULL); END'
                    )

    def changed(self, minute):
        """Trigger callback, on the writer's thread inside its statement. Never raises."""
        try:
            with self.lock:
                self.seq += 1
                if minute is None:
                    self.everything = True
                    self.entries.clear()
                    return None
                self.pending = minute if self.pending is None else min(self.pending, minute)
                for key in [k for k in self.entries if minute <= k[3]]:
                    del self.entries[key]
        except Exception:
            with self.lock:
                self.everything = True
                self.entries.clear()
        return None

    def state(self):
        """(data_version, change count, earliest uncommitted minute or None, uncommitted
        coverage/identity change) as of now, clearing what the writer has since committed."""
        with self.h.lock:
            version = self.h.db.execute('PRAGMA data_version').fetchone()[0]
            open_ = self.h.db.in_transaction
            with self.lock:
                if not open_:
                    self.pending, self.everything = None, False
                return version, self.seq, self.pending, self.everything

    def get(self, key, version):
        with self.lock:
            found = self.entries.get(key)
            if found is None or found[1] != version:
                return None
            self.entries[key] = self.entries.pop(key)  # most recently used last
            return found[0]

    def put(self, key, groups, before):
        """Keep `groups` read for `key` after state() returned `before`, unless a change it
        could depend on was uncommitted then, or anything changed while it was read."""
        version, seq, pending, everything = before
        if everything or (pending is not None and pending <= key[3]):
            return
        with self.lock:
            if self.seq != seq:
                return
            self.entries[key] = (groups, version)
            while len(self.entries) > LIMIT:
                del self.entries[next(iter(self.entries))]
