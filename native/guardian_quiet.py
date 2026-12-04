"""Guardian (b53, long requests): how long a model normally goes without a paid job.

Private (native/guardian_*.py), as the verdict that reads it.

Why (Andrew, Sat Oct 3 ~15:37). Overview said "Base reward only for 36 min · No paid jobs since
3:00 PM, while Qwen3.8 has demand", a false alarm. EigenLabs/Qwen3.8-27B-4bit-mtp gets fewer,
longer requests than gemma: that day a 32,768-token job was paid at 14:40 after a 23-minute gap
and the 15:00 one (13,441 tokens) 11 minutes after the one before; at 15:40 Darkbloom was idle,
genuinely quiet. Over 30 days this Mac's quiet spells on it (gaps between paid jobs longer than
3 minutes) had a median of 7 min and a 95th percentile of 82 min; gemma's 5 and 16 min. One
15-minute bar for every model calls Qwen3.8's ordinary quiet a stall.

normal quiet, for one model at the current demand (baseline()):
  'this Mac'        its own quiet spells on the model: the gaps between paid jobs longer than
                    SPELL_MIN_SECONDS (shorter ones are still work, guardian_verdict §1.1) while
                    it was ready on the model for READY_COVER of the gap, over OWN_DAYS, once it
                    was ready on the model for OWN_MIN_READY_HOURS. The spells at about this
                    demand (the table's demand bins, else DEFAULT_BINS; demand over each spell's
                    first 10 minutes) when there are OWN_BIN_SPELLS of them, else all of them,
                    at least OWN_MIN_SPELLS. Never on an account another Mac earns on (credits
                    carry no device there).
  'Macs like yours' Strategy Lab's table (TABLE_PATH, bundled; normal-quiet-v4 of Oct 21) at the demand
                    bin, widening (table_keys): this Mac's class ('M2 Max|64', then 'M2 Max|33-64':
                    chip | memory band), its chip family at that band ('family:M2|33-64'), then
                    every Mac ('*'); never a thin or malformed cell. Every chip and memory size
                    reads the same way. Past this Mac's own class the percentiles grow by the
                    longer requests of a slower Mac: minPerRequest x (the cell's bandwidthGBs /
                    this Mac's - 1), memory bandwidth as similar_class has it (decode speed).
  None              neither: today's fixed timings.
One selection of two models has no baseline (today's timings).

What reads it: stall_recovery.quiet_seconds(), the one place the timings scale: the verdict's
"within normal quiet" (its warning), the stall ladder's session and verdict triggers, and G11's
suspect and confirm times (guardian_shadow passes them to the plan). Macs like this one busy on
the model (the peer trigger's evidence) always mean today's timings.

Read-only: SELECTs on history.sqlite3 in day-sized chunks, at most every OWN_REFRESH_SECONDS per
model; the table file is read once per change of its mtime.
"""

import bisect
import json
import logging
import math
import pathlib

log = logging.getLogger('bloom.guardian.quiet')

