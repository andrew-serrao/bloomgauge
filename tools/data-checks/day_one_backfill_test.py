#!/usr/bin/env python3
"""Day-one back-fill test: how far off is a pay-by-load curve built from credits alone?

A new Mac sees its latest 1,000 Darkbloom earnings but not the minutes it sat ready earning
nothing. This compares, on a Mac that has both, per model and per demand bin of the hosted
file's HOURLY network pressure (the only history a new Mac could fetch):
  real      = credit dollars in the hour / ready hours in the hour (ready >= 30 min; idle hours count 0)
  backfill  = credit dollars in the hour (only hours with a credit; the whole hour assumed ready)
and the hosted hour-mean pressure against this Mac's own (active + queued) / warm readings.

Read-only: opens a copy of the history DB made with VACUUM INTO, writes one CSV and a printed
table, sends nothing. The only network call is the public hosted file. No account, device or
provider id is read into the output.

  sqlite3 "file:$HOME/Library/Application Support/Bloom Dashboard Beta/history.sqlite3?mode=ro" \
    "VACUUM INTO '$HOME/Documents/day-one-copy.sqlite3'"
  python3 tools/data-checks/day_one_backfill_test.py --db ~/Documents/day-one-copy.sqlite3 \
    --out ~/Documents/day-one-backfill.csv
"""
import argparse
import csv
import json
import pathlib
import sqlite3
import statistics
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone

HOSTED = 'https://bloomformac.com/api/network/v1'
EDGES = [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2]  # the hosted file's zone edges
MIN_READY_SECONDS = 1800


def bin_of(p):
    b = 0
    for i, edge in enumerate(EDGES):
        if p >= edge:
            b = i
    return b


def hosted_pressure(path):
    """{(model, hour_epoch): pressure} from the hosted file's network hourly series."""
    if path:
        data = json.loads(pathlib.Path(path).expanduser().read_text())
    else:
        # The site refuses Python's default user agent (HTTP 403); the app sends this one.
        request = urllib.request.Request(
            HOSTED, headers={'Accept': 'application/json', 'User-Agent': 'BloomGauge-NetworkView/1'})
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read())
    start = datetime.fromisoformat(data['time']['hour_start'].replace('Z', '+00:00')).timestamp()
    out = {}
    for series in data['network']['series']:
        model = data['models'][series['m']]
        for i, value in enumerate(series['pressure']):
            if isinstance(value, (int, float)):
                out[(model, int(start // 3600) + series['t0'] + i)] = value
    return out, int(start // 3600)


def median(values):
    return round(statistics.median(values), 6) if values else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True, help='a VACUUM INTO copy, never the live file')
    ap.add_argument('--out', required=True)
    ap.add_argument('--hosted', help='a saved copy of the hosted file (default: fetch it)')
    args = ap.parse_args()
    pressure, first_hour = hosted_pressure(args.hosted)
    db = sqlite3.connect('file:%s?mode=ro' % pathlib.Path(args.db).expanduser(), uri=True)
    lo = first_hour * 3600
    credit = defaultdict(float)  # (model, hour) -> dollars; base rewards are separate rows with no model split here
    for model, at, micro in db.execute(
            'SELECT model, at, micro_usd FROM opt_credits WHERE at >= ? AND micro_usd > 0', (lo,)):
        credit[(model, int(at // 3600))] += micro / 1e6
    ready = defaultdict(float)  # (model, hour) -> ready seconds
    for model, at, seconds in db.execute(
            'SELECT model, at, seconds FROM opt_ready_minutes WHERE at >= ?', (lo,)):
        ready[(model, int(at // 3600))] += seconds
    own = defaultdict(list)  # (model, hour) -> own pressure readings
    for model, at, active, queued, warm in db.execute(
            'SELECT model, at, active, queued, warm FROM opt_network WHERE at >= ?', (lo,)):
        own[(model, int(at // 3600))].append((active + queued) / max(warm, 1))
    rows = defaultdict(lambda: {'real': [], 'bf': []})
    gap = defaultdict(list)
    for (model, hour), p in pressure.items():
        b = bin_of(p)
        seconds = ready.get((model, hour), 0)
        if seconds >= MIN_READY_SECONDS:
            rows[(model, b)]['real'].append(credit.get((model, hour), 0.0) * 3600 / seconds)
        if credit.get((model, hour)):
            rows[(model, b)]['bf'].append(credit[(model, hour)])
        if own.get((model, hour)):
            gap[model].append(abs(p - statistics.mean(own[(model, hour)])))
    header = ['model', 'bin_from', 'real_hours', 'real_median_usd_h', 'backfill_hours',
              'backfill_median_usd_h', 'backfill_over_real']
    table = []
    for (model, b), v in sorted(rows.items()):
        real, bf = median(v['real']), median(v['bf'])
        table.append([model, EDGES[b], len(v['real']), real, len(v['bf']), bf,
                      round(bf / real, 2) if real and bf else None])
    with open(pathlib.Path(args.out).expanduser(), 'w', newline='') as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows(table)
    print('\t'.join(header))
    for r in table:
        print('\t'.join('' if x is None else str(x) for x in r))
    for model, g in sorted(gap.items()):
        print('pressure gap %s: hosted vs own hour mean, median abs diff %.3f over %d hours'
              % (model, statistics.median(g), len(g)))
    print('Hosted hours: %d. Hours with a credit: %d. Hours ready >= 30 min: %d.'
          % (len(pressure), len(credit), sum(1 for s in ready.values() if s >= MIN_READY_SECONDS)))


if __name__ == '__main__':
    main()
