"""Keep high-volume, fine-grained history for 90 days.

Without this the database only grew (~45 MB a day in Sep 2026). Only
per-second samples and passive journals are trimmed; the optimizer's own
evidence (credits, ready minutes, network demand, runs, events) is kept, and
90 days covers the longest chart range. Deletes run in small batches so the
one-second sampler never waits long for the history lock; freed pages are
reused by SQLite, so the file stops growing rather than shrinking. A table
listed as (column, seconds) keeps that long instead. A table in SIZE_CAPS also
loses its oldest rows while its bulk column holds more than the cap.
"""

import logging
import time

log = logging.getLogger('bloom.retention')

KEEP_SECONDS = 90 * 86400
BATCH = 5000
EVERY_SECONDS = 86400
FIRST_RUN_SECONDS = 600
# table -> its time column (all in Unix seconds), or (column, seconds to keep)
TABLES = {
    'samples': 'at',
    'pulse_rates': 'at',
    'traffic_intervals': 'end',
    'opportunity_observations': 'at',
    'concurrency_observations': 'at',
    'disk_writes': ('at', 30 * 86400),  # one row every 5 minutes, disk_writes.py
    'activity_hours': ('hour', 30 * 86400),  # one row an hour, activity_hours.py
    'activity_hour_models': ('hour', 30 * 86400),
    'manager_mode_minutes': ('at', 30 * 86400),  # one row a minute, manager_usage.py
    'earnings_forecast_observations': 'created_at',
    'network_cell_rates': ('hour', 30 * 86400),  # public aggregates, network_evidence.py
    'network_cell_10m': 'hour',  # public 10-minute aggregates, network_cells10m.py (B33)
    'model_catalog_events': 'at',  # network news, model_catalog_watch.py
    'network_incidents': 'start',  # Darkbloom outages (aggregates only), network_health.py
}
# table -> (column holding its bulk, bytes it may hold), for tables that grow with Darkbloom's
# network rather than with time alone. Integer time columns only.
SIZE_CAPS = {
    # ~38 MB in 90 days on Oct 1's network; ~50 MB on disk at most however many cells come.
    'network_cell_10m': ('data', 48_000_000),
}


def size_cutoff(history, table, column, bulk, cap):
    """The time below which `table`'s rows go so that `bulk` holds at most `cap` bytes, newest
    rows kept first; None when it holds less."""
    with history.lock:
        rows = history.db.execute(
            f'SELECT {column},length({bulk}) FROM {table} ORDER BY {column} DESC'
        ).fetchall()
    total = 0
    for value, size in rows:
        total += size or 0
        if total > cap:
            return value + 1
    return None


def prune(history, now, keep=KEEP_SECONDS, pause=0.05):
    """Delete rows older than keep (or the table's own period); returns {table: rows deleted}."""
    deleted = {}
    with history.lock:
        present = {
            r[0] for r in history.db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    for table, spec in TABLES.items():
        if table not in present:
            continue
        column, seconds = spec if isinstance(spec, tuple) else (spec, keep)
        cutoff = now - seconds
        if table in SIZE_CAPS:
            bulk, cap = SIZE_CAPS[table]
            full = size_cutoff(history, table, column, bulk, cap)
            if full is not None and full > cutoff:
                log.info('%s holds over %d MB: rows before %d go', table, cap // 10**6, full)
                cutoff = full
        total = 0
        while True:
            with history.lock:
                # Oldest rows have the lowest rowids, so this finds them without a full scan.
                n = history.db.execute(
                    f'DELETE FROM {table} WHERE rowid IN (SELECT rowid FROM {table} WHERE {column}<? LIMIT ?)',
                    (cutoff, BATCH),
                ).rowcount
                history.db.commit()
            total += max(0, n)
            if n < BATCH:
                break
            time.sleep(pause)
        if total:
            deleted[table] = total
    if deleted:
        log.info('Retention removed rows older than %d days: %s', keep // 86400, deleted)
    return deleted


def loop(history, stop, clock=time.time):
    if stop.wait(FIRST_RUN_SECONDS):
        return
    while True:
        try:
            prune(history, clock())
        except Exception:
            log.exception('Retention pass failed')
        if stop.wait(EVERY_SECONDS):
            return
