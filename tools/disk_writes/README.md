# Disk-write probe

Measures how much the BloomGauge collector writes to disk, and which SQL call site wrote it.
Linux only (it reads `/proc/thread-self/io`). It runs the real collector against a fake
Darkbloom daemon and a fake earnings API, with no network.

```
python3 tools/disk_writes/seed.py /tmp/seed.sqlite3 --days 45     # about 2.4 GB, takes a minute
python3 tools/disk_writes/run.py 240 --warmup 40 --seed /tmp/seed.sqlite3 --root /tmp/run
```

The seed is 45 days of a serving Mac: 5,500 credits a day (247k rows), per-second samples,
per-minute ledgers. `run.py` copies it, warms up, then counts bytes written per call site for
the given seconds. A commit flushes everything pending on the shared connection, so the split
between call sites is approximate; the total is exact.

## Result (45-day seed, 240 s window)

| | GB/day |
|---|---|
| main d422eae | 75.95 |
| this change | 2.47 |

On main, `live_earnings.py api_hourly_snapshot` wrote 71.1 GB/day. Its `GROUP BY ... ORDER BY`
over the whole credit ledger is bigger than SQLite's default 2 MB cache, so SQLite sorted it in
a temp file on the SSD (16 MB per run, every 20 s poll). `PRAGMA temp_store=MEMORY` on every
history connection keeps those sorts in RAM. The credit ledgers also stopped rewriting the 1,000
rows each poll returns again (1.3 GB/day each); only new or changed rows are written now.

What remains is small steady writes: `local_activity.observe` and `provider_sessions.save`
commit every ~3 s (about 0.8 GB/day each).
