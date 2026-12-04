"""Is Darkbloom Autopilot earning this Mac more? An honest, same-minutes comparison.

BK Strategy Lab's method (work/strategy-lab-2026-10-01/AUTOPILOT.md (3)):

- Autopilot side: this Mac's realized paid $ (its own credits, base rewards excluded) on the
  minutes it was ready to serve while enrolled.
- Manager side: what BloomGauge's Manager would have earned on the same minutes: R3's pay curve
  (pay_calibration, demand_curves' pressure curve) for the Manager's home model at that minute's
  network pressure, load / (warm + 1) when the Mac wasn't serving the home (it would have been one
  more warm provider), the network's own pressure when it was. Only the home counts, not trips
  (the Manager makes almost none). The curve is the one R3 fitted on the 30 days before the Mac
  joined, kept from then on: a curve refitted on enrolled days would learn from Autopilot's own
  minutes. The home is the Manager's own read-only pick, recorded every PICK_SECONDS while
  enrolled and never acted on.
- Calibrated per Mac: at joining, this Mac's real pay over its home-model minutes of the
  CALIBRATION_DAYS before, divided by what the curve says for them, is kept with the snapshot and
  scales the Manager side (no separate drift term: live pressure carries the network's drift).
- Only minutes Darkbloom was running, connected and admitting work count, on both sides; asleep,
  offline, daemon down, draining, and the first RAMP_SECONDS after every gap (a restart, an
  update, a wake-up: the network takes a while to send work again) count on neither. Minutes with
  no model loaded inside that time count against Autopilot (the Manager keeps its home loaded),
  and the base rewards they lose are shown on their own.
- Per completed local day after the joining day: both sides' $; the difference's 90% range is the
  wider of a bootstrap and a Student-t interval over days, widened (in quadrature) by SYSTEMATIC
  of the Manager estimate. "Too early" before TENTATIVE_DAYS, an early estimate until VERDICT_DAYS
  (SMALL_VERDICT_DAYS for a Mac whose paid work was under $0.50 a day), a verdict after; "no clear
  difference" unless the whole range is on one side.
- Never against past weeks: demand per Mac changes (gemma's fell 30-40% from mid-September).
- Base rewards are shown on their own (account-wide, as Darkbloom pays them).
- Time gemma shared memory with another model, and its estimated cost: on Macs like this one
  gemma earned about half (SHARED_RATIO) while another model was loaded next to it (Strategy Lab,
  Oct 1). That is a measured effect, not a routing rule.

Validated on a copy of Andrew's history (Sep 11 - Oct 1, 2026; each day a simulated joining
date, the Manager side against the gemma days that really happened): uncalibrated, a curve kept
from the joining day was off by -13% to +7% over the next 7 days and -3% to -9% over 14 (pay per
unit of pressure rose in September); single days were off by about $0.25 (Strategy Lab's
+-$0.02-0.07 was in-sample), so only many days can tell a 10% difference. Null test (his real
gemma minutes as the "Autopilot" side, so the true difference is zero; 11 eight-day and 5
fourteen-day windows, calibrated, restart windows out): with SYSTEMATIC +-5%, 3 and 5 wrong
"Autopilot ahead" verdicts; +-10%: 0 and 1; +-12%: none. A curve fitted on under ~1.5 days of
warm time was badly off (Sep 10: -45%): MIN_CURVE_HOURS.

Recording (AutopilotEarnings, its own thread): every SAMPLE_SECONDS while enrolled, ready and
awake seconds per minute with the resident models and phase (autopilot_minutes); the Manager's
pick (autopilot_picks); at the first enrolled sighting, the floor baseline (autopilot_floor) and
the frozen curves (autopilot_enrollments). Never runs a darkbloom command or changes a setting.
"""

import bisect
import copy
import json
import logging
import math
import random
import statistics
import threading
import time
from datetime import date, timedelta

import autopilot_floor as floor
import autopilot_qualify
import demand_curves as curves
from demand_baselines import network_minutes, read_view
from demand_targets import GEMMA
from earnings_forecast import read_paid_evidence
from model_combinations import members, selection_key
from optimizer_store import device_id
from provider_reporting import admission_closed, observed_models, preloading, state_fresh
from serving_trust import daemon_authorized

log = logging.getLogger('bloom.autopilot_earnings')

