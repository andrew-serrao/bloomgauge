#!/usr/bin/env python3
"""Weekly Darkbloom network report from BloomGauge's history, for /help articles.

Owner tool; never bundled. Opens the app's history database read-only (never writes to it)
and writes <out>/YYYY-MM-DD.md and .json covering the last 7 days:

- Darkbloom outages the app logged (network_incidents, native/network_health.py);
- model news: models joining or leaving the network and big warm-capacity swings
  (model_catalog_events, native/model_catalog_watch.py);
- per-model trends from the hourly public /v1/stats aggregates (network_cell_rates,
  native/network_evidence.py): requests per Mac, cells with data, change vs the week before;
- hardware cells ranked by requests per Mac, with this Mac's cell marked.

Aggregates only: those tables hold no provider ids, and catalog details are cut down to
known count fields. A table an older app has not created yet gives a "no data yet" line.

    /usr/bin/python3 tools/network_report.py [--db PATH] [--out DIR] [--cell 'M5 Pro|48']

--out defaults to ~/Bloom Reports/network; --cell to this Mac's chip and memory (sysctl).
"""

import argparse
import datetime as dt
import json
import math
import os
import pathlib
import re
import sqlite3
import statistics
import subprocess
import sys
import time
import urllib.parse
from collections import defaultdict

SCHEMA = 1
DAYS = 7
DEFAULT_DB = pathlib.Path.home() / 'Library/Application Support/Bloom Dashboard Beta/history.sqlite3'
DEFAULT_OUT = pathlib.Path.home() / 'Bloom Reports' / 'network'
NETWORK = '*'  # network_evidence.NETWORK: cell and model of the network-wide row
# Cells are ranked only with at least this many Macs in a typical hour: network_evidence
# .MIN_PROVIDERS (the gap-2 poll found cells of 2-4 providers too thin; audit row 5).
MIN_MACS = 5
# Lines about this Mac: they narrow down which provider it is, so never copy them into /help.
PRIVATE = '[private, not for /help] '
# A week-on-week change needs one Mac-hour of windows in each week (12 five-minute
# windows, network_evidence.STEP_SECONDS).
MIN_OBS = 12
TOP_CELLS = 10
# network_health.STALE_SECONDS: an incident written this recently may still be going on.
RECENT_SECONDS = 600
MODEL_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:/+@-]{0,199}')  # model_catalog_watch.MODEL_ID
KINDS = ('new', 'left', 'collapse', 'surge')
# Count fields model_catalog_watch writes into an event's detail; anything else is dropped.
CATALOG_KEYS = (
    'macs', 'routable', 'warm', 'serving', 'demand', 'returned', 'since', 'before', 'after',
    'network', 'minutes', 'usdPerHour', 'low', 'high', 'providers', 'source',
)  # fmt: skip
NO_TABLE = 'no data yet (the installed BloomGauge does not record this yet)'
SOURCE = (
    "BloomGauge's own record of Darkbloom's public network data on this Mac "
    '(/v1/stats every 60 s, /v1/models/capacity every 30 s), read from history.sqlite3 read-only'
)