TABLE_PATH = pathlib.Path(__file__).with_name('guardian_normal_quiet.json')
DEFAULT_BINS = (0.0, 0.1, 0.3, 1.0, 3.0)  # requests (active + queued) per warm Mac on the model
OWN_DAYS = 30
OWN_MIN_READY_HOURS = 10.0
OWN_MIN_SPELLS = 10
# A 95th percentile from fewer spells is the largest one or two: Andrew's Qwen3.8 on Oct 3 had
# 21 spells at its demand bin (>= 1 request per warm Mac) with a p95 of 11 min, and that afternoon
# brought gaps of 23 and 60 min. Below this many the model's spells at every demand count.
OWN_BIN_SPELLS = 40
OWN_REFRESH_SECONDS = 6 * 3600
SPELL_MIN_SECONDS = 180  # guardian_verdict.JOB_GAP_MINUTES: a shorter gap is still work
SPELL_MAX_SECONDS = 3 * 3600  # stall_recovery.EPISODE_LIMIT_SECONDS: longer is no "spell"
READY_SECONDS = 30  # a minute counts as ready with this much verified-ready time
READY_COVER = 0.9
SPELL_DEMAND_SECONDS = 600  # demand read over a spell's first 10 minutes
TEST_TOKENS = 2  # a test request's job (one token and a stop) right after its own event: not work
# The kinds BloomGauge records for its own test requests: the ladder's probe and its reply, B15's
# 'switch-probe', and Test my Mac's 'nudge-test' (stall_control.
# USER_TEST_KIND; was 'user-test' and 'warm-probe', kinds nothing records, BK Guardian Oct 4).
TEST_EVENTS = ('stall-probe', 'stall-nudge', 'switch-probe', 'nudge-test')
TEST_LAG_SECONDS = 180  # its job is paid within this of the event
# A spell with one of the ladder's own steps in it (a restart, an escape, a hold) was a stall
# BloomGauge acted on, not quiet: it is left out, so past stalls never widen the normal quiet.
STALL_EVENTS = ('stall-restart', 'stall-escape', 'stall-hold', 'stall-unstarted')
BANDS = ((16, 'up-to-16'), (32, '17-32'), (64, '33-64'), (128, '65-128'))  # usage_integration
CHUNK_SECONDS = 86400
DEMAND_SECONDS = 600  # the current demand: the last 10 minutes, as guardian_verdict.demand
MAX_MINUTES = 24 * 60
CELL_FIELDS = ('p50Min', 'p90Min', 'p95Min')
# A paid job, not a test request's own: more than TEST_TOKENS tokens, or no test event of this
# Mac's just before it (gemma pays ~70,000 genuine one-token jobs a month).
REAL_JOB = (
    '(output_tokens IS NULL OR output_tokens>? OR NOT EXISTS(SELECT 1 FROM opt_events e '
    'WHERE e.account=credits.account AND e.device=? AND e.at>=credits.at-? AND e.at<=credits.at '
    'AND e.kind IN (%s)))' % ','.join('?' for _ in TEST_EVENTS)
)
SOURCES = ('this Mac', 'Macs like yours')


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def percentile(values, q):
    """Nearest-rank percentile of sorted `values`."""
    if not values:
        return None
    return values[min(len(values) - 1, max(0, int(math.ceil(q * len(values))) - 1))]


def demand_bin(edges, pressure):
    """The bin index of `pressure` among the table's demandBins. Edges that start at 0 are each
    bin's lower bound (len(edges) bins, the last open-ended); edges above 0 are cut points
    (len(edges) + 1 bins). None without a reading or edges."""
    if not finite(pressure) or not edges:
        return None
    i = bisect.bisect_right(list(edges), pressure)
    return max(0, i - 1) if edges[0] <= 0 else i


def parse_cell(cell, resolution=None):
    """A table cell, cleaned: p50Min/p90Min/p95Min in minutes (finite, 0..MAX_MINUTES, in order,
    or None: not reached, or at the table's 10-minute resolution with belowResolution, which
    means "no longer than today's" (Strategy Lab, Oct 3)), 'thin' (anything but false or absent),
    longestSeenMin and notReached (a quantile with too few gaps to reach), quietHorizonMin, the
    optional counts. None when malformed."""
    if not isinstance(cell, dict):
        return None
    values = [cell.get(k) for k in CELL_FIELDS]
    if not all(v is None or (finite(v) and 0 <= v <= MAX_MINUTES) for v in values):
        return None
    known = [v for v in values if v is not None]
    if any(a > b for a, b in zip(known, known[1:])):
        return None
    out = dict(zip(CELL_FIELDS, values))
    out['thin'] = cell.get('thin') not in (False, None)
    out['belowResolution'] = cell.get('belowResolution') is True
    out['todays'] = False
    if out['belowResolution'] and finite(resolution):
        for k in CELL_FIELDS:
            if out[k] is not None and out[k] <= resolution:
                out[k] = None  # at most the resolution: today's timing stands
                # A 95th percentile under the resolution is a reading too: today's values, not
                # a missing cell to widen past (Strategy Lab, Oct 3).
                out['todays'] = out['todays'] or k == 'p95Min'
    for k in (
        'p99Min', 'macHours', 'macs', 'minPerRequest', 'noJob15', 'noJob30', 'noJob60',
        'bandwidthGBs', 'longestSeenMin', 'quietHorizonMin',
    ):  # fmt: skip
        if finite(cell.get(k)) and cell[k] >= 0:
            out[k] = cell[k]
    reached = cell.get('notReached')
    reached = reached if isinstance(reached, list) else []
    out['notReached'] = tuple(r for r in reached if r in CELL_FIELDS)
    loaded = cell.get('peersLoaded')
    if isinstance(loaded, dict) and finite(loaded.get('p10')) and loaded['p10'] >= 0:
        out['peersLoaded'] = {'p10': loaded['p10'], 'median': loaded.get('median')}
    return out