SAMPLE_SECONDS = 15
CONTINUITY_SECONDS = 35  # a longer gap between readings is time not seen (sleep, a stall)
FULL_MINUTE_SECONDS = 59.0  # a minute counts on both sides only when ready all of it
PICK_SECONDS = 300
OPTIONS_SECONDS = 300  # the launch agent's --config is read again this often
EXACT_SECONDS = 3600  # seen not enrolled this recently: the joining time is known
END_SECONDS = 3600  # an enrollment ends after an hour seen not enrolled
VIEW_SECONDS = 60
MIN_DAY_READY_SECONDS = 3600
MIN_DAY_COVERAGE = 0.9  # share of a day's ready minutes the Manager estimate covers
TENTATIVE_DAYS = 7  # Strategy Lab, Oct 1: too early before a week, an early estimate until two
VERDICT_DAYS = 14
SMALL_VERDICT_DAYS = 21  # paid work under $0.50 a day before joining
# The allowance for the kept curve's drift after joining. Strategy Lab asked for +-5% after the
# per-Mac calibration, but on Andrew's history the calibration came out at 0.96-1.01 (its 14 days
# are inside the curve's own 30-day fit) and +-5% failed the null test below (8 of 16 windows
# wrongly said Autopilot earns more); +-12% is the smallest that passed all 16. One constant.
SYSTEMATIC = 0.12
CALIBRATION_DAYS = 14  # the home-model minutes before joining the Manager side is matched to
MIN_CALIBRATION_HOURS = 24.0
RAMP_SECONDS = 900  # restart, update and wake-up windows: the first 15 min of each ready run
STRETCH_GAP_SECONDS = 300  # a longer gap between ready minutes starts a new run
FLOOR_HOURS = 720  # a base-reward tier's $ a month per hour (excursions' 30-day month)
BOOTSTRAP = 2000
SEED = 20261001  # the same days always give the same range
MIN_CURVE_HOURS = 36.0
SHARED_RATIO = (0.46, 0.53)  # gemma's pay while sharing, of gemma alone (Strategy Lab, Oct 1)
EXTRAPOLATION_LOG = curves.EXTRAPOLATION_LOG
# Two-sided 90% Student-t quantiles (t 0.95) for 1..30 degrees of freedom.
T95 = (
    6.314, 2.920, 2.353, 2.132, 2.015, 1.943, 1.895, 1.860, 1.833, 1.812,
    1.796, 1.782, 1.771, 1.761, 1.753, 1.746, 1.740, 1.734, 1.729, 1.725,
    1.721, 1.717, 1.714, 1.711, 1.708, 1.706, 1.703, 1.701, 1.699, 1.697,
)  # fmt: skip
SCHEMA = """
CREATE TABLE IF NOT EXISTS autopilot_minutes(account TEXT,device TEXT,at INTEGER,ready REAL,seen REAL,resident TEXT,phase TEXT,PRIMARY KEY(account,device,at));
CREATE TABLE IF NOT EXISTS autopilot_picks(account TEXT,device TEXT,at REAL,model TEXT,source TEXT,shadow INTEGER DEFAULT 1,PRIMARY KEY(account,device,at));
CREATE TABLE IF NOT EXISTS autopilot_enrollments(account TEXT,device TEXT,joined REAL,last_seen REAL,ended REAL,data TEXT,PRIMARY KEY(account,device,joined));
"""


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# ---- what Darkbloom says now (pure) ----------------------------------------------------------


def read_state(state, raw, now):
    """The detector's state (autopilot.state through `state`), {} when it fails."""
    try:
        st = state(raw, now)
        return st if isinstance(st, dict) else {}
    except Exception:
        log.exception('Autopilot state unreadable')
        return {}


def resident_models(st, raw):
    """Models loaded now: the detector's resident list, else daemon-state's warm models."""
    names = [
        r.get('model')
        for r in (st.get('resident') or [])
        if isinstance(r, dict) and isinstance(r.get('model'), str)
    ]
    if not names and isinstance(raw, dict):
        names = observed_models(raw.get('warm_models'))
    return sorted(set(n for n in names if n))


def draining(raw):
    """A drain is under way (an update, restart or stop): no new work is admitted."""
    lifecycle = raw.get('lifecycle') if isinstance(raw, dict) else None
    outcome = lifecycle.get('outcome') if isinstance(lifecycle, dict) else None
    return isinstance(outcome, str) and outcome.lower() == 'draining'


def ready_to_serve(raw, now):
    """Darkbloom runs, is connected and cleared to serve, and admits work (models loaded or not):
    the minutes both sides are measured on. Not during the startup preload (registration waits
    for it) or a drain."""
    return bool(
        isinstance(raw, dict)
        and state_fresh(raw, now)
        and not preloading(raw)
        and daemon_authorized(raw)
        and not admission_closed(raw)
        and not draining(raw)
    )


def settled(ats):
    """The minute starts in `ats` (sorted) outside restart, update and wake-up windows: the first
    RAMP_SECONDS of every run of minutes no more than STRETCH_GAP_SECONDS apart. After a gap the
    network takes a while to send this Mac work again, whatever chose its models."""
    keep, start, prev = set(), None, None
    for at in ats:
        if prev is None or at - prev > STRETCH_GAP_SECONDS:
            start = at
        prev = at
        if at - start >= RAMP_SECONDS:
            keep.add(at)
    return keep


# ---- the comparison (pure) -------------------------------------------------------------------


def curve_usable(c):
    return (
        isinstance(c, dict)
        and finite(c.get('level'))
        and c['level'] >= 0
        and finite(c.get('exponent'))
        and finite(c.get('hours'))
        and c['hours'] >= MIN_CURVE_HOURS
    )


