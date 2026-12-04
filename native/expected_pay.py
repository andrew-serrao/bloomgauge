"""Expected pay per hour for each model on this Mac: one estimate for the Next hour forecast, the
model chooser and the Manager (Projections, Oct 27 2026).

Three tiers, best first. Median miss on the next hour in backtests on Andrew's own paid hours
since the spam fix (1.00 = exact):
  own      this Mac's own paid dollars per warm hour on the model. While the model is running
           (LAST_HOUR_MIN_WARM warm in the last hour) it is that last hour's rate; otherwise the
           geometric mean of its last 3 hours and its last 24 hours. Over 1,585 next hours on 69
           Macs (Oct 25-29) the last hour missed by x1.62 and the 3 h + 24 h mean by x2.00 (one
           big hour lifts the day's mean, which read high 65% of hours); replaying the Manager's
           picks with it earned +0.23c/h (Andrew chose it for the running model, Oct 29 18:41Z).
           Hourly pay is noisy: x/÷3 held about 3 hours in 4.
  class    Macs like yours, paid (basis source 'shared'; Andrew, Oct 27 19:35Z): what Macs of this
           type (chip and exact memory, 5+ Macs; else the chip, any memory, 3+) that share
           detailed usage data were really paid per loaded hour on the model, reaching back from
           its newest complete hour until SHARED_MAC_HOURS of loaded Mac time stand behind it
           (shared_pay.py), x how this Mac does next to them. Real pay, so no list price and no paid/list
           share. Without a fresh group, the list-priced class estimate below.
  class    Macs of this class: their requests per Mac-hour on the model over the last 2 complete
           hours (network_view) x what one request of the model is worth now, its own input and
           output tokens at list price (network_supply_demand; never the network-wide prompt
           size, which priced Qwen3.5-9B at a third) x the share of list price this Mac's credits
           pay (cache reads pay less) x how this Mac does next to its class.
  network  the network's average loaded Mac on the model, with the same factors. A rough
           estimate: never a reason for the Manager to switch (`switchable`).
Nothing before EPOCH counts: Darkbloom's spam fix (Oct 25 2026, 19:50 UTC) changed what a
request pays. There is no regime switch: `change` only labels a recent move.

Where a model has both an own figure and a shared one, the two are blended in logs (Andrew, Oct 29:
weight each by how often it has actually missed). The weight is the one that would have missed
least on this Mac's own past hours on the model, from how far each figure missed and how much the
two missed together, and it starts from BLEND_PRIOR while there are few such hours. The prior gives
own pay all the weight: on 27 hours of shared data the two missed together (0.78) and own missed
less, so the shared figure earns weight only where it has missed less on this Mac.

Each estimate's `low`-`high` band is sized to hold what the next hour pays 8 hours in 10 (Andrew,
Oct 27). The own tier measures it per model: it replays itself at the start of each past hour on
the model since EPOCH and keeps the 10% and 90% points of what those hours paid against it, blended
with BAND_PRIOR while it has few of them, and always wide enough to hold the estimate itself.
The shared class figure takes the x/÷ the shared file measured for this Mac's chip: how far one
Mac's hour strayed from the figure (`spread`; Andrew, Oct 28). `scored` is the hours behind the
band (0: not measured, the default width). `usdPerHour` itself never changes with the band: it is
what the Manager switches on, and `mid` (the bar's dot) is the same figure, so a model shows one
number everywhere (Andrew, Oct 29).

What the screens show (`gather`) is a pay rate, so its band holds what this Mac's next RATE_HOURS
paid per warm hour, not one hour (Andrew, Oct 29). One hour since EPOCH landed within x22 of the
estimate 8 times in 10 on Andrew's hours (Oct 25-29), mostly luck; his 3-hour stretches landed
within x7-11. `bandHours` in the basis says which.
"""

import math
import sqlite3
import time

import bloom_events
from network_supply_demand import feed_id, price_of