def number(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    return value if ok and math.isfinite(value) else None


# --- input -------------------------------------------------------------------


def connect(path):
    """A read-only connection (SQLite refuses every write on it)."""
    path = pathlib.Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(str(path))
    db = sqlite3.connect('file:%s?mode=ro' % urllib.parse.quote(str(path)), uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def cell_name(chip, memory_bytes):
    """This Mac's cell as network_evidence.hardware_cell names it: 'M5 Pro|48', 'M4|32'."""
    if not isinstance(chip, str) or not chip.startswith('Apple M') or not memory_bytes:
        return None
    family, _, tier = chip[len('Apple ') :].strip().partition(' ')
    tier = '' if tier in ('', 'Base') else tier
    return '%s|%d' % ((family + ' ' + tier).strip(), round(memory_bytes / 2**30))


def this_cell():
    def sysctl(name):
        return subprocess.run(
            ['/usr/sbin/sysctl', '-n', name],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()

    try:
        return cell_name(sysctl('machdep.cpu.brand_string'), int(sysctl('hw.memsize')))
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


# --- formatting --------------------------------------------------------------


def moment(t, tz=None):
    return dt.datetime.fromtimestamp(t, tz) if tz else dt.datetime.fromtimestamp(t).astimezone()


def when(t, tz=None):
    d = moment(t, tz)
    return '%s %d, %s' % (d.strftime('%a %b'), d.day, d.strftime('%H:%M %Z'))


def span(start, end, tz=None):
    a, b = moment(start, tz), moment(end, tz)
    tail = b.strftime('%H:%M %Z') if a.date() == b.date() else when(end, tz)
    return '%s %d, %s–%s' % (a.strftime('%a %b'), a.day, a.strftime('%H:%M'), tail)


def duration(seconds):
    if seconds < 90:
        return '%d s' % round(seconds)
    minutes = round(seconds / 60)
    return '%d min' % minutes if minutes < 60 else '%d h %02d min' % divmod(minutes, 60)


def count(value):
    if value is None:
        return '—'
    whole = abs(value) >= 10 or float(value).is_integer()
    return '{:,.0f}'.format(value) if whole else '{:,.1f}'.format(value)


def hours(n):
    return '%d hour%s' % (n, '' if n == 1 else 's')


def pct(value, signed=False):
    if value is None:
        return '—'
    return ('%+.0f%%' if signed else '%.0f%%') % value


def md_cell(text):
    """A Markdown table cell: cell names contain '|' ('M5 Pro|48')."""
    return str(text).replace('|', '\\|')


def rounded(value, digits=1):
    return None if value is None else round(value, digits)


# --- sections ----------------------------------------------------------------


def outages(db, have, start, now, cell, tz=None):
    if 'network_incidents' not in have:
        return {'status': 'missing', 'items': []}
    rows = db.execute(
        'SELECT start,end,scope,key,before,during,detail FROM network_incidents '
        'WHERE start<? AND COALESCE(end,start)>=? ORDER BY start',
        (now, start),
    ).fetchall()
    items = []
    for r in rows:
        begin, end = number(r['start']), number(r['end'])
        if begin is None or r['scope'] not in ('network', 'model', 'cell'):
            continue
        end = end if end is not None and end >= begin else begin
        before, during = number(r['before']), number(r['during'])
        detail = r['detail'][:400] if isinstance(r['detail'], str) else ''
        api = 'API answered HTTP' in detail
        # As network_health._drop: with the API down nothing got through.
        if api:
            drop = 100.0
        elif before and during is not None:
            drop = max(0.0, 100 * (1 - during / before))
        else:
            drop = None
        key = r['key'] if isinstance(r['key'], str) else None
        items.append({
            'start': begin,
            'end': end,
            'startLocal': moment(begin, tz).isoformat(timespec='seconds'),
            'endLocal': moment(end, tz).isoformat(timespec='seconds'),
            'minutes': round((end - begin) / 60, 1),
            'scope': r['scope'],
            'key': key,
            'dropPct': rounded(drop),
            'apiDown': api,
            'before': rounded(before),
            'lowest': rounded(during),
            'recent': now - end < RECENT_SECONDS,
            'thisMacCell': r['scope'] == 'cell' and key is not None and key == cell,
            'detail': detail,
        })  # fmt: skip
    return {'status': 'ok', 'items': items}


def catalog(db, have, start, now):
    if 'model_catalog_events' not in have:
        return {'status': 'missing', 'items': []}
    rows = db.execute(
        'SELECT at,kind,model,detail FROM model_catalog_events WHERE at>=? AND at<? ORDER BY at',
        (start, now),
    ).fetchall()
    items = []
    for r in rows:
        at, model = number(r['at']), r['model']
        if at is None or r['kind'] not in KINDS or not isinstance(model, str):
            continue
        if not MODEL_ID.fullmatch(model):
            continue
        try:
            detail = json.loads(r['detail']) if r['detail'] else {}
        except (TypeError, ValueError):
            detail = {}
        detail = detail if isinstance(detail, dict) else {}
        kept = {}
        for k in CATALOG_KEYS:
            v = detail.get(k)
            if isinstance(v, bool) or number(v) is not None:
                kept[k] = v
            elif isinstance(v, str) and len(v) <= 40:
                kept[k] = v
        items.append({'at': at, 'kind': r['kind'], 'model': model, **kept})
    return {'status': 'ok', 'items': items}


def rate_rows(db, start, end):
    rows = db.execute(
        'SELECT hour,cell,model,providers,obs,req_h_median,req_h_mean,p_zero '
        'FROM network_cell_rates WHERE hour>=? AND hour<?',
        (start, end),
    ).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        if (number(r['obs']) or 0) <= 0 or number(r['req_h_mean']) is None:
            continue
        if not isinstance(r['cell'], str) or not isinstance(r['model'], str):
            continue
        out.append(r)
    return out


def pool(rows):
    """Observation-weighted over provider windows: the mean requests per hour a Mac got, the
    mean of the hourly medians (a display figure), the share of windows with no request, and
    Macs in a typical hour (median over hours of the providers summed over the rows)."""
    if not rows:
        return None
    obs = sum(r['obs'] for r in rows)
    per_hour = defaultdict(int)
    for r in rows:
        per_hour[r['hour']] += int(number(r['providers']) or 0)

    def weighted(key, fallback=lambda r: None):
        values = [
            (number(r[key]) if number(r[key]) is not None else fallback(r), r['obs']) for r in rows
        ]
        values = [(v, w) for v, w in values if v is not None]
        total = sum(w for _, w in values)
        return sum(v * w for v, w in values) / total if total else None

    return {
        'reqPerMac': weighted('req_h_mean'),
        'medianReqPerMac': weighted('req_h_median', lambda r: r['req_h_mean']),
        'idleShare': weighted('p_zero'),
        'macs': statistics.median_low(per_hour.values()),
        'hours': len(per_hour),
        'obs': obs,
    }


def change(now, before, key='reqPerMac'):
    if not now or not before or now['obs'] < MIN_OBS or before['obs'] < MIN_OBS:
        return None
    if not before[key]:
        return None
    return 100 * (now[key] / before[key] - 1)


def network(rows, prev, tz=None):
    def summary(rows):
        rows = [r for r in rows if r['cell'] == NETWORK and r['model'] == NETWORK]
        if not rows:
            return None, []
        windows = sum(r['obs'] for r in rows)
        daily = defaultdict(lambda: [0.0, 0])
        for r in rows:
            day = daily[moment(r['hour'], tz).date().isoformat()]
            day[0] += r['req_h_mean'] * r['obs']
            day[1] += r['obs']
        return {
            'reqPerHour': sum(r['req_h_mean'] * r['obs'] for r in rows) / windows,
            'macsMeasured': statistics.median_low(int(number(r['providers']) or 0) for r in rows),
            'hours': len({r['hour'] for r in rows}),
            'obs': windows,
        }, [{'date': d, 'reqPerHour': round(s / n)} for d, (s, n) in sorted(daily.items())]

    this, daily = summary(rows)
    before, _ = summary(prev)
    if this is None:
        return None
    return {
        'reqPerHour': round(this['reqPerHour']),
        'macsMeasured': this['macsMeasured'],
        'hours': this['hours'],
        'hoursBefore': before['hours'] if before else 0,
        'reqPerHourBefore': round(before['reqPerHour']) if before else None,
        'changePct': rounded(change(this, before, 'reqPerHour')),
        'daily': daily,
    }


def models(rows, prev):
    def by_model(rows):
        out = defaultdict(list)
        for r in rows:
            if r['model'] != NETWORK and r['cell'] != NETWORK:
                out[r['model']].append(r)
        return out

    now, before = by_model(rows), by_model(prev)
    items = []
    for model, group in now.items():
        this, last = pool(group), pool(before.get(model, []))
        items.append({
            'model': model,
            'macs': this['macs'],
            'cells': len({r['cell'] for r in group}),
            'reqPerMac': rounded(this['reqPerMac']),
            'medianReqPerMac': rounded(this['medianReqPerMac']),
            'idlePct': rounded(100 * this['idleShare']) if this['idleShare'] is not None else None,
            'hours': this['hours'],
            'reqPerMacBefore': rounded(last['reqPerMac']) if last else None,
            'changePct': rounded(change(this, last)),
        })  # fmt: skip
    return sorted(items, key=lambda m: (-m['macs'], m['model']))


def cells(rows, mine):
    grouped = defaultdict(list)
    for r in rows:
        if r['cell'] != NETWORK and r['model'] != NETWORK:
            grouped[r['cell']].append(r)
    items = []
    for cell, group in grouped.items():
        this = pool(group)
        by_model = defaultdict(int)
        for r in group:
            by_model[r['model']] += r['obs']
        items.append({
            'cell': cell,
            'macs': this['macs'],
            'reqPerMac': rounded(this['reqPerMac']),
            'idlePct': rounded(100 * this['idleShare']) if this['idleShare'] is not None else None,
            'mainModel': max(sorted(by_model), key=lambda m: by_model[m]),
            'thisMac': cell == mine,
            'rank': None,
        })  # fmt: skip
    ranked = sorted(
        (c for c in items if c['macs'] >= MIN_MACS), key=lambda c: (-c['reqPerMac'], c['cell'])
    )
    for i, c in enumerate(ranked, 1):
        c['rank'] = i
    return sorted(items, key=lambda c: (c['rank'] is None, c['rank'] or 0, -c['macs'], c['cell']))


def build(db, now=None, cell=None, tz=None):
    """The report as a JSON-ready dict: the last DAYS days before `now`."""
    now = time.time() if now is None else now
    start, before = now - DAYS * 86400, now - 2 * DAYS * 86400
    have = tables(db)
    report = {
        'schema': SCHEMA,
        'generatedAt': moment(now, tz).isoformat(timespec='seconds'),
        'window': {
            'start': start,
            'end': now,
            'startLocal': moment(start, tz).isoformat(timespec='seconds'),
            'endLocal': moment(now, tz).isoformat(timespec='seconds'),
            'days': DAYS,
        },
        'source': SOURCE,
        'thisCell': cell,
        'outages': outages(db, have, start, now, cell, tz),
        'catalog': catalog(db, have, start, now),
    }
    if 'network_cell_rates' not in have:
        report['trends'] = {'status': 'missing', 'network': None, 'models': [], 'cells': []}
        return report
    rows, prev = rate_rows(db, start, now), rate_rows(db, before, start)
    report['trends'] = {
        'status': 'ok' if rows else 'empty',
        'network': network(rows, prev, tz),
        'models': models(rows, prev),
        'cells': cells(rows, cell),
        'minMacsRanked': MIN_MACS,
    }
    return report


# --- output ------------------------------------------------------------------


def scope_label(item):
    if item['scope'] == 'network':
        return 'network-wide'
    if item['scope'] == 'model':
        return 'Macs serving %s' % item['key']
    return 'Macs of type %s%s' % (item['key'], " (this Mac's type)" if item['thisMacCell'] else '')


def outage_line(item, tz=None):
    what = span(item['start'], item['end'], tz)
    length = duration(item['end'] - item['start'])
    drop = (
        'the API stopped answering'
        if item['apiDown']
        else '%s of Macs dropped' % pct(item['dropPct'])
        if item['dropPct'] is not None
        else 'readings fell sharply'
    )
    line = '%s (%s) · %s · %s' % (what, length, scope_label(item), drop)
    if item['scope'] == 'cell':
        # The app records hardware-cell outages for its own cell only: naming it names this Mac.
        line = PRIVATE + line
    if item['recent']:
        line += ' · may still be going on'
    return line


def catalog_line(item, tz=None):
    at, model = when(item['at'], tz), item['model']
    if item['kind'] == 'new':
        text = '%s · New model %s%s: %s Macs' % (
            at,
            model,
            ' (back after leaving)' if item.get('returned') else '',
            count(item.get('macs')),
        )
        if item.get('warm') is not None:
            text += ', %s warm' % count(item['warm'])
        if item.get('demand') is not None:
            text += ', %s requests running or queued' % count(item['demand'])
        if item.get('usdPerHour') is not None:
            text += ', about $%.2f/h on Macs like this one' % item['usdPerHour']
        return text
    if item['kind'] == 'left':
        return '%s · %s left the network (had %s Macs able to serve it)' % (
            at,
            model,
            count(item.get('macs')),
        )
    verb = 'fell' if item['kind'] == 'collapse' else 'rose'
    return '%s · Warm Macs on %s %s from %s to %s (%s minutes against the 3 hours before)' % (
        at,
        model,
        verb,
        count(item.get('before')),
        count(item.get('after')),
        count(item.get('minutes') or 15),
    )


def glance(report, tz=None):
    """The summary lines (also printed)."""
    lines = []
    out = report['outages']
    if out['status'] == 'missing':
        lines.append('Outages: ' + NO_TABLE + '.')
    elif not out['items']:
        lines.append('Outages: none recorded in the last %d days.' % DAYS)
    else:
        wide = [i for i in out['items'] if i['scope'] == 'network']
        public = [i for i in out['items'] if i['scope'] != 'cell']
        longest = max(wide or public, key=lambda i: i['end'] - i['start']) if wide or public else None
        lines.append(
            'Outages: %d (%d network-wide)%s.'
            % (
                len(out['items']),
                len(wide),
                '; longest: %s' % outage_line(longest, tz) if longest else '',
            )
        )
    cat = report['catalog']
    if cat['status'] == 'missing':
        lines.append('Model news: ' + NO_TABLE + '.')
    elif not cat['items']:
        lines.append('Model news: none in the last %d days.' % DAYS)
    else:
        kinds = defaultdict(list)
        for i in cat['items']:
            kinds[i['kind']].append(i['model'])
        parts = []
        for kind, label in (('new', 'new'), ('left', 'left'), ('collapse', 'collapsed')):
            if kinds[kind]:
                parts.append('%s: %s' % (label, ', '.join(sorted(set(kinds[kind])))))
        if kinds['surge']:
            parts.append('surged: %s' % ', '.join(sorted(set(kinds['surge']))))
        lines.append('Model news: %d events (%s).' % (len(cat['items']), '; '.join(parts)))
    trends = report['trends']
    net = trends['network']
    if trends['status'] == 'missing':
        lines.append('Network trends: ' + NO_TABLE + '.')
    elif not trends['models']:
        lines.append('Network trends: no data in the last %d days.' % DAYS)
    else:
        if net:
            before = (
                '%s the week before (%s)'
                % (count(net['reqPerHourBefore']), pct(net['changePct'], signed=True))
                if net['changePct'] is not None
                else 'no comparable data the week before'
            )
            lines.append(
                'Network: %s requests/h on average over %d of %d hours with data; %s.'
                % (count(net['reqPerHour']), net['hours'], DAYS * 24, before)
            )
        # A model on a few Macs is those providers' own figures, not the network's.
        wide = [m for m in trends['models'] if (m['macs'] or 0) >= MIN_MACS]
        top = max(wide, key=lambda m: m['reqPerMac'] or 0) if wide else None
        lines.append(
            'Models: %d across %d cells%s.'
            % (
                len(trends['models']),
                len(trends['cells']),
                '; most requests per Mac: %s (%s/h)' % (top['model'], count(top['reqPerMac']))
                if top
                else '',
            )
        )
    mine = next((c for c in trends['cells'] if c['thisMac']), None)
    if report['thisCell'] and trends['status'] != 'missing':
        ranked = sum(1 for c in trends['cells'] if c['rank'])
        if mine is None:
            lines.append(PRIVATE + "This Mac's cell (%s): no data." % report['thisCell'])
        elif mine['rank']:
            lines.append(
                PRIVATE
                + "This Mac's cell (%s): #%d of %d by requests per Mac (%s/h, %s Macs)."
                % (
                    mine['cell'],
                    mine['rank'],
                    ranked,
                    count(mine['reqPerMac']),
                    count(mine['macs']),
                )
            )
        else:
            lines.append(
                PRIVATE
                + "This Mac's cell (%s): not ranked (%s Macs in a typical hour, under %d)."
                % (mine['cell'], count(mine['macs']), MIN_MACS)
            )
    return lines


def markdown(report, tz=None):
    w = report['window']
    lines = [
        '# Darkbloom network report — %s' % moment(w['end'], tz).strftime('%Y-%m-%d'),
        '',
        'Last %d days: %s to %s. Source: %s. Aggregates only: no provider ids.'
        % (DAYS, when(w['start'], tz), when(w['end'], tz), report['source']),
        '',
        '## At a glance',
        '',
    ]
    lines += ['- ' + line for line in glance(report, tz)]
    lines += ['', '## Outages', '']
    out = report['outages']
    if out['status'] == 'missing':
        lines.append('Outage log: ' + NO_TABLE + '.')
    elif not out['items']:
        lines.append('No Darkbloom outages recorded in the last %d days.' % DAYS)
    else:
        lines.append(
            'When BloomGauge saw Darkbloom stop giving Macs work (times are when this Mac '
            'measured it; "dropped" = share of Macs that stopped being online or ready).'
        )
        lines.append('')
        for item in out['items']:
            lines.append('- %s' % outage_line(item, tz))
            if item['detail']:
                lines.append(
                    '  - %s%s' % (PRIVATE if item['scope'] == 'cell' else '', item['detail'])
                )
    lines += ['', '## Model news', '']
    cat = report['catalog']
    if cat['status'] == 'missing':
        lines.append('Model news: ' + NO_TABLE + '.')
    elif not cat['items']:
        lines.append(
            'No models joined or left, and no big capacity swings, in the last %d days.' % DAYS
        )
    else:
        lines += ['- ' + catalog_line(i, tz) for i in cat['items']]
    trends = report['trends']
    lines += ['', '## Network', '']
    net = trends['network']
    if trends['status'] == 'missing':
        lines.append('Network trends: ' + NO_TABLE + '.')
    elif net is None:
        lines.append('No network-wide readings in the last %d days.' % DAYS)
    else:
        lines.append(
            '- Requests per hour, network-wide: %s on average (%d of %d hours have data; the '
            'app records only while it runs).' % (count(net['reqPerHour']), net['hours'], DAYS * 24)
        )
        if net['changePct'] is not None:
            lines.append(
                '- Week before: %s requests per hour (%s, %s of data).'
                % (
                    count(net['reqPerHourBefore']),
                    pct(net['changePct'], signed=True),
                    hours(net['hoursBefore']),
                )
            )
        else:
            lines.append('- Week before: not enough data to compare.')
        lines.append('- Macs measured in a typical hour: %s.' % count(net['macsMeasured']))
        lines.append(
            '- By day: '
            + ' · '.join('%s %s/h' % (d['date'][5:], count(d['reqPerHour'])) for d in net['daily'])
        )
    if trends['models']:
        lines += [
            '',
            '## Models (last %d days)' % DAYS,
            '',
            'Requests per Mac = requests an hour one Mac got while it had the model loaded, '
            'measured over 5-minute windows from public counters; idle = share of those windows '
            'with no request.',
            '',
            '| Model | Macs (typical hour) | Cells | Requests/h per Mac | Median | Idle '
            '| vs week before |',
            '|---|---:|---:|---:|---:|---:|---:|',
        ]
        for m in trends['models']:
            lines.append(
                '| %s | %s | %d | %s | %s | %s | %s |'
                % (
                    md_cell(m['model'])
                    + (' (under %d Macs)' % MIN_MACS if (m['macs'] or 0) < MIN_MACS else ''),
                    count(m['macs']),
                    m['cells'],
                    count(m['reqPerMac']),
                    count(m['medianReqPerMac']),
                    pct(m['idlePct']),
                    pct(m['changePct'], signed=True) if m['changePct'] is not None else 'no data',
                )
            )
    if trends['cells']:
        ranked = [c for c in trends['cells'] if c['rank']]
        lines += [
            '',
            '## Hardware cells by requests per Mac',
            '',
            'Cells (chip | memory GB) with at least %d Macs in a typical hour, all models pooled.'
            % MIN_MACS,
            '',
            '| # | Cell | Macs | Requests/h per Mac | Idle | Main model |',
            '|---:|---|---:|---:|---:|---|',
        ]
        shown = ranked[:TOP_CELLS]
        mine = next((c for c in trends['cells'] if c['thisMac']), None)
        if mine and mine['rank'] and mine not in shown:
            shown.append(mine)
        for c in shown:
            name = md_cell(c['cell'])
            lines.append(
                '| %d | %s | %s | %s | %s | %s |'
                % (
                    c['rank'],
                    '**%s (this Mac; private)**' % name if c['thisMac'] else name,
                    count(c['macs']),
                    count(c['reqPerMac']),
                    pct(c['idlePct']),
                    md_cell(c['mainModel']),
                )
            )
        lines.append('')
        lines.append(
            '%d ranked cells; %d with fewer Macs not ranked.'
            % (len(ranked), len(trends['cells']) - len(ranked))
        )
        if report['thisCell'] and (mine is None or not mine['rank']):
            lines.append(
                PRIVATE
                + "This Mac's cell %s: %s."
                % (
                    report['thisCell'],
                    'no data'
                    if mine is None
                    else 'not ranked (%s Macs in a typical hour)' % count(mine['macs']),
                )
            )
    lines += [
        '',
        '## Using this in a /help article',
        '',
        "- Cite as: BloomGauge network report, %s (measured from Darkbloom's public network data)."
        % moment(w['end'], tz).strftime('%Y-%m-%d'),
        '- Times are %s. The app only measures while it runs, so a gap in the hours above is '
        'not an outage.' % moment(w['end'], tz).strftime('%Z'),
        '- State only what is listed here; say "BloomGauge measured", not "Darkbloom reported".',
        '- Never copy lines marked [private, not for /help] or the "this Mac" row: they narrow '
        'down which provider this is.',
    ]
    return '\n'.join(lines) + '\n'


def write(path, text):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(text)
    os.replace(tmp, path)


def main(argv=None, now=None, tz=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--db', type=pathlib.Path, default=DEFAULT_DB)
    parser.add_argument('--out', type=pathlib.Path, default=DEFAULT_OUT)
    parser.add_argument('--cell', help="this Mac's cell, e.g. 'M5 Pro|48' (default: from sysctl)")
    args = parser.parse_args(argv)
    try:
        db = connect(args.db)
    except (FileNotFoundError, sqlite3.Error) as error:
        print('Could not open the BloomGauge history read-only: %s' % error, file=sys.stderr)
        return 2
    try:
        report = build(db, now=now, cell=args.cell or this_cell(), tz=tz)
    except sqlite3.Error as error:
        print('Could not read the BloomGauge history: %s' % error, file=sys.stderr)
        return 1
    finally:
        db.close()
    day = moment(report['window']['end'], tz).strftime('%Y-%m-%d')
    out = args.out.expanduser()
    out.mkdir(parents=True, exist_ok=True)
    md, js = out / (day + '.md'), out / (day + '.json')
    write(md, markdown(report, tz))
    write(js, json.dumps(report, indent=2, allow_nan=False) + '\n')
    for line in glance(report, tz):
        print(line)
    print('Report: %s (data: %s)' % (md, js.name))
    return 0


if __name__ == '__main__':
    sys.exit(main())