def home_at(picks, times, at, default):
    """The Manager's pick in force at `at`: the last one at or before it (`picks` sorted by
    time, `times` their times), else `default` (the pick at joining)."""
    i = bisect.bisect_right(times, at) - 1
    return picks[i][1] if i >= 0 else default


def estimate(curve, net, serving):
    """(Manager $/minute, extrapolated) at one minute's network reading; None without one."""
    if not net:
        return None
    if serving:
        pressure = net.get('pressure')
    else:
        load, warm = net.get('load'), net.get('warm')
        pressure = load / (warm + 1) if finite(load) and finite(warm) and warm >= 0 else None
    if not finite(pressure) or pressure < 0:
        return None
    x = math.log(pressure + curves.PRESSURE_FLOOR)
    outside = (
        finite(curve.get('xmin'))
        and finite(curve.get('xmax'))
        and max(curve['xmin'] - x, x - curve['xmax']) > EXTRAPOLATION_LOG
    )
    return curve['level'] * curves.shape(pressure, curve['exponent']) / 60, bool(outside)


def calibrate(minutes, network, curve):
    """This Mac's real pay against the curve on one model's own minutes (serving it, so at the
    network's pressure), outside restart windows: {'ratio', 'hours', 'actualUsd', 'estimateUsd',
    'days'}; 'ratio' is None under MIN_CALIBRATION_HOURS. `minutes`: [{'at', 'usd', ...}] whole
    ready minutes (read_paid_evidence)."""
    rows = sorted((m for m in minutes if finite(m.get('at')) and finite(m.get('usd'))),
                  key=lambda m: m['at'])  # fmt: skip
    keep = settled([m['at'] for m in rows])
    actual = expected = 0.0
    used, days = 0, set()
    for m in rows:
        value = estimate(curve, network.get(m['at']), True) if m['at'] in keep else None
        if value is None:
            continue
        actual += m['usd']
        expected += value[0]
        used += 1
        days.add(date.fromtimestamp(m['at']))
    hours = used / 60
    return {
        'ratio': actual / expected if expected > 0 and hours >= MIN_CALIBRATION_HOURS else None,
        'hours': hours,
        'actualUsd': actual,
        'estimateUsd': expected,
        'days': len(days),
    }


def ratio_of(ratios, model):
    value = ((ratios or {}).get(model) or {}).get('ratio') if isinstance(model, str) else None
    return value if finite(value) and value > 0 else None


def t95(df):
    return T95[df - 1] if 1 <= df <= len(T95) else 1.645


def interval(diffs, manager_mean, systematic=SYSTEMATIC, draws=BOOTSTRAP, seed=SEED):
    """90% range of the mean daily difference: the wider of a percentile bootstrap and a
    Student-t interval on each side, each side widened in quadrature by `systematic` x the mean
    Manager estimate. None with fewer than two days."""
    n = len(diffs)
    if n < 2:
        return None
    mean = sum(diffs) / n
    half = t95(n - 1) * statistics.stdev(diffs) / math.sqrt(n)
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in range(n)) / n for _ in range(draws))
    low = min(mean - half, means[int(0.05 * draws)])
    high = max(mean + half, means[int(0.95 * draws) - 1])
    s = systematic * abs(manager_mean) if finite(manager_mean) else 0.0
    return mean - math.hypot(mean - low, s), mean + math.hypot(high - mean, s)


def minute_rows(rows):
    """Recorded minutes -> [(at, ready seconds, resident models)], resident parsed leniently."""
    out = []
    for at, ready, resident in rows:
        try:
            models = json.loads(resident) if resident else []
        except (TypeError, ValueError):
            models = []
        models = [m for m in models if isinstance(m, str)] if isinstance(models, list) else []
        if finite(at) and finite(ready):
            out.append((int(at), float(ready), models))
    return out


