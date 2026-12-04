"""R3: out-of-sample calibration of this Mac's predicted pay on every model except home.

BK Strategy Lab (B41, Sep 30 2026; work/strategy-lab-2026-10-01/R3-SPEC-AND-PROPOSALS.md): on
days it had not seen, the pressure curve (demand_curves) predicted more than this Mac's non-home
models really paid: gpt-oss +46%, Qwen3.8 +138%, nemotron +58%, pooled +72%, while the home
(gemma) was -2%. A thin model's level is pulled toward a pool that the home's hundreds of hours
dominate. The curve is least-squares fitted, so on its own training data it is about unbiased: the
optimism only shows on later days, and the correction is measured out of sample.

    predicted(m, p) = curve(m, p) x c_m       every model except the Manager's home (c = 1)
    c_m = (h_m r_m + H rho) / (h_m + H)       H = PRIOR_HOURS = 4 warm hours
    r_m = realized $ / predicted $ over m's scored half-hours in the last WINDOW_SECONDS (30 days)
    h_m = the warm hours of those half-hours
    rho = the same ratio pooled over every non-home model (1.0 while nothing is scored)

A scored half-hour is a steady-state period of m on this Mac (demand_curves.periods, within its
local day), scored at its own pressure against the curve fitted on demand_curves.LOOKBACK_SECONDS
of data before the start of that local day: in-sample ratios fix nothing. Each local day is fitted
once (a past day's fit never changes, so it is cached). A model never run here (h = 0) gets rho.
The range scales by the same factor. Factors stay within MAX_FACTOR: one lucky week can't make the
Manager several times keener on a model.

Held out on Andrew's Mac (Sep 11-30, each day predicted only from earlier days): non-home bias
+72% -> -20%, MAE 0.0351 -> 0.0243 $/h; home unchanged (calibrating gemma as well would push it
from -2% to +9%). Replayed through the Manager's rules it turns every switching rule from losing
into about neutral (strategylab/verify_r3.py). It is a safety fix: it doesn't make switching pay.

Margin (1.63): the same scored half-hours also say how far this Mac's estimate runs from what it
earns, which is the allowance the Standard rule asks for on top of the switch's cost
(pay_now.allowance). Half-hours of one model are summed into MARGIN_BLOCK_SECONDS blocks (2 hours,
the horizon the Manager prices a switch over; one Mac's half-hour is mostly job luck), each block
with at least MARGIN_MIN_BLOCK_HOURS warm hours is compared with the estimate the Manager would have
used (c_m x the curve; home c = 1), and

    share = sum |realized - estimate| / sum estimate        over those blocks, dollar-weighted
    margin = (H_b share + MARGIN_PRIOR_HOURS DEFAULT) / (H_b + MARGIN_PRIOR_HOURS)    in [MIN, MAX]

where H_b is the blocks' warm hours. With no block it is MARGIN_DEFAULT (0.4, the public-data
figure the rule shipped with in the 1.63 test builds). The share is a property of this Mac's own
curves: pay_now applies it only to a pair priced on them.

One place: PayCalibration.current is the only source of the factors (cached, recomputed at most
every REFRESH_SECONDS) and factor() the only rule that applies them, to
- the curve (demand_curves.build: the shadow journal and the Models screen),
- the evidence lane's predicted $/h on this Mac (excursions.evaluate: the gain test and the
  switch cost) for evidence that isn't from peers; since Oct 6 the Manager's one rule reads Macs
  of this class or chip, whose ratio already carries the class's level, so there c is 1
  (excursions.PEER_SOURCES: applying it too counted the class deficit twice), and
- the spike lane's $ test (R4; retired Oct 6, deleted in 58) through rate().
A calibration also carries the curves it is scored against today ('curves': demand_curves'
pressure curve fitted at the start of this local day on the 30 days before it, the curve the lab's
E3 scales), so rate() = factor() x that curve is R3's predicted $/warm-hour, with no second fit.
Home choice uses realized pay. A $ test added to any lane must take its $/h through rate() (or
its non-home $/h through factor()) too, unless it prices from this class's own peers.
"""

import bisect
import copy
import logging
import math
import threading
from datetime import datetime, timedelta