EPOCH = 1792958400  # 2026-10-25 20:00 UTC, the first whole hour after Darkbloom's spam fix
HOUR = 3600
SHORT_SECONDS = 3 * HOUR
LONG_SECONDS = 24 * HOUR
MIN_WARM_HOURS = 1.0  # warm time each own window needs
LAST_HOUR_MIN_WARM = 0.5  # warm hours in the last hour that mean the model is running
FLOOR_USD = 1e-5  # a window's rate before the geometric mean, so one idle window isn't zero
# x/÷ range around the next hour where it is not measured (the shared figure takes the file's
# measured spread when there is one). Unmeasured on this Mac, so no narrower than the own tier's
# measured 8-in-10 band (about x15 wide).
SPREAD = {'class': 4.0, 'network': 5.0}
BAND_COVER = 0.8  # share of past hours the band holds: 8 in 10
# The own band before a model has hours of its own: next-hour pay / estimate at the 10% and 90%
# points over Andrew's 298 scored hours on all models, Oct 13-27 2026 (median 0.89).
BAND_PRIOR = (0.18, 2.4)
# The same for RATE_HOURS stretches: Andrew's 54 three-hour stretches since EPOCH against the
# estimate at their start, Oct 25-29 2026 (median 1.09). One hour over the same time: 0.13-3.2.
RATE_PRIOR = (0.33, 3.3)
RATE_HOURS = 3  # the stretch the screens' band holds 8 in 10 times
BAND_HOURS = 10  # scored hours at which a model's own band counts half
BAND_KEEP = 168  # the newest scored hours a band stands on
BAND_RATIO = (0.02, 50.0)  # one hour's pay / estimate, clipped so an idle hour can't stretch it
SCORE_MIN_WARM = 0.5  # warm hours a past hour needs to be scored
LONG_PLAN_SECONDS = 6 * HOUR
LONG_PLAN_SPREAD = 2.0  # own and class over 6 hours or more: busy and quiet hours average out
CLASS_HOURS = 2  # complete class hours a request rate averages
# Loaded Mac-hours the shared figure reaches back for: busy groups stay current, thin ones reach
# further back, never past the file (Andrew, Oct 29). 3, down from 300 (Andrew, Oct 30): with the
# live 60 minutes (#202) the newest data now leads; on 2,085 shared Mac-hours (81 Macs) 3 missed the
# next hour 13% less than 300 (0.843 vs 0.971). A big group: its newest hour; a thin one: back to 3.
SHARED_MAC_HOURS = 3.0
SHARED_LATE = HOUR  # the shared file holds an hour about an hour after it ends
# The own-vs-shared blend's start: how far each figure misses the next hour (sd of log pay over the
# figure) and how much the two misses move together, from 449 Mac-hours with both on 39 Macs
# (Oct 27-29). On these alone the blend is all own pay.
BLEND_PRIOR = (0.70, 0.97, 0.78)
BLEND_HOURS = 10  # this Mac's scored hours at which its own measure counts half
CLASS_AGE = 3 * HOUR  # the newest of them ends within this
SHARED_AGE = 6 * HOUR  # shared pay: Macs send hourly; a quiet hour or two keeps the figure
SHARED = None  # the collector's shared_pay lookup (use_shared), for callers that pass none
SHARED_SPREAD = None  # the collector's (model) -> shared x/÷ or None (use_shared), likewise
FEED_AGE = 4 * HOUR  # the network file publishes 2-3 hours late (network_supply_demand)
REALIZE_PRIOR = 0.95  # paid share of list price where this Mac has few credits on the model
REALIZE_USD = 0.05  # list dollars at which this Mac's own share counts half
REALIZE_RANGE = (0.3, 1.1)
FACTOR_HOURS = 3.0  # warm hours at which this Mac's own factor counts half
# This Mac's hours its factor against the class compares: 3 days, not 1. On Andrew's paid hours
# since Oct 23 the class figure missed by 2.5x with 3 days and 3.1x with 1 (Oct 27).
FACTOR_SECONDS = 72 * HOUR
# A class request's size against the network's: the class's output tokens per request over the
# model's, applied to the whole request (its prompt is not counted per Mac). Andrew's Gemma jobs
# were a quarter of the network's prompt and 0.4 of its output; the class's output per request
# matched his, and sizing by it cut the class figure's overstatement from 5.6x to 2.4x (Oct 27).
SIZE_RANGE = (0.1, 10.0)
FACTOR_RANGE = (0.25, 4.0)
FACTOR_MIN_WARM = 0.5  # warm hours an hour needs to compare this Mac with a reference
CHANGE_RATIO = 2.0  # last 3 hours against the last 24 that earns a change label
FLAG_RATIO = 2.0
PROMPT_HOURS = 2  # flag.prompt: a model's prompt size this far off the network's this long
GAP_HOURS = 3  # flag.estgap: request-priced and token-priced class pay this far apart this long
LABELS = {'own': 'Your recent pay', 'class': 'Macs like yours', 'network': 'Rough estimate'}
LAST_HOUR_LABEL = 'Your last hour'  # the own tier's label while it is the running model's last hour
# This Mac's credits with their tokens, per model: what it was paid and the tokens behind it.
OWN_TOKENS = """
SELECT c.model,SUM(c.micro_usd)/1000000.0,SUM(t.prompt_tokens),SUM(t.output_tokens)
FROM opt_credits c JOIN workload_tokens t ON t.account=c.account AND t.id=c.id
WHERE c.account=? AND c.at>=? AND c.at<? AND c.model!='base_reward' AND c.micro_usd>=0
  AND typeof(t.prompt_tokens)='integer' AND typeof(t.output_tokens)='integer'
  AND t.prompt_tokens+t.output_tokens>0
  AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)
GROUP BY c.model"""


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def clamp(value, low, high):
    return min(max(value, low), high)