def compare(
    minutes,
    credits,
    base,
    picks,
    default_home,
    curve_set,
    network,
    joined_at,
    now,
    small,
    ratios=None,
    base_per_hour=None,
):
    """The comparison over one enrollment.

    minutes   [(at, ready seconds, resident models)] recorded while enrolled
    credits   {minute start: this Mac's paid $ in that minute}
    base      {local date: base-reward $ (account)}
    picks     [(at, model)] the Manager's read-only picks, sorted
    curve_set {model: R3 curve kept at joining}
    network   {model: {minute start: {'load', 'warm', 'pressure'}}} (network_minutes)
    small     the Mac's paid work was under $0.50 a day before joining
    ratios    {model: calibrate()} kept at joining: a home's estimate is scaled by its ratio, and
              a home without one has no estimate
    base_per_hour  this Mac's base-reward tier in $/h: what a minute with no model loses
    """
    joined_day, today = date.fromtimestamp(joined_at), date.fromtimestamp(now)
    days = {}
    shared = {'minutes': 0, 'realized': 0.0, 'gemma': 0.0, 'estimated': 0}
    ready_minutes = estimated = outside = empty = 0
    homes = set()
    times = [t for t, _ in picks]
    full = sorted(
        (at, resident)
        for at, ready, resident in minutes
        if ready >= FULL_MINUTE_SECONDS and at >= joined_at and at + 60 <= now - 120
    )
    keep = settled([at for at, _ in full])
    gemma_ratio = ratio_of(ratios, GEMMA)
    for at, resident in full:
        if at not in keep:
            continue  # a restart, update or wake-up window: on neither side
        ready_minutes += 1
        d = days.setdefault(
            date.fromtimestamp(at),
            {'ready': 0, 'estimated': 0, 'autopilot': 0.0, 'manager': 0.0, 'all': 0.0,
             'empty': 0},
        )  # fmt: skip
        d['ready'] += 1
        if not resident:
            empty += 1
            d['empty'] += 1
        paid = credits.get(at, 0.0)
        d['all'] += paid
        home = home_at(picks, times, at, default_home)
        c = curve_set.get(home) if isinstance(home, str) else None
        scale = ratio_of(ratios, home)
        value = (
            estimate(c, (network.get(home) or {}).get(at), home in resident)
            if curve_usable(c) and len(members(home)) == 1 and scale is not None
            else None
        )
        if value is not None:
            homes.add(home)
            estimated += 1
            outside += value[1]
            d['estimated'] += 1
            d['autopilot'] += paid
            d['manager'] += value[0] * scale
        if GEMMA in resident and len(resident) >= 2:
            shared['minutes'] += 1
            shared['realized'] += paid
            g = curve_set.get(GEMMA)
            alone = (
                estimate(g, (network.get(GEMMA) or {}).get(at), True)
                if curve_usable(g) and gemma_ratio is not None
                else None
            )
            if alone is not None:
                shared['gemma'] += alone[0] * gemma_ratio
                shared['estimated'] += 1
    daily = []
    for day, d in sorted(days.items()):
        coverage = d['estimated'] / d['ready'] if d['ready'] else 0.0
        counted = (
            joined_day < day < today
            and d['ready'] * 60 >= MIN_DAY_READY_SECONDS
            and coverage >= MIN_DAY_COVERAGE
        )
        daily.append(
            {
                'date': day.isoformat(),
                'readyHours': d['ready'] / 60,
                'coverage': coverage,
                'autopilotUsd': d['autopilot'],
                'managerUsd': d['manager'],
                'paidUsd': d['all'],
                'baseUsd': base.get(day, 0.0),
                'emptyHours': d['empty'] / 60,
                'counted': counted,
            }
        )
    rows = [x for x in daily if x['counted']]
    need = SMALL_VERDICT_DAYS if small else VERDICT_DAYS
    out = {
        'status': 'too-early',
        'reason': None,
        'direction': None,
        'days': len(rows),
        'daysNeeded': need,
        'tentativeDays': TENTATIVE_DAYS,
        'small': bool(small),
        'autopilotUsdPerDay': None,
        'managerUsdPerDay': None,
        'differenceUsdPerDay': None,
        'range': None,
        'readyHoursPerDay': None,
        'baseUsdPerDay': None,
        'baseLostUsdPerDay': None,
        'calibrationRatio': ratio_of(ratios, default_home),
        'coverage': estimated / ready_minutes if ready_minutes else None,
        'extrapolatedShare': outside / estimated if estimated else None,
        # nothing loaded while ready: it counts against Autopilot (the Manager side assumes
        # its home stays loaded)
        'emptyShare': empty / ready_minutes if ready_minutes else None,
        'homes': sorted(homes),
        'shared': None,
        'daily': daily,
    }
    if not homes and not (
        curve_usable(curve_set.get(default_home)) and ratio_of(ratios, default_home)
    ):
        out['status'] = 'unavailable'
        out['reason'] = (
            'no-curve' if not curve_usable(curve_set.get(default_home)) else 'no-calibration'
        )
    if shared['minutes']:
        hours = shared['minutes'] / 60
        out['shared'] = {
            'model': GEMMA,
            'hours': hours,
            'share': shared['minutes'] / ready_minutes if ready_minutes else None,
            # (1 - r) of what gemma alone would have earned on those minutes
            'costLow': (1 - SHARED_RATIO[1]) * shared['gemma'] if shared['estimated'] else None,
            'costHigh': (1 - SHARED_RATIO[0]) * shared['gemma'] if shared['estimated'] else None,
            'realizedUsd': shared['realized'],
            'gemmaAloneUsd': shared['gemma'] if shared['estimated'] else None,
        }
    if not rows or out['status'] == 'unavailable':
        return out
    a = [x['autopilotUsd'] for x in rows]
    m = [x['managerUsd'] for x in rows]
    diffs = [x - y for x, y in zip(a, m)]
    out.update(
        autopilotUsdPerDay=sum(a) / len(a),
        managerUsdPerDay=sum(m) / len(m),
        differenceUsdPerDay=sum(diffs) / len(diffs),
        readyHoursPerDay=sum(x['readyHours'] for x in rows) / len(rows),
        baseUsdPerDay=sum(x['baseUsd'] for x in rows) / len(rows),
        baseLostUsdPerDay=sum(x['emptyHours'] for x in rows) / len(rows) * base_per_hour
        if finite(base_per_hour)
        else None,
    )
    if len(rows) < TENTATIVE_DAYS:
        return out
    low, high = interval(diffs, out['managerUsdPerDay'])
    out['range'] = {'low': low, 'high': high}
    out['status'] = 'verdict' if len(rows) >= need else 'tentative'
    out['direction'] = 'autopilot' if low > 0 else 'manager' if high < 0 else 'even'
    return out