import demand_curves as curves
from demand_baselines import network_minutes, read_view
from earnings_forecast import read_paid_evidence
from model_combinations import members

log = logging.getLogger('bloom.pay_calibration')

METHOD = 'oos-ratio-v1'
WINDOW_SECONDS = 30 * 86400  # scored half-hours: the last 30 days
PRIOR_HOURS = 4.0  # warm hours of scored pay at which a model's own ratio gets half the weight
MAX_FACTOR = 2.0
REFRESH_SECONDS = 1800  # recomputed at most every 30 minutes
RETRY_SECONDS = 300  # after a failed read
SETTLEMENT_SECONDS = 120  # credits of the last 2 minutes may not be recorded yet
SETTLED_SECONDS = 3600  # a local day this long over is scored for good (cached)
MARGIN_DEFAULT = 0.4  # the estimate's usual error as a share of its pay, before this Mac has any
MARGIN_BLOCK_SECONDS = 7200  # half-hours are summed to this long before they are compared
MARGIN_MIN_BLOCK_HOURS = 1.0  # a block needs this many warm hours to count
MARGIN_PRIOR_HOURS = 12.0  # warm hours at which the measured share gets half the weight
MARGIN_MIN, MARGIN_MAX = 0.2, 0.8
# Pay per load right now (1.63.1, Andrew Oct 23): the curve prices a load at the request sizes of
# the last 30 days. When requests get small for hours (Oct 22 night: 86 completion tokens a request
# in the class at 21Z, 18 at 00Z) the same load pays a fraction, and every estimate reads far above
# what the Mac is paid. The ratio of what this Mac was paid to what its estimate said over the last
# RECENT_SPAN scales the estimates that mean "now". It only lowers them: the failure it fixes is
# overstating, and the Manager's safe side is holding.
RECENT_SPAN = 3 * 3600
RECENT_MIN_HOURS = 1.0  # warm hours of steady half-hours needed before the ratio speaks
RECENT_MIN, RECENT_MAX = 0.1, 1.0
RING_MAX = 1.5  # the rings may rise this far above the curve; the switch rules never do


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def local_day(at):
    """Start of the local day containing `at` (the app's local day)."""
    d = datetime.fromtimestamp(at)
    return int(datetime(d.year, d.month, d.day).timestamp())


def next_day(start):
    """Start of the next local day (23 or 25 hours later across a daylight-saving change)."""
    d = datetime.fromtimestamp(start) + timedelta(days=1, hours=12)
    return int(datetime(d.year, d.month, d.day).timestamp())


def solo(evidence):
    return sorted(m for m in evidence if len(members(m)) == 1)


def window(evidence, start, end):
    """{model: minutes with start <= at < end} (the readers return minutes in time order)."""
    out = {}
    for m in solo(evidence):
        rows = (evidence[m] or {}).get('minutes') or []
        ats = [x['at'] for x in rows]
        if any(a > b for a, b in zip(ats, ats[1:])):
            rows = sorted(rows, key=lambda x: x['at'])
            ats = sorted(ats)
        part = rows[bisect.bisect_left(ats, start) : bisect.bisect_left(ats, end)]
        if part:
            out[m] = part
    return out


def fit(evidence, network, until, lookback=curves.LOOKBACK_SECONDS):
    """The curves demand_curves.build would have fitted at `until` from this Mac's own pay over
    `lookback` (no shared starting curves: those were built later): {model: curve}. A model
    with warm minutes but no steady half-hour gets the pooled curve, as in build."""
    minutes = window(evidence, until - lookback, until)
    points = {m: curves.periods(rows, network.get(m, {}), until) for m, rows in minutes.items()}
    pooled, fitted, _ = curves.curves_for(points, until)
    return fitted if pooled is not None else {}


def blank():
    return {'realized': 0.0, 'predicted': 0.0, 'hours': 0.0, 'periods': 0}