def band(gb):
    """'33-64' for 48 GB (usage_integration's memory bands)."""
    if not finite(gb) or gb <= 0:
        return None
    return next((label for bound, label in BANDS if gb <= bound), 'over-128')


def table_keys(hardware):
    """[(key, level)] to look a class up by, narrowest first: 'M2 Max|64' -> 'M2 Max|64',
    'M2 Max|33-64' ('class'), 'family:M2|33-64' ('family'), '*' ('all'). A key already in
    'chip|band' form is used as it is. Unknown hardware: '*' only."""
    keys = []
    name, _, memory = hardware.rpartition('|') if isinstance(hardware, str) else ('', '', '')
    if name and memory:
        keys.append((hardware, 'class'))
        label = band(int(memory)) if memory.isdigit() else memory
        family = name.split(' ')[0]
        if label:
            if memory.isdigit():
                keys.append(('%s|%s' % (name, label), 'class'))
            keys.append(('family:%s|%s' % (family, label), 'family'))
    keys.append(('*', 'all'))
    return keys


def parse_table(data):
    """{'version', 'bins': edges, 'models': {model: {key: {bin: cell}}}} from the table's JSON,
    or None. A cell keyed by bin index ("0", "1", ... or a list in bin order); malformed cells
    are left out, never guessed."""
    if not isinstance(data, dict) or not isinstance(data.get('models'), dict):
        return None
    edges = data.get('demandBins')
    if not (
        isinstance(edges, list)
        and edges
        and all(finite(e) and e >= 0 for e in edges)
        and all(a < b for a, b in zip(edges, edges[1:]))
    ):
        return None
    models = {}
    for model, keys in data['models'].items():
        if not isinstance(model, str) or not isinstance(keys, dict):
            continue
        for key, cells in keys.items():
            if not isinstance(key, str):
                continue
            pairs = (
                enumerate(cells)
                if isinstance(cells, list)
                else cells.items()
                if isinstance(cells, dict)
                else ()
            )
            for index, cell in pairs:
                try:
                    index = int(index)
                except (TypeError, ValueError):
                    continue
                parsed = parse_cell(cell, data.get('resolutionMin'))
                if parsed is not None and index >= 0:
                    models.setdefault(model, {}).setdefault(key, {})[index] = parsed
    return {'version': data.get('version'), 'bins': tuple(edges), 'models': models}


def usable(cell):
    """A cell the timings can stand on: not thin, with a 95th percentile or a quiet horizon."""
    return bool(
        cell
        and not cell['thin']
        and (
            cell['p95Min'] is not None
            or finite(cell.get('quietHorizonMin'))
            or cell.get('todays')
        )
    )


def table_cell(table, model, hardware, index):
    """(cell, level, floor) for `model` at bin `index`, widening by table_keys ('class',
    'family' or 'all'); (None, None, None) when no cell is usable. floor: the longest gap seen in
    a narrower cell whose 95th percentile wasn't reached (Strategy Lab, Oct 3: widening never
    shortens this class's known tail; a thin one's 90th percentile instead), else None."""
    if not table or index is None:
        return None, None, None
    cells = table['models'].get(model) or {}
    floor = None
    for key, level in table_keys(hardware):
        cell = (cells.get(key) or {}).get(index)
        if usable(cell):
            return cell, level, floor
        if not cell or 'p95Min' not in cell['notReached']:
            continue
        # A thin cell's longest gap is often one stuck Mac, not quiet (M4 Pro|48 gemma: 1,660
        # min): its 90th percentile when it has one, else nothing.
        seen = cell.get('p90Min') if cell['thin'] else cell.get('longestSeenMin')
        if finite(seen):
            floor = max(floor or 0, seen)
    return None, None, None