def rounded(value, digits=4):
    return round(value, digits) if finite(value) else None


def compare_view(c):
    """JSON-safe and rounded."""
    out = {k: c[k] for k in ('status', 'reason', 'direction', 'days', 'daysNeeded')}
    out.update(tentativeDays=c['tentativeDays'], small=c['small'], homes=c['homes'])
    for key in (
        'autopilotUsdPerDay',
        'managerUsdPerDay',
        'differenceUsdPerDay',
        'readyHoursPerDay',
        'baseUsdPerDay',
        'coverage',
        'extrapolatedShare',
        'emptyShare',
        'baseLostUsdPerDay',
        'calibrationRatio',
    ):
        out[key] = rounded(c[key])
    out['range'] = (
        {'low': rounded(c['range']['low']), 'high': rounded(c['range']['high'])}
        if c['range']
        else None
    )
    s = c['shared']
    out['shared'] = (
        {k: (rounded(v) if k != 'model' else v) for k, v in s.items()} if s else None
    )
    out['daily'] = [
        {k: (rounded(v) if isinstance(v, float) else v) for k, v in d.items()}
        for d in c['daily'][-31:]
    ]
    return out


# ---- recording and the API -------------------------------------------------------------------


class AutopilotEarnings:
    """Records an enrolled Mac's minutes and serves GET /api/autopilot/earnings.

    history   History (its db and lock); store: anything read_view() takes (OptimizerStore)
    state     (raw, now) -> autopilot.state() for that reading (provider.toml included)
    read_raw  () -> daemon-state dict or None
    account   () -> the signed-in account or ''
    pick      (now, resident) -> {'model', 'source'} or None: the Manager's home, read only
    curves_at (account, device, home, now) -> {'curves': {model: curve}, 'curvesFrom', ...}
              or None: R3's calibration in force now
    macos     () -> the macOS version text
    memory    () -> this Mac's memory in GB (its base-reward tier), or None
    downloaded () -> how many models are downloaded on this Mac, or None when not known
    """

    def __init__(
        self,
        history,
        store,
        state,
        read_raw,
        account,
        pick,
        curves_at,
        macos=None,
        memory=None,
        downloaded=None,
    ):
        self.h, self.store, self.state = history, store, state
        self.read_raw, self.account, self.pick, self.curves_at = read_raw, account, pick, curves_at
        self.macos = macos or floor.macos_version
        self.memory = memory or (lambda: None)
        self.downloaded = downloaded or (lambda: None)
        self.qualify_failed = False  # logged once
        self.lock = threading.Lock()
        self.prev = None
        self.buffer = {}  # (account, device, minute) -> [ready s, seen s, resident, phase]
        self.seen = None  # the last reading: {'at', 'enrolled', 'phase', 'account', 'device'}
        self.not_enrolled_at = None
        self.enrolled_at = None  # the last enrolled reading
        self.episode = None  # (account, device, joined) of the open enrollment
        self.pick_at = None
        self.version = None
        self.cached = None
        with history.lock:
            history.db.executescript(SCHEMA)
            history.db.commit()

    # recording

    def loop(self, stop):
        while not stop.wait(SAMPLE_SECONDS):
            try:
                self.sample(time.time())
            except Exception:
                log.exception('Autopilot earnings sample failed')

    def sample(self, now):
        try:
            raw = self.read_raw()
        except Exception:
            raw = None
        raw = raw if isinstance(raw, dict) else None
        st = read_state(self.state, raw, now)
        account = self.account() or ''
        device = device_id(raw) if raw else ''
        enrolled = st.get('enrolled') is True
        ready = enrolled and ready_to_serve(raw, now)
        resident = resident_models(st, raw)
        phase = st.get('phase') if isinstance(st.get('phase'), str) else None
        with self.lock:
            prev = self.prev
            self.prev = {
                'at': now,
                'enrolled': enrolled,
                'ready': ready,
                'account': account,
                'device': device,
            }
            self.seen = {
                'at': now,
                'enrolled': enrolled,
                'phase': phase,
                'account': account,
                'device': device,
            }
            if enrolled:
                self.enrolled_at = now
            else:
                self.not_enrolled_at = now
        if (
            prev
            and enrolled
            and prev['enrolled']
            and account
            and device
            and (prev['account'], prev['device']) == (account, device)
            and 0 < now - prev['at'] <= CONTINUITY_SECONDS
        ):
            both = ready and prev['ready']
            self.accumulate(account, device, prev['at'], now, both, resident, phase)
        self.flush(now)
        if enrolled and account and device:
            if self.open_episode(account, device, now, resident) and (
                self.pick_at is None or not 0 <= now - self.pick_at < PICK_SECONDS
            ):
                self.record_pick(account, device, now, resident)
        else:
            self.maybe_end(now)

    def accumulate(self, account, device, start, end, ready, resident, phase):
        """Seen (and ready) seconds of [start, end) per minute."""
        with self.lock:
            while start < end:
                minute = int(start // 60) * 60
                stop = min(end, minute + 60)
                row = self.buffer.setdefault((account, device, minute), [0.0, 0.0, None, None])
                row[1] += stop - start
                if ready:
                    row[0] += stop - start
                row[2], row[3] = resident, phase
                start = stop

    def flush(self, now, everything=False):
        """Write the minutes that are over (all of them with `everything`)."""
        with self.lock:
            done = {k: v for k, v in self.buffer.items() if everything or k[2] + 60 <= now}
            for k in done:
                del self.buffer[k]
        if not done:
            return
        with self.h.lock:
            self.h.db.executemany(
                """INSERT INTO autopilot_minutes VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(account,device,at) DO UPDATE SET ready=ready+excluded.ready,
                seen=seen+excluded.seen,resident=excluded.resident,phase=excluded.phase""",
                [
                    (a, d, m, min(60.0, r[0]), min(60.0, r[1]), json.dumps(r[2] or []), r[3])
                    for (a, d, m), r in sorted(done.items())
                ],
            )
            if self.episode:
                a, d, joined = self.episode
                self.h.db.execute(
                    'UPDATE autopilot_enrollments SET last_seen=MAX(last_seen,?) '
                    'WHERE account=? AND device=? AND joined=?',
                    (max(m + 60 for (_, _, m) in done), a, d, joined),
                )
            self.h.db.commit()

    def open_rows(self, db, account, device):
        return db.execute(
            'SELECT joined,last_seen,data FROM autopilot_enrollments '
            'WHERE account=? AND device=? AND ended IS NULL ORDER BY joined',
            (account, device),
        ).fetchall()

    def open_episode(self, account, device, now, resident):
        """The open enrollment for this Mac, started (with its snapshot) at the first enrolled
        reading once the roster has verified this device. The oldest open one wins: a device-key
        change moves the old one under the new key (OptimizerStore.follow_key)."""
        if self.episode and self.episode[:2] == (account, device):
            return True
        with self.h.lock:
            rows = self.open_rows(self.h.db, account, device)
            for extra in rows[1:]:  # a duplicate from a key change: the oldest stands
                self.h.db.execute(
                    'UPDATE autopilot_enrollments SET ended=last_seen '
                    'WHERE account=? AND device=? AND joined=?',
                    (account, device, extra['joined']),
                )
            self.h.db.commit()
            verified = self.h.db.execute(
                'SELECT 1 FROM opt_identity WHERE device=? LIMIT 1', (device,)
            ).fetchone()
        if rows:
            self.episode = (account, device, rows[0]['joined'])
            return True
        if not verified:
            return False  # its paid work can't be told apart yet
        with self.lock:
            seen_off = self.not_enrolled_at
        exact = seen_off is not None and 0 <= now - seen_off <= EXACT_SECONDS
        data = self.snapshot(account, device, now, exact, resident)
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR IGNORE INTO autopilot_enrollments VALUES(?,?,?,?,NULL,?)',
                (account, device, now, now, json.dumps(data)),
            )
            self.h.db.commit()
        self.episode = (account, device, now)
        home = data.get('home') or {}
        if home.get('model'):
            self.store_pick(account, device, now, home)
        return True

    def snapshot(self, account, device, now, exact, resident):
        """What the comparison and the floor keep from the joining moment."""
        with read_view(self.store) as view:
            snap = floor.snapshot(view.h.db, account, device, now, now, exact)
        home = self.safe_pick(now, resident) or {}
        calibration = None
        try:
            cal = self.curves_at(account, device, home.get('model'), now)
            if isinstance(cal, dict) and cal.get('status') == 'ok':
                calibration = {
                    'status': 'ok',
                    'method': cal.get('method'),
                    'curvesFrom': cal.get('curvesFrom'),
                    'curves': copy.deepcopy(cal.get('curves') or {}),
                }
        except Exception:
            log.exception('Pay curves at joining unavailable')
        if calibration:
            # Each model's curve against this Mac's real pay on it over the 14 days before.
            curve_set = calibration['curves']
            models = sorted(
                m for m in curve_set if len(members(m)) == 1 and curve_usable(curve_set[m])
            )
            start = now - CALIBRATION_DAYS * 86400
            with read_view(self.store) as view:
                evidence = read_paid_evidence(view, account, device, start, now, now)
                network = network_minutes(view, models, start, now - 120)
            calibration['ratios'] = {
                m: calibrate(
                    (evidence.get(m) or {}).get('minutes') or [], network.get(m) or {}, curve_set[m]
                )
                for m in models
            }
        return {
            'floor': snap,
            'home': {'model': home.get('model'), 'source': home.get('source')},
            'calibration': calibration,
            'baseUsdPerHour': base_per_hour(self.memory()),
        }

    def safe_pick(self, now, resident):
        try:
            value = self.pick(now, resident)
        except Exception:
            log.exception('The Manager pick under Autopilot failed')
            return None
        if isinstance(value, dict) and isinstance(value.get('model'), str):
            return {'model': value['model'], 'source': value.get('source')}
        return None

    def record_pick(self, account, device, now, resident):
        self.pick_at = now
        value = self.safe_pick(now, resident)
        if value:
            self.store_pick(account, device, now, value)

    def store_pick(self, account, device, now, value):
        """The Manager's pick, flagged as shadow: recorded for the comparison, never acted on."""
        self.pick_at = now
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR IGNORE INTO autopilot_picks VALUES(?,?,?,?,?,1)',
                (account, device, now, value['model'], value.get('source')),
            )
            self.h.db.commit()

    def maybe_end(self, now):
        """An hour seen not enrolled ends this Mac's open enrollments at their last enrolled
        minute."""
        episode = self.episode
        if not episode:
            return
        with self.lock:
            last = self.enrolled_at
        if last is not None and 0 <= now - last < END_SECONDS:
            return
        self.flush(now, everything=True)
        with self.h.lock:
            self.h.db.execute(
                'UPDATE autopilot_enrollments SET ended=last_seen '
                'WHERE account=? AND device=? AND ended IS NULL',
                episode[:2],
            )
            self.h.db.commit()
        self.episode = None

    # the API

    def view(self, now=None):
        now = time.time() if now is None else now
        with self.lock:
            seen = dict(self.seen) if self.seen else None
            cached = self.cached
        if not seen or not 0 <= now - seen['at'] <= 4 * SAMPLE_SECONDS:
            try:
                raw = self.read_raw()
            except Exception:
                raw = None
            raw = raw if isinstance(raw, dict) else None
            st = read_state(self.state, raw, now)
            seen = {
                'at': now,
                'enrolled': st.get('enrolled') is True,
                'phase': st.get('phase') if isinstance(st.get('phase'), str) else None,
                'account': self.account() or '',
                'device': device_id(raw) if raw else '',
            }
        if not seen['enrolled']:
            return {'enrolled': False, 'at': now, 'qualify': self.qualify(seen, now)}
        key = (seen['account'], seen['device'], seen['phase'])
        if cached and cached[0] == key and 0 <= now - cached[1] < VIEW_SECONDS:
            return cached[2]
        value = {**self.compute(seen, now), 'qualify': self.qualify(seen, now)}
        with self.lock:
            self.cached = (key, now, value)
        return value

    def qualify(self, seen, now):
        """Autopilot floor today: the four checks (autopilot_qualify), None when it fails."""
        try:
            share, measured = None, 0.0
            account, device = seen['account'], seen['device']
            if seen['enrolled'] and account and device:
                with read_view(self.store) as view:
                    rows = self.open_rows(view.h.db, account, device)
                    if rows:
                        share, measured = autopilot_qualify.uptime_today(
                            view.h.db, account, device, rows[0]['joined'], now
                        )
            if self.version is None:
                self.version = self.macos()
            try:
                count = self.downloaded()
            except Exception:
                count = None
            result = autopilot_qualify.qualify(
                self.version, seen['enrolled'] is True, count, share, measured
            )
            return autopilot_qualify.view(result, now, measured)
        except Exception:
            if not self.qualify_failed:
                self.qualify_failed = True
                log.exception('Autopilot floor qualify reading failed')
            return None

    def compute(self, seen, now):
        account, device = seen['account'], seen['device']
        base_view = {'enrolled': True, 'at': now, 'phase': seen['phase'], 'since': None}
        if not account or not device:
            return {**base_view, 'floor': None, 'compare': None}
        with read_view(self.store) as view:
            db = view.h.db
            rows = self.open_rows(db, account, device)
            if not rows:
                return {**base_view, 'floor': None, 'compare': None}
            joined, data = rows[0]['joined'], json.loads(rows[0]['data'] or '{}')
            minutes = minute_rows(
                db.execute(
                    'SELECT at,ready,resident FROM autopilot_minutes WHERE account=? AND device=? '
                    'AND at>=? ORDER BY at',
                    (account, device, int(joined // 60) * 60),
                ).fetchall()
            )
            ready_seconds = sum(r for _, r, _ in minutes)
            credits = {
                int(r[0]): r[1] / 1e6
                for r in db.execute(
                    """SELECT CAST(c.at/60 AS INT)*60,SUM(c.micro_usd) FROM opt_credits c
                    WHERE c.account=? AND c.at>=? AND c.at<? AND c.model!='base_reward'
                    AND c.provider IN (SELECT provider FROM opt_identity WHERE device=?)
                    GROUP BY CAST(c.at/60 AS INT)""",
                    (account, joined - 60, now, device),
                )
            }
            base = {}
            for at, micro in db.execute(
                "SELECT at,micro_usd FROM opt_credits WHERE account=? AND model='base_reward' "
                'AND at>=? AND at<?',
                (account, joined, now),
            ):
                if finite(at) and finite(micro):
                    d = date.fromtimestamp(at)
                    base[d] = base.get(d, 0.0) + micro / 1e6
            picks = [
                (r[0], r[1])
                for r in db.execute(
                    'SELECT at,model FROM autopilot_picks WHERE account=? AND device=? AND at>=? '
                    'ORDER BY at',
                    (account, device, joined),
                )
                if finite(r[0]) and isinstance(r[1], str)
            ]
            calibration = data.get('calibration') or {}
            calibration = calibration if isinstance(calibration, dict) else {}
            curve_set = calibration.get('curves')
            curve_set = curve_set if isinstance(curve_set, dict) else {}
            ratios = calibration.get('ratios')
            ratios = ratios if isinstance(ratios, dict) else {}
            default_home = (data.get('home') or {}).get('model')
            wanted = sorted(
                m
                for m in ({default_home} | {p for _, p in picks} | {GEMMA})
                if isinstance(m, str)
                and len(members(m)) == 1
                and curve_usable(curve_set.get(m))
                and ratio_of(ratios, m)
            )
            network = network_minutes(view, wanted, int(joined // 60) * 60, now - 120)
            joined_day = date.fromtimestamp(joined)
            usd, known = floor.paid_days(
                db, account, device, floor.day_start(joined_day), now, now
            )
            darkbloom = floor.program(db, account, device, joined, now)
        snap = data.get('floor') or {}
        if self.version is None:
            self.version = self.macos()
        since = floor.since_joining(usd, known, joined, now)
        result = compare(
            minutes,
            credits,
            base,
            picks,
            default_home,
            curve_set,
            network,
            joined,
            now,
            bool(snap.get('small')),
            ratios,
            data.get('baseUsdPerHour'),
        )
        return {
            **base_view,
            'since': joined,
            'exact': bool(snap.get('exact')),
            'floor': floor.view(
                snap,
                since,
                ready_seconds / (now - joined) if now > joined else None,
                floor.macos_view(self.version),
                darkbloom,
            ),
            'compare': compare_view(result),
        }


# ---- wiring ----------------------------------------------------------------------------------


def manager_pick(optimizer, now, resident):
    """The Manager's home as it would choose it now (ManagerControl.home: read only, the same
    call the Optimizer's GET previews make). Under Autopilot the serving model it compares with
    is its saved home, else the one model loaded."""
    with optimizer.lock:
        settings = copy.deepcopy(optimizer.state)
        live = copy.deepcopy(optimizer.live) or {}
    saved = ((settings.get('manager') or {}).get('home') or {}).get('model')
    current = saved or selection_key(list(resident)[:1] if len(resident) == 1 else None)
    return optimizer.manager.home(settings, live, current, now)


def base_per_hour(memory_gb):
    """The base reward of this Mac's memory tier per hour (excursions' tiers, a 30-day month):
    what an hour with no model loaded loses. None without the memory size."""
    if not finite(memory_gb) or memory_gb <= 0:
        return None
    from excursions import floor_usd_per_month

    return floor_usd_per_month(memory_gb) / FLOOR_HOURS


def frozen_curves(calibration, account, device, home, now):
    """R3's calibration in force now (its 'curves' were fitted at the start of today on the 30
    days before): what the Manager side keeps from the joining moment."""
    return calibration.current(account, device, home, now)


def memory_gb(optimizer):
    with optimizer.lock:
        return ((optimizer.live or {}).get('hardware') or {}).get('memoryTotalGB')


def downloaded_models(optimizer, now):
    """How many models `darkbloom models list` showed at the Optimizer's last discovery (it
    refreshes them every 5 minutes); None before one, after a failed one, or when it is stale."""
    with optimizer.lock:
        local = copy.deepcopy(optimizer.local)
        at, error = optimizer.discovery_at, optimizer.discovery_error
    if error or not finite(at) or at <= 0 or not 0 <= now - at <= 600:
        return None
    return autopilot_qualify.downloaded_count(local)


def read_daemon_state(home):
    try:
        with open(home / '.darkbloom/daemon-state.json') as f:
            value = json.load(f)
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def attach(collector):
    """The collector's AutopilotEarnings, or None when it can't be set up. Never raises."""
    try:
        o = collector.optimizer
        options = {'at': None, 'value': ()}

        def state(raw, now):
            # The launch agent's --config (which provider.toml): read again every few minutes.
            if options['at'] is None or not 0 <= now - options['at'] < OPTIONS_SECONDS:
                options['value'], options['at'] = o.config_options(), now
            return o.autopilot_state(raw if raw is not None else {}, options['value'], now=now)

        return AutopilotEarnings(
            collector.history,
            o.store,
            state,
            read_raw=lambda: read_daemon_state(collector.home),
            account=lambda: collector.account,
            pick=lambda now, resident: manager_pick(o, now, resident),
            curves_at=lambda account, device, home, now: frozen_curves(
                o.pay_calibration, account, device, home, now
            ),
            memory=lambda: memory_gb(o),
            downloaded=lambda: downloaded_models(o, time.time()),
        )
    except Exception:
        log.exception('Autopilot earnings unavailable')
        return None