def paid_rate(minutes, start, end):
    """(paid USD per warm hour, warm hours, end of the last minute) over warm_evidence minutes
    wholly inside [start, end). The rate is None under MIN_WARM_HOURS."""
    usd = seconds = 0.0
    last = None
    for m in minutes:
        at = m.get('at')
        if not finite(at) or at < start or at + 60 > end:
            continue
        if not finite(m.get('usd')) or not finite(m.get('seconds')) or m['seconds'] <= 0:
            continue
        usd += m['usd']
        seconds += m['seconds']
        last = at + 60 if last is None else max(last, at + 60)
    hours = seconds / HOUR
    return (usd / hours if hours >= MIN_WARM_HOURS else None), hours, last


def hourly(minutes, start, end):
    """{hour: [paid USD, warm hours]} of warm_evidence minutes wholly inside [start, end)."""
    out = {}
    for m in minutes:
        at = m.get('at')
        if not finite(at) or at < start or at + 60 > end:
            continue
        if not finite(m.get('usd')) or not finite(m.get('seconds')) or m['seconds'] <= 0:
            continue
        row = out.setdefault(int(at // HOUR) * HOUR, [0.0, 0.0])
        row[0] += m['usd']
        row[1] += m['seconds']  # summed in seconds so 30 warm minutes are exactly half an hour
    return {h: [usd, seconds / HOUR] for h, (usd, seconds) in out.items()}


def change(short, long):
    """'up' or 'down' when the last 3 hours paid CHANGE_RATIO times more or less than the last 24,
    else None. A label only: the estimate itself never switches."""
    if short is None or long is None:
        return None
    if short > CHANGE_RATIO * max(long, FLOOR_USD):
        return 'up'
    if short * CHANGE_RATIO < long:
        return 'down'
    return None


def blend(short, long):
    """The own tier's figure from its last-3-hours rate (None: under MIN_WARM_HOURS) and its
    last-day rate."""
    if short is None:
        return long
    if short <= 0 and long <= 0:
        return 0.0
    return math.sqrt(max(short, FLOOR_USD) * max(long, FLOOR_USD))


def own_figure(short, long, last=None):
    """The own tier's figure: the last hour's rate while the model is running (`last`, None when
    under LAST_HOUR_MIN_WARM warm), else blend(short, long)."""
    return last if last is not None else blend(short, long)


def last_hour(minutes, until):
    """Paid USD per warm hour over the hour before `until`, or None under LAST_HOUR_MIN_WARM."""
    usd, hours = 0.0, 0.0
    for m in minutes:
        at = m.get('at')
        if not finite(at) or at < until - HOUR or at + 60 > until:
            continue
        if not finite(m.get('usd')) or not finite(m.get('seconds')) or m['seconds'] <= 0:
            continue
        usd += m['usd']
        hours += m['seconds'] / HOUR
    return usd / hours if hours >= LAST_HOUR_MIN_WARM else None


def past_figures(minutes, until, span=1):
    """[(hour, what the `span` hours from it paid per warm hour, the own tier's figure at its
    start)], newest first, the newest BAND_KEEP: stretches since EPOCH starting on an hour with
    SCORE_MIN_WARM warm and that warm per hour over the stretch, complete by `until`, whose figure
    is above zero. Stretches overlap: one starts at each warm hour."""
    hours = hourly(minutes, EPOCH, until)

    def rate(start, end):
        usd = warm = 0.0
        for h in range(start, end, HOUR):
            if h in hours:
                usd, warm = usd + hours[h][0], warm + hours[h][1]
        return usd / warm if warm >= MIN_WARM_HOURS else None

    out = []
    for h in sorted(hours, reverse=True):
        if len(out) >= BAND_KEEP:
            break
        if hours[h][1] < SCORE_MIN_WARM or h + span * HOUR > until:
            continue
        usd = warm = 0.0
        for g in range(h, h + span * HOUR, HOUR):
            if g in hours:
                usd, warm = usd + hours[g][0], warm + hours[g][1]
        if warm < SCORE_MIN_WARM * span:
            continue
        long = rate(max(h - LONG_SECONDS, EPOCH), h)
        if long is None:
            continue
        before = hours.get(h - HOUR) if h - HOUR >= EPOCH else None
        last = before[0] / before[1] if before and before[1] >= LAST_HOUR_MIN_WARM else None
        then = own_figure(rate(max(h - SHORT_SECONDS, EPOCH), h), long, last)
        if then > 0:
            out.append((h, usd / warm, then))
    return out


def past_ratios(minutes, until, span=1):
    """What each past stretch of `span` hours on the model paid per warm hour over the own tier's
    figure at its start, oldest first (past_figures' stretches)."""
    ratios = [
        clamp(paid / figure, *BAND_RATIO) for _, paid, figure in past_figures(minutes, until, span)
    ]
    return ratios[::-1]


def band_of(ratios, prior=BAND_PRIOR):
    """(low, high, scored): multipliers of the estimate and the hours behind them. The BAND_COVER
    middle of `ratios` (order statistics at (n + 1) x 10% and 90%, so a few hours don't make it
    narrow), each blended in logs with `prior` by n / (n + BAND_HOURS), and never past 1: the band
    always holds the estimate its dot shows."""
    n = len(ratios)
    if not n:
        return prior[0], prior[1], 0
    s = sorted(ratios)
    tail = (1 - BAND_COVER) / 2
    i, j = math.floor((n + 1) * tail) - 1, math.ceil((n + 1) * (1 - tail)) - 1
    low = s[i] if i >= 0 else min(s[0], prior[0])
    high = s[j] if j < n else max(s[-1], prior[1])
    w = n / (n + BAND_HOURS)

    def mix(x, prior):
        return math.exp(w * math.log(x) + (1 - w) * math.log(prior))

    return min(mix(low, prior[0]), 1.0), max(mix(high, prior[1]), 1.0), n


def middle_of(ratios, band):
    """(low, high): multipliers of the estimate where the middle half of `ratios` landed (order
    statistics at (n + 1) x 25% and 75%), inside `band`'s low-high; None under BAND_HOURS of them,
    where the band is mostly the prior. Fleet check Oct 30 (3,062 three-hour stretches, 112
    Mac-models): the next stretch landed in it 45% of the time, and it spans about 40% of the
    band's width, so the band's ends hold fewer hours than its middle (Andrew, Oct 30)."""
    n = len(ratios)
    if n < BAND_HOURS:
        return None
    s = sorted(ratios)
    i, j = max(math.floor((n + 1) * 0.25) - 1, 0), min(math.ceil((n + 1) * 0.75) - 1, n - 1)
    low, high = clamp(s[i], band[0], band[1]), clamp(s[j], band[0], band[1])
    return (low, high) if low <= high else None


def estimate(tier, usd, horizon, window, as_of, band=None, **basis):
    """One model's estimate: `usdPerHour` with its `low`-`high` band and `mid` (the dot: the same
    figure) in USD per hour, the
    past hours the band stands on (`scored`), the tier it came from, `basis` (`source` and
    `windowMinutes`, plus what that tier stood on) and `asOf` (the newest evidence behind it).
    `band` is band_of's, for the next hour only; else a fixed x/÷ range, not measured."""
    usd = max(0.0, usd)
    if band is not None and horizon < LONG_PLAN_SECONDS:
        low, high, scored = band
    else:
        s = LONG_PLAN_SPREAD if tier != 'network' and horizon >= LONG_PLAN_SECONDS else SPREAD[tier]
        low, high, scored = 1 / s, s, 0
    return {
        'usdPerHour': usd,
        'low': usd * low,
        'high': usd * high,
        'mid': usd,
        'scored': scored,
        'tier': tier,
        'label': LABELS[tier],
        'switchable': tier != 'network',
        'basis': {'source': tier, 'windowMinutes': round(window / 60), **basis},
        'asOf': as_of,
        'horizonSeconds': horizon,
        'change': None,
        'flags': [],
    }


def own_tier(minutes, until, horizon=HOUR, span=1):
    """The own tier at the settled time `until`, or None under an hour warm on the model in the
    last 24 hours (since EPOCH). Its next-hour band holds `span`-hour stretches (RATE_HOURS:
    RATE_PRIOR before it has its own)."""
    start = max(until - LONG_SECONDS, EPOCH)
    long_rate, hours, as_of = paid_rate(minutes, start, until)
    if long_rate is None:
        return None
    short_rate = paid_rate(minutes, max(until - SHORT_SECONDS, EPOCH), until)[0]
    last = last_hour(minutes, until) if until - HOUR >= EPOCH else None
    ratios = past_ratios(minutes, until, span) if horizon < LONG_PLAN_SECONDS else None
    band = band_of(ratios, RATE_PRIOR if span > 1 else BAND_PRIOR) if ratios is not None else None
    out = estimate(
        'own', own_figure(short_rate, long_rate, last), horizon, until - start, as_of, band,
        warmHours=round(hours, 2), lastThreeHours=short_rate, lastDay=long_rate, lastHour=last,
    )  # fmt: skip
    out['change'] = change(short_rate, long_rate)
    if last is not None:
        out['label'] = LAST_HOUR_LABEL
    if horizon < LONG_PLAN_SECONDS:
        out['basis']['bandHours'] = span
        # Where half the past stretches landed, drawn darker inside the band (display only).
        middle = middle_of(ratios, band)
        if middle:
            out['middleLow'], out['middleHigh'] = out['usdPerHour'] * middle[0], out['usdPerHour'] * middle[1]
    return out


def realize(paid, listed):
    """The share of list price this Mac's credits paid on a model, shrunk toward REALIZE_PRIOR
    when few list dollars stand behind it (Qwen3.5-9B paid 0.58 of list on Oct 27: cache reads)."""
    if not finite(paid) or not finite(listed) or listed <= 0:
        return REALIZE_PRIOR
    weight = listed / (listed + REALIZE_USD)
    return clamp(weight * paid / listed + (1 - weight) * REALIZE_PRIOR, *REALIZE_RANGE)


def own_factor(pairs):
    """How this Mac's pay compares with a reference over the same hours: `pairs` of (paid USD,
    reference USD, warm hours). The ratio of the sums, shrunk toward 1 on few hours (geometric
    weight hours / (hours + FACTOR_HOURS)), within FACTOR_RANGE. (1.0, 0.0) with nothing to
    compare."""
    paid = reference = hours = 0.0
    for p, r, h in pairs:
        paid, reference, hours = paid + p, reference + r, hours + h
    if hours <= 0 or reference <= 0:
        return 1.0, 0.0
    raw = clamp(paid / reference, *FACTOR_RANGE)
    weight = hours / (hours + FACTOR_HOURS)
    return clamp(math.exp(weight * math.log(raw)), *FACTOR_RANGE), hours


def read_feed(db, since, hourly=False):
    """{file model: {hour: (served requests, input tokens, output tokens, loaded Macs)}} for the
    network file's hours since `since` that carry tokens; {} before the file has any. `hourly`:
    only hours the file gave on their own, not a share of a 6-hour or daily bucket."""
    try:
        rows = db.execute(
            'SELECT model,hour,COALESCE(served,requests),input_tokens,output_tokens,loaded '
            'FROM network_supply_demand WHERE hour>=? AND input_tokens IS NOT NULL '
            'AND output_tokens IS NOT NULL' + (' AND res=3600' if hourly else ''),
            (since,),
        ).fetchall()
    except sqlite3.OperationalError:  # network_supply_demand makes the table on its first save
        return {}
    out = {}
    for model, hour, served, i, o, loaded in rows:
        if finite(hour) and finite(i) and finite(o):
            out.setdefault(model, {})[int(hour)] = (served or 0, i, o, loaded or 0)
    return out


def worth(hours, price):
    """{hour: (list USD per request, input tokens per request, output tokens per request, list USD
    per loaded Mac or None under one loaded Mac)} from one model's file hours and its (input,
    output) price."""
    out = {}
    for hour, (served, i, o, loaded) in hours.items():
        if served > 0:
            usd = (i * price[0] + o * price[1]) / 1e12
            per_mac = usd / loaded if loaded >= 1 else None
            out[hour] = (usd / served, i / served, o / served, per_mac)
    return out


def network_prompt(feed):
    """{hour: input tokens per request over every model in the file}."""
    totals = {}
    for hours in feed.values():
        for hour, (served, i, _, _) in hours.items():
            row = totals.setdefault(hour, [0.0, 0.0])
            row[0] += i
            row[1] += served
    return {h: i / s for h, (i, s) in totals.items() if s > 0}


def own_tokens(db, account, device, start, end):
    """{model: (paid USD, prompt tokens, output tokens)} of this Mac's credits in [start, end)."""
    try:
        rows = db.execute(OWN_TOKENS, (account, start, end, device)).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {m: (usd or 0.0, p or 0, o or 0) for m, usd, p, o in rows}


def class_hours(view, model):
    """{hour: (requests per Mac-hour, request-priced USD per Mac-hour or None, output tokens per
    request or None)} for this Mac's class on `model`, from network_view's GET /api/network/view."""
    if not isinstance(view, dict) or not finite(view.get('start')):
        return {}
    for entry in view.get('models') or ():
        if not isinstance(entry, dict) or entry.get('id') != model or not entry.get('fits'):
            continue
        requests, usd = entry.get('reqH') or [], entry.get('usdH') or []
        sizes = entry.get('ctReq') or []
        out = {}
        for i, r in enumerate(requests):
            if finite(r) and r >= 0:
                u = usd[i] if i < len(usd) and finite(usd[i]) else None
                c = sizes[i] if i < len(sizes) and finite(sizes[i]) and sizes[i] > 0 else None
                out[int(view['start']) + i * HOUR] = (r, u, c)
        return out
    return {}


def size(cls, hours, output):
    """A class request's worth against the model's average request: the class's mean output
    tokens per request over `hours` over `output` (the model's), within SIZE_RANGE; 1.0 when the
    class has no token count for them."""
    sizes = [cls[h][2] for h in hours if h in cls and cls[h][2] is not None]
    if not sizes or not finite(output) or output <= 0:
        return 1.0
    return clamp(sum(sizes) / len(sizes) / output, *SIZE_RANGE)


def newest(hours, until, count, age):
    """The newest `count` complete hours (start times) in `hours` by `until`, or [] when the
    newest of them ended over `age` before."""
    done = sorted(h for h in hours if h + HOUR <= until)[-count:]
    if not done or until - (done[-1] + HOUR) > age:
        return []
    return done


def apart(ratios, count):
    """The newest ratio when each of the newest `count` is FLAG_RATIO or more apart, else None."""
    if len(ratios) < count:
        return None
    last = ratios[-count:]
    if all(r >= FLAG_RATIO for r in last) or all(r * FLAG_RATIO <= 1 for r in last):
        return last[-1]
    return None


def shared_figure(paid_by, until):
    """(USD per loaded hour, the hours behind it, newest first) from shared_pay's hours complete by
    `until`: from the newest back until SHARED_MAC_HOURS loaded hours stand behind it, or (None, [])
    when the newest of them ended over SHARED_AGE before. A newest "hour" off the hour is the live
    last 60 minutes (shared_pay.parse_live): the whole hours it overlaps are left out."""
    done = sorted((h for h in paid_by if h + HOUR <= until), reverse=True)
    live = next((h for h in done if h % HOUR), None)  # shared_pay's live 60 minutes
    if live is not None:  # lead, and the whole hours they overlap go
        done = [live] + [h for h in done if h + HOUR <= live and not h % HOUR]
    if not done or until - (done[0] + HOUR) > SHARED_AGE:
        return None, []
    usd = loaded = 0.0
    used = []
    for h in done:
        used.append(h)
        usd += paid_by[h][0] * paid_by[h][2]
        loaded += paid_by[h][2]
        if loaded >= SHARED_MAC_HOURS:
            break
    return (usd / loaded if loaded > 0 else None), used


def shared_inputs(paid_by, until, weight, factor):
    """estimate.shared's fields for an estimate that stood on the shared figure (`weight`: its
    share in percent, 100 when it is the whole estimate): whether its newest part is the live 60
    minutes, the fewest Macs behind any hour used, the loaded minutes and hours it pooled, how
    many minutes before `until` its newest part ended, and this Mac's factor on it in percent.
    {} when there is no fresh shared figure."""
    usd, used = shared_figure(paid_by, until)
    if usd is None or not used:
        return {}
    return {
        'live': bool(used[0] % HOUR),
        'macs': min(paid_by[h][1] for h in used),
        'loaded': round(sum(paid_by[h][2] for h in used) * 60),
        'hours': len(used),
        'minutes': max(0, round((until - (used[0] + HOUR)) / 60)),
        'weight': weight,
        'factor': round(factor * 100) if finite(factor) else None,
    }


def own_weight(minutes, paid_by, factor, until):
    """(own pay's weight in the blend, the hours it was measured on): the weight that would have
    missed least on this Mac's past hours on the model, each scored against the own figure at its
    start and the shared figure as the file held it then (x this Mac's factor now). From how far
    each missed (log pay over figure, clipped like BAND_RATIO) and how much the two misses moved
    together, shrunk toward BLEND_PRIOR by BLEND_HOURS; within 0-1."""
    so, sg, rho = BLEND_PRIOR
    moments = [BLEND_HOURS * so * so, BLEND_HOURS * sg * sg, BLEND_HOURS * rho * so * sg]
    n = 0
    for h, paid, figure in past_figures(minutes, until):
        group = shared_figure(paid_by, h - SHARED_LATE)[0]
        if not group or group <= 0:
            continue
        eo = math.log(clamp(paid / figure, *BAND_RATIO))
        eg = math.log(clamp(paid / (group * factor), *BAND_RATIO))
        moments[0] += eo * eo
        moments[1] += eg * eg
        moments[2] += eo * eg
        n += 1
    vo, vg, c = (m / (n + BLEND_HOURS) for m in moments)
    spread = vo + vg - 2 * c
    if spread <= 1e-12:
        return 1.0, n
    return clamp((vg - c) / spread, 0.0, 1.0), n


def shared_factor(mine, pairs, tier):
    """This Mac's factor against a tier: its own on the model with FACTOR_HOURS of warm time, else
    the one across all its models."""
    same = own_factor(mine[tier])
    return same if same[1] >= FACTOR_HOURS else own_factor(pairs[tier])


def use_shared(source, spread=None):
    """Set the (model) -> shared pay hours lookup and the (model) -> x/÷ one every gather uses when
    it is passed none, so each reader (model_insights, expected_source) gets them without a new
    input."""
    global SHARED, SHARED_SPREAD
    SHARED, SHARED_SPREAD = source, spread


def gather(
    db,
    account,
    device,
    models,
    evidence,
    until,
    pricing=None,
    view=None,
    horizon=HOUR,
    shared=None,
    spread=None,
):
    """{model: estimate or None} for these solo models at the settled time `until`.

    db        a read view of the history (warm minutes come in `evidence`; the network file and
              this Mac's credit tokens are read here)
    evidence  model_insights.warm_evidence's {model: {'minutes': [...]}}
    pricing   Darkbloom's /v1/pricing as this app fetched it; without it only the own tier
    view      network_view's GET /api/network/view (this Mac's class); without it no class tier
    shared    shared_pay's (model) -> {hour: (paid USD per loaded hour, Macs, loaded hours)} for
              this Mac's type (default: use_shared's); without it the class tier is list-priced
    spread    shared_pay's (model) -> (low, high), x/÷ or None around the shared figure (default: use_shared's);
              without one the shared figure's range is the fixed SPREAD['class']
    """
    shared = shared or SHARED
    spread = spread or SHARED_SPREAD
    feed = read_feed(db, max(EPOCH, until - FACTOR_SECONDS - FEED_AGE))
    ids = list(feed)
    prompts = network_prompt(feed)
    credits = own_tokens(db, account, device, max(EPOCH, until - LONG_SECONDS), until)
    parts, pairs = {}, {'shared': [], 'class': [], 'network': []}
    for model in models:
        minutes = (evidence.get(model) or {}).get('minutes') or []
        own = hourly(minutes, max(EPOCH, until - FACTOR_SECONDS), until)
        price = price_of(pricing, model, ids) if pricing else None
        fid = feed_id(model, ids) if price else None
        value = worth(feed.get(fid) or {}, price) if fid else {}
        paid, prompt, output = credits.get(model) or (0.0, 0, 0)
        share = realize(paid, (prompt * price[0] + output * price[1]) / 1e12 if price else 0)
        cls = class_hours(view, model) if value else {}
        try:
            paid_by = {h: v for h, v in (shared(model) if shared else {}).items() if finite(v[0])}
        except Exception:
            paid_by = {}
        try:
            k = spread(model) if spread else None
        except Exception:
            k = None
        refs = {
            'shared': {h: v[0] for h, v in paid_by.items()},
            'class': {
                h: cls[h][0] * value[h][0] * size(cls, [h], value[h][2]) * share
                for h in cls
                if h in value
            },
            'network': {h: v[3] * share for h, v in value.items() if v[3] is not None},
        }
        mine = {}
        for tier, ref in refs.items():
            mine[tier] = [
                (u, ref[h] * w, w) for h, (u, w) in own.items() if h in ref and w >= FACTOR_MIN_WARM
            ]
            pairs[tier] += mine[tier]
        parts[model] = (minutes, price, value, share, cls, mine, paid_by, k)
    out = {}
    for model, (minutes, price, value, share, cls, mine, paid_by, k) in parts.items():
        result = own_tier(minutes, until, horizon, RATE_HOURS)
        fields = {}
        if result is not None and paid_by:
            fields = mix_shared(result, minutes, paid_by, mine, pairs, until)
        if result is None:
            result, fields = rate_tiers(value, share, cls, mine, pairs, until, horizon, paid_by, k)
        if result is not None:
            result['flags'] = flags(model, value, prompts, cls, until)
            note(model, result, price, share, fields)
        out[model] = result
    return out


def mix_shared(result, minutes, paid_by, mine, pairs, until):
    """Blends the shared figure x this Mac's factor into an own estimate above zero in place
    (own_weight's weight; the band keeps its multipliers) and returns the estimate.input fields: {}
    when there is no fresh shared figure, or when the figure is the running model's last hour (it
    is what this Mac is paid now; blended, the next-hour miss went x1.63 -> x1.91, 1,564 h)."""
    if result['basis'].get('lastHour') is not None:
        return {}
    group = shared_figure(paid_by, until)[0]
    own = result['usdPerHour']
    if not group or group <= 0 or own <= 0:
        return {}
    f, _ = shared_factor(mine, pairs, 'shared')
    w, n = own_weight(minutes, paid_by, f, until)
    usd = math.exp(w * math.log(own) + (1 - w) * math.log(group * f))
    for key in ('low', 'high', 'mid', 'middleLow', 'middleHigh'):
        if key in result:
            result[key] *= usd / own
    result['usdPerHour'] = usd
    result['basis'].update(
        ownUsdPerHour=own, sharedUsdPerHour=group * f, ownWeight=round(w, 3), weightHours=n
    )
    return {'shared': round((1 - w) * 100), 'inputs': shared_inputs(paid_by, until, round((1 - w) * 100), f)}


def shared_band(spread):
    """(band for estimate or None, basis fields) from the shared file's measure around its figure:
    a (low, high) range of 3-hour stretches (Andrew, Nov 2: not the same width above and below, and
    the stretch the screens' band holds), else an x/÷ of one hour, else none (the fixed width)."""
    if (
        isinstance(spread, (tuple, list))
        and len(spread) == 2
        and all(finite(v) for v in spread)
        and 0 < spread[0] <= 1 <= spread[1]
        and spread[1] > spread[0]
    ):
        low, high = float(spread[0]), float(spread[1])
        # `spread` stays for readers that only know the x/÷: the range's geometric half-width.
        return (low, high, 0), {
            'spread': round(math.sqrt(high / low), 2), 'range': [low, high], 'bandHours': RATE_HOURS,
        }  # fmt: skip
    if finite(spread) and spread > 1:
        return (1 / spread, spread, 0), {'spread': spread}
    return None, {}


def rate_tiers(value, share, cls, mine, pairs, until, horizon, paid_by=None, spread=None):
    """(class or network estimate or None, estimate.input fields) for a model without an own tier:
    the shared paid class figure (shared_figure) when its newest hour ends within SHARED_AGE (its range
    from `spread`, shared_band's, when the shared file measured one for this Mac's chip), else the
    list-priced class or network figure from the model's file hours. This Mac's factor is its own
    on the model with FACTOR_HOURS of shared warm time, else the one across all its models."""

    def factor(tier):
        return shared_factor(mine, pairs, tier)

    paid_by = paid_by or {}
    per_hour, recent = shared_figure(paid_by, until)
    if per_hour is not None:
        recent = recent[::-1]  # oldest first
        f, hours = factor('shared')
        band, extra = shared_band(spread)
        result = estimate(
            'class', per_hour * f, horizon, until - recent[0], recent[-1] + HOUR,
            band, source='shared', **extra, usdPerLoadedHour=per_hour, macs=min(paid_by[h][1] for h in recent),
            loadedHours=round(sum(paid_by[h][2] for h in recent), 2), ownFactor=f,
            factorHours=round(hours, 2),
        )  # fmt: skip
        return result, {'inputs': shared_inputs(paid_by, until, 100, f)}
    if not value:
        return None, {}
    priced = newest(value, until, CLASS_HOURS, FEED_AGE)
    if not priced:
        return None, {}
    per_request = sum(value[h][0] for h in priced) / len(priced)
    tokens = {
        'in': sum(value[h][1] for h in priced) / len(priced),
        'out': sum(value[h][2] for h in priced) / len(priced),
    }
    rated = newest(cls, until, CLASS_HOURS, CLASS_AGE)
    if rated:
        rate = sum(cls[h][0] for h in rated) / len(rated)
        sized = size(cls, rated, tokens['out'])
        f, hours = factor('class')
        usd = rate * per_request * sized * share * f
        result = estimate(
            'class', usd, horizon, until - rated[0], rated[-1] + HOUR,
            requestsPerMacHour=rate, usdPerRequest=per_request, requestSize=sized, realize=share,
            ownFactor=f, factorHours=round(hours, 2), priceAsOf=priced[-1] + HOUR,
        )  # fmt: skip
        return result, {'rate': rate, **tokens}
    loaded = [value[h][3] for h in priced if value[h][3] is not None]
    if not loaded:
        return None, {}
    f, hours = factor('network')
    per_mac = sum(loaded) / len(loaded)
    result = estimate(
        'network', per_mac * share * f, horizon, until - priced[0], priced[-1] + HOUR,
        usdPerLoadedMac=per_mac, usdPerRequest=per_request, realize=share, ownFactor=f,
        factorHours=round(hours, 2), priceAsOf=priced[-1] + HOUR,
    )  # fmt: skip
    return result, tokens


def flags(model, value, prompts, cls, until):
    """The watchdog's flags for one model from its newest file hours, each also logged:
    'prompt'  its prompt tokens per request FLAG_RATIO or more off the network's for PROMPT_HOURS
              published hours (Qwen3.5-9B from Oct 26 19:00 UTC: 10-19k against 2.4k)
    'estgap'  this class's pay priced per request (network prompt size, the site file's way) and
              priced by the model's own tokens FLAG_RATIO or more apart for GAP_HOURS hours."""
    out = []
    hours = newest({h for h in value if prompts.get(h)}, until, PROMPT_HOURS, FEED_AGE)
    ratio = apart([value[h][1] / prompts[h] for h in hours], PROMPT_HOURS)
    if ratio is not None:
        out.append('prompt')
        bloom_events.emit_throttled(
            'flag.prompt:' + model, HOUR, 'flag.prompt',
            model=model, ratio=round(min(ratio, 10) * 100), minutes=PROMPT_HOURS * 60,
        )  # fmt: skip
    both = {h for h in cls if h in value and finite(cls[h][1]) and cls[h][1] > 0}
    hours = newest(both, until, GAP_HOURS, FEED_AGE)
    ratio = apart([cls[h][0] * value[h][0] / cls[h][1] for h in hours], GAP_HOURS)
    if ratio is not None:
        out.append('estgap')
        bloom_events.emit_throttled(
            'flag.estgap:' + model, HOUR, 'flag.estgap',
            model=model, ratio=round(min(ratio, 10) * 100), minutes=GAP_HOURS * 60,
        )  # fmt: skip
    return out


# When an estimate on this Mac last stood on the shared file (class, no request rate: the pay file's
# "used a shared figure" test), so the network counts can leave this Mac out of "other Macs".
shared_used_at = None


def note(model, result, price, share, fields):
    """One estimate.input event per model an hour: what the estimate stood on, and one
    estimate.band with the range shown around it."""
    global shared_used_at
    if result['tier'] == 'class' and 'rate' not in fields:
        shared_used_at = time.time()
    bloom_events.emit_throttled(
        'estimate.input:' + model, HOUR, 'estimate.input',
        model=model, source=result['tier'], window=result['basis']['windowMinutes'],
        rate=round(fields['rate'] * 100) if 'rate' in fields else None,
        inprice=round(price[0] / 100) if price else None,
        outprice=round(price[1] / 100) if price else None,
        realize=round(share * 100), cents=round(result['usdPerHour'] * 10000),
        **{k: round(fields[k]) for k in ('in', 'out', 'shared') if k in fields},
    )  # fmt: skip
    bloom_events.emit_throttled(
        'estimate.band:' + model, HOUR, 'estimate.band',
        model=model, low=round(result['low'] * 10000), high=round(result['high'] * 10000),
        hours=result['basis'].get('bandHours', 1), scored=result.get('scored') or 0,
    )  # fmt: skip
    if fields.get('inputs'):
        bloom_events.emit_throttled('estimate.shared:' + model, HOUR, 'estimate.shared', model=model, **fields['inputs'])
