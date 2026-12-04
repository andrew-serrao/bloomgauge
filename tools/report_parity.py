"""Compare two code trees' report outputs (and timings) on copies of a BloomGauge database.

Built for the beta 48 speed work (model statistics, 30/90-day charts): every report must stay
identical, floats bit for bit. Never point it at the live database; it refuses the app's data
folder. Make the copies first (read-only backup of the live file, then one copy per side):

  sqlite3 "file:$HOME/Library/Application Support/Bloom Dashboard Beta/history.sqlite3?mode=ro" \\
      ".backup /tmp/parity/copy.sqlite3"
  cp /tmp/parity/copy.sqlite3 /tmp/parity/old.sqlite3
  cp /tmp/parity/copy.sqlite3 /tmp/parity/new.sqlite3
  git worktree add /tmp/parity/before 41396b9
  python3 tools/report_parity.py /tmp/parity/before/native native \\
      /tmp/parity/old.sqlite3 /tmp/parity/new.sqlite3 [--now T] [--timezone Z] [--repeat N]

Each side runs in its own process on its own copy (opening a store analyzes and may migrate
it). The account, Mac and models are the busiest ones in the copy. Exit status 1 if any report
differs.
"""

import argparse
import json
import os
import pathlib
import statistics
import subprocess
import sys
import tempfile
import time

LIVE = pathlib.Path.home() / 'Library' / 'Application Support'


def side(native, database, out, now, timezone, repeat):
    sys.dont_write_bytecode = True
    sys.path.insert(0, native)
    from zoneinfo import ZoneInfo

    from history import History
    from optimizer_store import OptimizerStore
    import daily_earnings
    import demand_baselines
    import earnings_outlook
    import model_history
    import model_insights
    import workload

    history = History(database)
    store = OptimizerStore(history)
    db = history.db
    account, device = db.execute(
        'SELECT account,device FROM opt_ready_minutes GROUP BY 1,2 ORDER BY COUNT(*) DESC LIMIT 1'
    ).fetchone()
    now = now or db.execute('SELECT MAX(at) FROM opt_network').fetchone()[0] + 40.25
    models = sorted(
        {r[0] for r in db.execute('SELECT DISTINCT model FROM opt_network')}
        | {r[0] for r in db.execute('SELECT DISTINCT model FROM opt_ready_minutes')}
    )[:31] + ['not-a-model']
    zone = ZoneInfo(timezone)
    day = 86400
    reports = {
        'model statistics': lambda: model_insights.report(
            store, account, device, models, zone, now, None
        ),
        'model statistics (one model)': lambda: model_insights.report(
            store, account, device, models[:1], zone, now, None
        ),
    }
    for days in (30, 90):
        start = now - days * day
        reports.update(
            {
                f'daily earnings {days}d': lambda s=start: daily_earnings.report(
                    store, account, device, s, now, now, timezone
                ),
                f'earnings outlook {days}d': lambda s=start: earnings_outlook._historical_report(
                    store, account, device, s, now, now, {}
                ),
                f'workload {days}d': lambda s=start: workload.workload(
                    store, account, device, s, now, now
                ),
                f'demand baselines {days}d': lambda s=start: demand_baselines.report(
                    store, account, device, s, now, now, {}
                ),
                f'model history {days}d': lambda s=start: model_history.model_history(
                    store, account, device, s, now, now, None, {}
                ),
                f'Mac chart {days}d': lambda s=start: history.chart(s, now),
                f'output chart {days}d': lambda s=start: history.hourly_output(s, now),
                f'credits {days}d': lambda s=start: history.credits(account, s, now, 1, 100),
            }
        )
    reports['earnings outlook (past window)'] = lambda: earnings_outlook._historical_report(
        store, account, device, now - 20 * day, now - 10 * day + 1234.5, now, {}
    )
    results, timings = {}, {}
    for name, report in reports.items():
        for attempt in range(repeat):
            began = time.perf_counter()
            value = report()
            timings.setdefault(name, []).append(time.perf_counter() - began)
            if not attempt:
                # Key order is part of the response, so it is compared too.
                results[name] = json.dumps(value, default=str)
    pathlib.Path(out).write_text(json.dumps({'results': results, 'timings': timings}))


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('old_native')
    parser.add_argument('new_native')
    parser.add_argument('old_db')
    parser.add_argument('new_db')
    parser.add_argument('--now', type=float, default=None)
    parser.add_argument('--timezone', default='America/Chicago')
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--side', nargs=3, metavar=('NATIVE', 'DB', 'OUT'), help=argparse.SUPPRESS)
    args = parser.parse_args()
    for path in (args.old_db, args.new_db):
        resolved = pathlib.Path(path).resolve()
        if LIVE in resolved.parents or resolved.parent.name in ('Bloom Dashboard', 'Bloom Dashboard Beta'):
            sys.exit(f'{path}: use a copy, never the live database')
    if args.side:
        return side(*args.side, args.now, args.timezone, args.repeat)
    sides = {}
    with tempfile.TemporaryDirectory() as folder:
        for label, native, database in (
            ('old', args.old_native, args.old_db),
            ('new', args.new_native, args.new_db),
        ):
            out = os.path.join(folder, label + '.json')
            subprocess.run(
                [sys.executable, '-B', __file__, *sys.argv[1:], '--side', native, database, out],
                check=True,
            )
            sides[label] = json.loads(pathlib.Path(out).read_text())
    old, new = sides['old'], sides['new']
    different = 0
    # First = the first call in a fresh process; warm = the median of the later calls.
    print(f'{"report":34s} {"result":10s} {"old s first/warm":>18s} {"new s first/warm":>18s}')
    for name in old['results']:
        same = old['results'][name] == new['results'].get(name)
        different += not same
        cells = [
            f'{t[0]:.3f}/{statistics.median(t[1:] or t):.3f}'
            for t in (old['timings'][name], new['timings'][name])
        ]
        print(f'{name:34s} {"IDENTICAL" if same else "DIFFERENT":10s} {cells[0]:>18s} {cells[1]:>18s}')
    return 1 if different else 0


if __name__ == '__main__':
    sys.exit(main())