def table_peers(table, model, hardware, index):
    """peersLoaded.p10 of the narrowest cell that states it for `model` at bin `index` (thin
    or not: how many Macs like this one are loaded at once), else None."""
    if not table or index is None:
        return None
    cells = table['models'].get(model) or {}
    for key, _ in table_keys(hardware):
        cell = (cells.get(key) or {}).get(index)
        if cell and cell.get('peersLoaded'):
            return cell['peersLoaded']['p10']
    return None


def slower(cell, level, hardware):
    """Minutes a request takes longer on this Mac than on the Macs behind a wider cell (its
    minPerRequest x their bandwidth over this Mac's, less one), never below 0; 0 for this class's
    own cell or without the figures."""
    if level == 'class' or not cell or not finite(cell.get('minPerRequest')):
        return 0.0
    try:
        import similar_class

        mine = similar_class.bandwidth(hardware)
    except Exception:
        return 0.0
    theirs = cell.get('bandwidthGBs')
    if not (finite(mine) and finite(theirs) and mine > 0 and theirs > 0):
        return 0.0
    return max(0.0, cell['minPerRequest'] * (theirs / mine - 1))


class NormalQuiet:
    """baseline(query, ...) for the verdict. query(sql, args) -> rows or None (the verdict
    ledger's, which takes the history lock per call)."""

    def __init__(self, path=TABLE_PATH):
        self.path = pathlib.Path(path)
        self.table, self.table_key = None, None
        # (account, device, model) -> {'at', 'readySeconds', 'spells': [(minutes, pressure)]}
        self.own = {}

    def load_table(self):
        try:
            key = self.path.stat().st_mtime
        except OSError:
            self.table, self.table_key = None, None
            return None
        if key != self.table_key:
            try:
                self.table = parse_table(json.loads(self.path.read_text(encoding='utf-8')))
            except (OSError, ValueError):
                self.table = None
            self.table_key = key
        return self.table

    def spells(self, query, account, device, model, now):
        """This Mac's quiet spells on `model` over OWN_DAYS before `now` (cached
        OWN_REFRESH_SECONDS): {'readySeconds', 'spells': [(minutes, pressure or None)]}."""
        key = (account, device, model)
        cached = self.own.get(key)
        if cached and 0 <= now - cached['at'] < OWN_REFRESH_SECONDS:
            return cached
        lo = now - OWN_DAYS * 86400
        ready = {}
        for a in range(int(lo), int(now), CHUNK_SECONDS):
            b = min(now, a + CHUNK_SECONDS)
            for at, seconds in query(
                'SELECT at,seconds FROM opt_ready_minutes WHERE account=? AND device=? AND at>=? '
                'AND at<? AND model=?',
                (account, device, a, b, model),
            ) or ():
                if finite(at) and finite(seconds):
                    ready[int(at // 60)] = ready.get(int(at // 60), 0) + seconds
        total = sum(min(60, s) for s in ready.values())
        found = []
        if total >= OWN_MIN_READY_HOURS * 3600:
            real_args = (TEST_TOKENS, device, TEST_LAG_SECONDS, *TEST_EVENTS)
            last = None
            for a in range(int(lo), int(now), CHUNK_SECONDS):
                b = min(now, a + CHUNK_SECONDS)
                # Only the gaps longer than a spell come back (and each chunk's first job, to
                # join it to the chunk before): gemma pays ~10,000 jobs a day.
                rows = query(
                    'SELECT p,t FROM (SELECT LAG(at) OVER (ORDER BY at) AS p, at AS t '
                    'FROM credits WHERE account=? AND model=? AND at>=? AND at<? AND '
                    + REAL_JOB
                    + ') WHERE p IS NULL OR t-p>?',
                    (account, model, a, b, *real_args, SPELL_MIN_SECONDS),
                ) or ()
                for p, t in rows:
                    p = last if p is None else p
                    if finite(p) and finite(t) and SPELL_MIN_SECONDS < t - p <= SPELL_MAX_SECONDS:
                        found.append((p, t))
                tail = query(
                    'SELECT max(at) FROM credits WHERE account=? AND model=? AND at>=? AND at<? '
                    'AND ' + REAL_JOB,
                    (account, model, a, b, *real_args),
                )
                if tail and finite(tail[0][0]):
                    last = tail[0][0]
        acted = sorted(
            r[0]
            for r in query(
                'SELECT at FROM opt_events WHERE account=? AND device=? AND at>=? AND at<? '
                'AND kind IN (%s)' % ','.join('?' for _ in STALL_EVENTS),
                (account, device, lo, now, *STALL_EVENTS),
            )
            or ()
            if finite(r[0])
        ) if found else []
        spells = []
        for p, t in found:
            i = bisect.bisect_left(acted, p)
            if i < len(acted) and acted[i] <= t:
                continue  # BloomGauge's ladder acted in it: a stall, not quiet
            minutes = range(int(p // 60) + 1, int(t // 60))
            if minutes and (
                sum(1 for m in minutes if ready.get(m, 0) >= READY_SECONDS)
                < READY_COVER * len(minutes)
            ):
                continue  # not ready on the model through it: asleep, another model, stopped
            rows = query(
                'SELECT active,queued,warm FROM opt_network WHERE model=? AND at>=? AND at<?',
                (model, p, min(t, p + SPELL_DEMAND_SECONDS)),
            ) or ()
            ok = [(a + q, w) for a, q, w in rows if finite(a) and finite(q) and finite(w)]
            pressure = None
            if len(ok) >= 3:  # as stall_recovery.demand reads it now: mean load / mean warm Macs
                pressure = sum(x for x, _ in ok) / max(1, sum(w for _, w in ok) / len(ok)) / len(ok)
            spells.append(((t - p) / 60, pressure))
        cached = self.own[key] = {'at': now, 'readySeconds': total, 'spells': spells}
        while len(self.own) > 8:
            del self.own[next(iter(self.own))]
        return cached

    def baseline(self, query, account, device, model, hardware, pressure, now, shared=False):
        """This model's normal quiet now: {'source', 'level', 'p50Min', 'p90Min', 'p95Min',
        'bin', 'pressure', 'spells' or 'macHours'}, or None (today's timings)."""
        if not model or not isinstance(model, str):
            return None
        table = None
        try:
            table = self.load_table()
        except Exception:
            log.debug('Normal-quiet table unreadable', exc_info=True)
        edges = table['bins'] if table else DEFAULT_BINS
        index = demand_bin(edges, pressure)
        out = {'bin': index, 'pressure': round(pressure, 3) if finite(pressure) else None}
        cell, level, floor = table_cell(table, model, hardware, index)
        # Strategy Lab's Macs loaded at once (p10) for this class: the class drought's table gate.
        out['peersLoadedP10'] = table_peers(table, model, hardware, index)
        if account and device and not shared:
            own = self.spells(query, account, device, model, now)
            if own['readySeconds'] >= OWN_MIN_READY_HOURS * 3600:
                near = sorted(
                    m
                    for m, p in own['spells']
                    if index is not None and demand_bin(edges, p) == index
                )
                every = sorted(m for m, _ in own['spells'])
                use, basis = (near, 'demand') if len(near) >= OWN_BIN_SPELLS else (every, 'any')
                if len(use) >= OWN_MIN_SPELLS:
                    return {
                        **out,
                        'source': SOURCES[0],
                        'level': basis,
                        'spells': len(use),
                        **{
                            k: round(percentile(use, q), 1)
                            for k, q in zip(CELL_FIELDS, (0.5, 0.9, 0.95))
                        },
                    }
        if cell:
            extra = slower(cell, level, hardware)
            return {
                **out,
                'source': SOURCES[1],
                'level': level,
                'macHours': cell.get('macHours'),
                **{
                    k: None if cell[k] is None else round(cell[k] + extra, 1)
                    for k in CELL_FIELDS
                },
                # Also long quiet, for the restart and the warning (quiet_seconds' tail).
                'horizonMin': cell.get('quietHorizonMin'),
                'floorMin': floor,
            }
        return None