def day_scores(evidence, network, day, now, fits, lookback=curves.LOOKBACK_SECONDS):
    """[(period start, model, realized $, predicted $, warm hours)] of one local day: its
    steady half-hours (until `now`) against the curves fitted before the day began."""
    if day not in fits:
        fits[day] = fit(evidence, network, day, lookback)
    out = []
    # A day that began before the pay epoch was fitted on pay as it was: its half-hours since the
    # epoch are not scored against that curve (they would read the change as a miss).
    e = curves.pay_epoch(now)
    for m, rows in window(evidence, day, min(next_day(day), now)).items():
        c = fits[day].get(m)
        if not c:
            continue  # not run in the month before that day: nothing was predicted
        for p in curves.periods(rows, network.get(m, {}), now):
            if e is not None and day <= e['at'] <= p['at']:
                continue
            q = c['level'] * curves.shape(p['pressure'], c['exponent'])
            if q:
                out.append((p['at'], m, p['usdPerHour'] * p['hours'], q * p['hours'], p['hours']))
    return out


def scores(
    evidence, network, now, fits=None, done=None, span=WINDOW_SECONDS, lookback=curves.LOOKBACK_SECONDS
):
    """Out-of-sample scores per model: {model: {'realized', 'predicted' ($ over the scored
    half-hours), 'hours', 'periods'}}. Each half-hour of the last `span` seconds is scored at its
    pressure against the curves fitted before the start of its local day. The caches are filled
    in and reused: `fits` {day start: curves}, `done` {day start: day_scores} of days that ended
    SETTLED_SECONDS ago (neither changes again), so a refresh reads and fits only new days."""
    fits = {} if fits is None else fits
    done = {} if done is None else done
    start = now - span
    out = {}
    for day in days(start, now):
        items = done.get(day)
        if items is None:
            items = day_scores(evidence, network, day, now, fits, lookback)
            if next_day(day) <= now - SETTLED_SECONDS:
                done[day] = items
        for at, m, realized, predicted, hours in items:
            if at < start:
                continue
            s = out.setdefault(m, blank())
            s['realized'] += realized
            s['predicted'] += predicted
            s['hours'] += hours
            s['periods'] += 1
            block = s.setdefault('blocks', {}).setdefault(int(at // MARGIN_BLOCK_SECONDS), [0.0, 0.0, 0.0])
            block[0] += realized
            block[1] += predicted
            block[2] += hours
            if at >= now - RECENT_SPAN:
                s.setdefault('recent', []).append([at, realized, predicted, hours])
    return out


def days(start, now):
    """Starts of the local days from the one containing `start` up to `now`."""
    out, day = [], local_day(start)
    while day < now:
        out.append(day)
        day = next_day(day)
    return out


def bounded(value):
    return min(MAX_FACTOR, max(0.0, value))


def margin(scored, factor_of, prior_hours=MARGIN_PRIOR_HOURS):
    """{'share', 'measured', 'hours', 'blocks'}: the estimate's usual error as a share of its pay on
    this Mac (module docstring, Margin). `factor_of(model)` is the factor the estimate carries.
    'measured' is the raw share (None with no block), 'share' the shrunk and bounded one."""
    error = estimate = hours = 0.0
    blocks = 0
    for m, s in scored.items():
        c = factor_of(m)
        for realized, predicted, h in (s.get('blocks') or {}).values():
            q = c * predicted
            if q > 0 and h >= MARGIN_MIN_BLOCK_HOURS:
                error += abs(realized - q)
                estimate += q
                hours += h
                blocks += 1
    measured = error / estimate if estimate > 0 else None
    share = MARGIN_DEFAULT
    if measured is not None:
        share = (hours * measured + prior_hours * MARGIN_DEFAULT) / (hours + prior_hours)
    return {
        'share': min(MARGIN_MAX, max(MARGIN_MIN, share)),
        'measured': measured,
        'hours': hours,
        'blocks': blocks,
    }


def margin_share(cal):
    """The share of home's pay the Standard rule allows for estimate error on this Mac, from the
    calibration `cal`, or None: no usable calibration or no block scored yet (the default stands)."""
    if not isinstance(cal, dict) or cal.get('status') != 'ok':
        return None
    m = cal.get('margin')
    if not isinstance(m, dict) or not (m.get('blocks') or 0) or not finite(m.get('share')):
        return None
    return m['share']


def factors(scored, home, prior_hours=PRIOR_HOURS):
    """{'rho', 'rhoHours', 'models': {model: {'factor', 'ratio', 'hours', 'periods'}}, 'margin'}:
    the shrunk factor of every scored model; home's is 1."""
    others = [s for m, s in scored.items() if m != home]
    predicted = sum(s['predicted'] for s in others)
    rho = sum(s['realized'] for s in others) / predicted if predicted > 0 else 1.0
    models = {}
    for m, s in sorted(scored.items()):
        own = s['realized'] / s['predicted'] if s['predicted'] > 0 else 1.0
        c = (s['hours'] * own + prior_hours * rho) / (s['hours'] + prior_hours)
        models[m] = {
            'factor': 1.0 if m == home else bounded(c),
            'ratio': own,
            'hours': s['hours'],
            'periods': s['periods'],
            'home': m == home,
        }
    return {
        'rho': rho,
        'rhoHours': sum(s['hours'] for s in others),
        'models': models,
        'margin': margin(scored, lambda m: models[m]['factor']),
    }


def recent(scored, factor_of, now):
    """{'ratio', 'raw', 'hours', 'periods'}: what this Mac was paid over the last RECENT_SPAN
    against what the estimate said (module docstring, Pay per load right now), or None with fewer
    than RECENT_MIN_HOURS warm hours of steady half-hours. `factor_of(model)` is the factor the
    estimate carries. 'raw' is the plain ratio, 'ratio' the one the switch rules apply (held to RECENT_MIN..MAX, so
    it only lowers), 'ring' the one the Overview's rings apply (RECENT_MIN..RING_MAX: it may rise)."""
    paid = said = hours = 0.0
    periods = 0
    for m, s in scored.items():
        c = factor_of(m)
        for at, realized, predicted, h in s.get('recent') or []:
            if at >= now - RECENT_SPAN:
                paid += realized
                said += c * predicted
                hours += h
                periods += 1
    if hours < RECENT_MIN_HOURS or not said > 0:
        return None
    raw = paid / said
    return {
        'ratio': min(RECENT_MAX, max(RECENT_MIN, raw)),
        'ring': min(RING_MAX, max(RECENT_MIN, raw)),
        'raw': raw,
        'hours': hours,
        'periods': periods,
    }


def recent_ratio(cal):
    """The factor that scales a 'now' estimate (1.0 when there is no usable calibration or too
    little recent pay to say): the calibration's recent ratio, never above 1."""
    if not isinstance(cal, dict) or cal.get('status') != 'ok':
        return 1.0
    r = cal.get('recent')
    ratio = r.get('ratio') if isinstance(r, dict) else None
    return min(RECENT_MAX, max(RECENT_MIN, ratio)) if finite(ratio) else 1.0


def ring_ratio(cal):
    """The factor the Overview's rings scale by: the calibration's recent ratio held to
    RECENT_MIN..RING_MAX, so it may rise above 1 when this Mac is paid over its curve (1.0 when
    unusable). The switch rules use recent_ratio, which only lowers."""
    if not isinstance(cal, dict) or cal.get('status') != 'ok':
        return 1.0
    r = cal.get('recent')
    ratio = r.get('ring') if isinstance(r, dict) else None
    return min(RING_MAX, max(RECENT_MIN, ratio)) if finite(ratio) else 1.0


def day_curves(fits, at):
    """(start, {model: curve}) of the latest local day in `fits` that began by `at`: the curves
    R3 scores that day's half-hours against (fitted on the 30 days before it), or (None, {})."""
    started = [d for d in fits or {} if d <= at]
    if not started:
        return None, {}
    day = max(started)
    return day, fits[day] or {}


def calibration(evidence, network, now, home, fits=None, scored=None):
    """Pure: the calibration in force at `now` from this Mac's paid minutes (evidence, as
    read_paid_evidence returns them) and per-minute network pressure (network_minutes). It needs
    LOOKBACK + WINDOW (60 days) of both: each day of the window is scored against a curve fitted
    on the 30 days before it. 'curves' (rate): the ones fitted at the start of this local day
    (from `fits`, filled in when the scores are computed here), 'curvesFrom' that day's start."""
    fits = {} if fits is None else fits
    if scored is None:
        scored = scores(evidence, network, now, fits)
    day, fitted = day_curves(fits, now)
    scored_factors = factors(scored, home)
    out = {
        'status': 'ok' if home else 'no home',
        'method': METHOD,
        'home': home,
        'at': now,
        'windowDays': WINDOW_SECONDS // 86400,
        'priorHours': PRIOR_HOURS,
        **scored_factors,
        'recent': recent(scored, lambda m: scored_factors['models'][m]['factor'], now),
        'curvesFrom': day,
        # xmin/xmax: the log pressures the curve was fitted on (the Model demand card's pay zones
        # never extrapolate past them; collector.pay_curves).
        'curves': {
            m: {k: c.get(k) for k in ('level', 'exponent', 'hours', 'periods', 'xmin', 'xmax')}
            for m, c in sorted(fitted.items())
            if isinstance(c, dict)
        },
    }
    return out


def factor(cal, model):
    """The one rule: c for `model` under calibration `cal`. 1 for the home, a pair, or without a
    usable calibration; a model with no scored half-hour gets the pooled ratio rho."""
    if not isinstance(cal, dict) or cal.get('status') != 'ok' or not isinstance(model, str):
        return 1.0
    if model == cal.get('home') or len(members(model)) != 1:
        return 1.0
    row = (cal.get('models') or {}).get(model) or {}
    if finite(row.get('factor')):
        return row['factor']
    rho = cal.get('rho')
    return bounded(rho) if finite(rho) else 1.0


def curve(cal, model):
    """The pay curve `cal` carries for `model` ({'level', 'exponent', ...}: demand_curves' pressure
    curve fitted at the start of the calibration's local day), or None: no usable calibration, a
    pair, or a model with no paid minutes on this Mac in the 30 days before that day."""
    if not isinstance(cal, dict) or cal.get('status') != 'ok' or not isinstance(model, str):
        return None
    if len(members(model)) != 1:
        return None
    c = (cal.get('curves') or {}).get(model)
    if not isinstance(c, dict) or not finite(c.get('level')) or not finite(c.get('exponent')):
        return None
    return c if c['level'] >= 0 else None


def rate(cal, model, pressure):
    """R3's predicted steady $/warm-hour for `model` at `pressure` (requests per warm provider, as
    demand_curves reads it): factor(cal, model) x its curve (curve). None without a usable
    calibration, a curve for the model or a pressure >= 0. The one $ estimate a lane's $ test
    reads (R4: the spike lane, deleted in 58)."""
    c = curve(cal, model)
    if c is None or not finite(pressure) or pressure < 0:
        return None
    return factor(cal, model) * c['level'] * curves.shape(pressure, c['exponent'])


def describe(cal, model):
    """What a prediction row shows about its factor: {'factor', 'hours', 'ratio', 'basis'} where
    basis is 'home' (unchanged), 'own' (its own scored hours, shrunk toward rho) or 'pooled'
    (none of its own: rho); None without a usable calibration."""
    if not isinstance(cal, dict) or cal.get('status') != 'ok':
        return None
    row = (cal.get('models') or {}).get(model) or {}
    home = model == cal.get('home')
    hours = row.get('hours') or 0.0
    return {
        'factor': round(factor(cal, model), 4),
        'hours': round(hours, 2),
        'ratio': round(row['ratio'], 4) if finite(row.get('ratio')) and hours else None,
        'basis': 'home' if home else 'own' if hours else 'pooled',
    }


def view(cal):
    """JSON-safe, rounded: what the API and the Manager's evidence show."""
    if not isinstance(cal, dict):
        return None
    out = {k: cal.get(k) for k in ('status', 'method', 'home', 'at', 'windowDays', 'priorHours')}
    if cal.get('error'):
        out['error'] = cal['error']
    if finite(cal.get('rho')):
        out['rho'] = round(cal['rho'], 4)
        out['rhoHours'] = round(cal.get('rhoHours') or 0.0, 2)
    r = cal.get('recent')
    if isinstance(r, dict) and finite(r.get('ratio')):
        out['recent'] = {
            'ratio': round(r['ratio'], 4),
            'ring': round(r['ring'], 4) if finite(r.get('ring')) else None,
            'raw': round(r['raw'], 4) if finite(r.get('raw')) else None,
            'hours': round(r.get('hours') or 0.0, 2),
        }
    m = cal.get('margin')
    if isinstance(m, dict) and finite(m.get('share')):
        out['margin'] = {
            'share': round(m['share'], 4),
            'measured': round(m['measured'], 4) if finite(m.get('measured')) else None,
            'hours': round(m.get('hours') or 0.0, 2),
            'blocks': m.get('blocks') or 0,
        }
    out['models'] = [
        {
            'model': m,
            'factor': round(r['factor'], 4),
            'ratio': round(r['ratio'], 4),
            'hours': round(r['hours'], 2),
            'periods': r['periods'],
            'home': r['home'],
        }
        for m, r in sorted((cal.get('models') or {}).items())
    ]
    return out


class PayCalibration:
    """This Mac's factors, cached per account and device and recomputed at most every
    REFRESH_SECONDS from a read-only snapshot of the history (no history lock held while it
    fits). Past days' fits and scores never change, so a refresh reads and fits only what is new
    (usually today so far); the first one after launch reads 60 days (~4 s on Andrew's Mac).
    Scores don't depend on which model is home: current() applies the home on each call."""

    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.computing = threading.Lock()
        self.key = None
        self.scored = None
        self.at = None
        self.failed_at = None
        self.error = None
        self.fits = {}
        self.done = {}
        self.epoch = None  # curves.epoch_signature the cached fits and scores were made under

    def current(self, account, device, home, now):
        """The calibration for `home` at `now`, or a status-only dict ('unavailable', 'error')."""
        if not account or not device:
            return {'status': 'unavailable', 'method': METHOD, 'home': home, 'at': now}
        key = (account, device)
        due, have = self.due(key, now)
        # While another thread refreshes a stale value, use that value rather than wait.
        if due and self.computing.acquire(blocking=not have):
            try:
                if self.due(key, now)[0]:  # it may have just been refreshed
                    self.refresh(key, now)
            finally:
                self.computing.release()
        with self.lock:
            if self.key != key or self.scored is None:
                return {
                    'status': 'error',
                    'method': METHOD,
                    'home': home,
                    'at': now,
                    'error': self.error or 'not computed',
                }
            out = calibration(
                None, None, self.at, home, fits=self.fits, scored=copy.deepcopy(self.scored)
            )
            if self.error:
                out['error'] = self.error  # the last refresh failed: these are older factors
            return out

    def due(self, key, now):
        """(a refresh is due, factors for this key exist)."""
        with self.lock:
            same = self.key == key
            fresh = same and self.at is not None and 0 <= now - self.at < REFRESH_SECONDS
            failed = same and self.failed_at is not None and 0 <= now - self.failed_at < RETRY_SECONDS
            return not fresh and not failed, same and self.scored is not None

    def refresh(self, key, now):
        account, device = key
        start = local_day(now - WINDOW_SECONDS)
        # Fits made before the hosted file (and so the pay epoch) was known, or under other
        # ratios, are not kept: a 10x curve would otherwise stand all day.
        epoch = curves.epoch_signature(now)
        with self.lock:
            same = self.key == key and not curves.epoch_moved(self.epoch, epoch)
            made_under = epoch if not same else self.epoch
            fits = {d: c for d, c in self.fits.items() if d >= start} if same else {}
            done = {d: c for d, c in self.done.items() if d >= start} if same else {}
        # Days not scored for good need their own minutes; a day not fitted yet also the month
        # before it.
        need = [d for d in days(start, now) if d not in done]
        first = min(
            [d - curves.LOOKBACK_SECONDS for d in need if d not in fits] + need + [now]
        )
        try:
            with read_view(self.store) as view:
                evidence = read_paid_evidence(view, account, device, first, now, now)
                network = network_minutes(view, solo(evidence), first, now - SETTLEMENT_SECONDS)
            scored = scores(evidence, network, now, fits, done)
        except Exception as e:  # never in the way of the Manager: the last factors stand
            log.exception('Pay calibration failed')
            with self.lock:
                if self.key != key:
                    self.key, self.scored, self.at, self.fits, self.done = key, None, None, {}, {}
                self.failed_at, self.error = now, type(e).__name__
            return
        with self.lock:
            self.key, self.scored, self.at, self.fits, self.done = key, scored, now, fits, done
            # The epoch the cached fits were made under: kept while they are kept, so ratios that
            # drift a few percent an hour are compared with where they started, not with the last step.
            self.epoch = made_under
            self.failed_at = self.error = None
