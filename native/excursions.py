"""Trip bookkeeping, switch costs and the evidence readings (once the evidence-armed excursions).

Since the home model went (1.66, steps 3-4 of its removal, Oct 29) this module no longer starts
trips: propose, next_arming and the ledger's kill switch are gone, and the starved-home lane with
them. What stays: the switch cost model (switch_cost_parts, failure_chance, dead_seconds) that
expected_source, recommend and switch_rules price moves with; ExcursionData's readings and
evaluate, which the model standing and pay calibration still show; end_check and early_exit,
which your switch rules' trips use; and the ledger (book) of finished trips. The history below
is how the lane worked.

Andrew's decision (Sep 27 2026): keep automatic switching, but as a manager. It holds
the home model and moves only when public network evidence shows a clearly better model
for Macs of this hardware class. No blind trials and no spike chasing, and a ledger
switches excursions off when they lose money. (Sep 29: short, strong demand spikes had their
own lane, kind 'spike'; retired Oct 6 and deleted in 58, see below. Oct 1, beta 48: the
starved-home lane, starved_excursions.py, kind 'starved-home', starts excursions through the
same bookkeeping and ledger; the pay-evidence 'faded' exit doesn't apply to it and its rows
don't count toward the kill switch: it pauses itself on its own losses. Its home counterfactual
accepts a near-zero network rate for home, counterfactual(quiet=True).)

One rule (Andrew, Tue Oct 6; BK Strategy Lab's backtest, work/strategy-lab-2026-10-01/
SWITCH-WINDOW-BACKTEST.md). It replaces the stack it backtested against (hourly checks, two
passing checks, a 2 h window, a 90% lower bound of the ratio > 1, ratio >= 2, a fade under
1.1x): that stack never fired once in 6 days on an M5 Max 64 GB, where one hour at 1.5x with
5 peers earned +$0.27/day out of sample. Rules under ~45 minutes lost money out of sample on
almost every class, so no window is ever shorter than MIN_WINDOW_MINUTES. It also retired the
demand-spike lane (both of its real trips lost money). Personal build first; users get it later.

Pieces
  ExcursionData.context  (I/O, cached per minute) numbers for the pure rules: each catalog
      model's public pay against home's at every ten-minute check of the window
      (window_evidence, from network_cells10m), this Mac's own realized home $/h, realized
      pay on an active excursion, excursions started in 24 h, the power/thermal/freshness
      gate, OpenRouter's flag on each model (serving_health) and the ledger.
  evaluate / end_check  (pure) the rules below (proposing was removed with the home model).
  Ledger + book  one row per finished trip.

The rule (every number is a module constant). A check is one public ten-minute bucket
(network_cells10m, CHECK_SECONDS): what other Macs with the model loaded earned per Mac-hour at
list price (requests x the network's prompt tokens per request x the input price + completion
tokens x the output price; idle windows count as $0), as the backtest priced it. The window is
the newest window_checks(cell) closed buckets: this class's entry in CLASS_WINDOW_MINUTES (the
exact class, else its chip: 60 for M5 Max and M5 Pro 48 GB), else WINDOW_MINUTES (120), never
under MIN_WINDOW_MINUTES (45 min reads as 5 checks, 50 min, as in the backtest). Leave home for a model when
  - at every check of the window it paid more than home (a missing check, after a restart or a
    gap in the public data, means waiting until the window is whole again);
  - its average over the window, diluted by this Mac joining (n / (n + 1), n = the Macs on it
    network-wide at the newest check), is >= RATIO_BAR (1.5) x home's average;
  - both models had >= MIN_PEERS (5) other Macs at every check: this exact class, else the same
    chip at any memory size (dedicated Macs only, as the backtest); and home's network rate over
    the window of the own home rate rests on >= MIN_BASE_REQUESTS requests with a 90% relative
    error < MAX_BASE_SPREAD (the base the cap below and the ledger's counterfactual scale by);
  - the expected 2-hour gain beats the round trip: own home $/h x (ratio x c - 1) >= switch cost
    / AMORTIZE_HOURS + TAU_USD_PER_HOUR, with the ratio capped at the model's window $/h over
    home's network $/h in the window of the own home rate (72 h; this class or its chip on both
    sides, dedicated boxes), so a momentarily quiet home cannot inflate it. c is 1 for the
    rule's peer evidence (PEER_SOURCES: Macs of this class or chip): R3's factor
    (pay_calibration.py) is fitted against the network-wide demand curve, so it carries the
    class's deficit that the peer ratio already holds, and applying it here too would ask
    ~2.6x instead of 1.5x (BK Main's review, Strategy Lab, Oct 6). It still scales any non-peer
    evidence; it never touches the public tests above;
  - and the existing safety: it is a solo catalog model the user selected, it fits memory
    (manager.admission), OpenRouter doesn't have it marked degraded (serving_health), it is not
    blocked after a failed switch (24 h) and not cooling down after an early exit (24 h) or a
    faded/failed excursion (60 min); a model with a lesson (below) has its average divided by
    the lesson's factor first. At dispatch, as for every switch: no switch during a request in
    flight or while Darkbloom updates itself, the restart budget, the 5-minute confirmation.
Come back ('faded') DWELL_SECONDS after the move once home's average over the same window is back
to >= the model's (judged on at least RETURN_MIN_SHARE of the window's checks, with any number of
peers, a check without data for the pair left out), or when the window has public data but
none for the pair any more (no public data at all, an outage, decides nothing). And at once, even
inside the dwell ('collapsed', the backtest's addendum, Oct 6 ~22:40): when the model paid under
COLLAPSE_RATIO (0.5) x home at each of the newest COLLAPSE_CHECKS (2) checks in a row, the same
checks and peers as the way back (a dead model empties within ~20 min; a 20-30-min dip inside a
long surge doesn't send it home, since getting back needs another full hour). Like a fade it
holds the model COOLDOWN_SECONDS (60 min), so it can't thrash.
Lessons: a booked excursion that paid less per clock hour than home would have
(homeCounterfactualUsdPerHour), or that ended by early exit, divides that model's future
ratios by exp(penalty), penalty = ln(counterfactual / realized) up to LESSON_MAX (early exit:
LESSON_MAX), fading linearly to nothing over LESSON_SECONDS; losses add up.
Global gates: the managerExcursions setting, the ledger kill switch, a pinned home
(never), serving home, < MAX_PER_DAY excursions in 24 h (or the policy's lower
maxSwitchesPerDay, which dispatch enforces), DWELL_SECONDS since the last switch and
Optimizer.environment_reason (AC power, thermal, fresh readings).

Switch cost, round trip (PLAN 2.3 and 6.3, plus the return leg):
  C = y_m (t_m + T + R_m)/60 + y_home (t_home + T + R_home)/60 + 2 x 1 F_epoch
      + (p_m + p_home) D_fail (y_home + F_tier)/60
with y_m the predicted $/h, t the median minutes from a switch command to the first
paid job on that model on this Mac (opt_events + opt_credits, else 5 min), T that wait's
tail in the target's demand band now (first_request.tail_seconds: this Mac's mean wait from ready
to the first paid job less its median, with >= 20 switches in the band, else 5.5 min busy / 8 min
quiet less 105 s; R6, Oct 2: was the pooled ~9.6 min, FIRST_JOB_TAIL_SECONDS, which the
starved-home lane still uses), 1 base period lost per restart
(EPOCHS_LOST, measured), ramp R 5 min for every model (measured, R6), F from the
base-reward floor for this Mac's memory, p_fail 1% for gemma, gpt-oss and 9B, 25% for a model needing > 65% of RAM with
no ready time on this Mac, else 4.7%, and D_fail 9 min (auto-restore).

Ending (manager.excursion_end), on evidence: an early exit once there is an hour of ready
data after the per-model ramp (command -> first paid job + R, >= 10 min) and even the
90% upper bound of realized pay per ready hour is below the lower bound of what home
would have paid per ready hour (own trailing home $/h x the network's home change from
the same window, with its 90% interval; x/÷ 2 without comparable network figures), and a
24 h hold; the collapse exit above ('collapsed') at once, and the way back ('faded') after
DWELL_SECONDS, each holding the model 60 min; the setting turned off or the ledger's kill
switch. MAX_MINUTES (24 h) is only a runaway cap. A target that is not
ready is the watchdog's (it restores home and settle() finishes the excursion); these
rules never fight it.

Ledger: realized pay per clock hour vs that home counterfactual per clock hour (home's
credits over its stints in the same window), less the return trip's unmeasured costs.
The kill switch turns excursions off when the one-sided 90% lower bound of the mean gain
over the last 14 days (>= KILL_MIN_COUNT excursions) is below zero, until the user
turns excursions off and on again (PLAN 6.6 and 6.9).
"""

import copy, json, logging, math, sqlite3, statistics, threading
from datetime import datetime
from model_combinations import members
from network_evidence import MIN_PROVIDERS, t90_one_sided
import demand_curves
import first_request
import pay_calibration

log = logging.getLogger('bloom.excursions')

# --- the one rule (Andrew, Oct 6: SWITCH-WINDOW-BACKTEST.md "Recommendation for Wednesday") ---
# The evidence window (Strategy Lab's Recommended hold, Thu Oct 8 rerun: 7 days, held-out Oct 4-7,
# SWITCH-WINDOW-BACKTEST.md "Thu rerun"; recheck ~Oct 13): one hour won on M5 Max (+$0.23-0.31/day)
# and tied on M5 Pro 48; it lost on held-out days on M4 Max, where two hours never lost. Every
# class not listed waits two hours.
WINDOW_MINUTES = 120
MIN_WINDOW_MINUTES = 45  # never shorter: 30 min and under lost money out of sample (backtest)
# A class's own window: the exact class ('M5 Pro|48'), else its chip at any memory ('M5 Max').
CLASS_WINDOW_MINUTES = {'M5 Max': 60, 'M5 Pro|48': 60}
RATIO_BAR = 1.5  # the model's average over the window >= 1.5 x home's (after this Mac joins)
MIN_PEERS = MIN_PROVIDERS  # 5 other Macs on each model at every check (class, else chip)
CHECK_SECONDS = 600  # one check per public ten-minute bucket (network_cells10m.BUCKET_SECONDS)
CHECK_GRACE_SECONDS = 150  # a bucket is written at the first poll after it: wait this long for it
RETURN_MIN_SHARE = 0.5  # coming back is judged on at least half of the window's checks
# The collapse exit (Strategy Lab's addendum, Oct 6 ~22:40): home at once, inside the dwell too,
# when the model paid under 0.5 x home at 2 straight checks (~20 min). >= the 60-min return alone on
# every class, no extra switches; x0.25 fired too rarely to matter.
COLLAPSE_RATIO = 0.5
COLLAPSE_CHECKS = 2
# A collapse needs at least this many other Macs on each model at each of those checks: with one
# thin peer, two idle ten-minute buckets would read as $0 and fire the exit (BK Guardian, Oct 7).
# Fewer, and the hour's way back decides.
COLLAPSE_MIN_PEERS = 3
# Both models are priced alike: list price x tokens (the network's prompt tokens per request, the
# group's own completion tokens). This Mac's own pay level enters once, through its realized home
# $/h (prediction = own home $/h x ratio). BASIS: network_evidence's pricing for home's 72 h base
# and the ledger's counterfactual (list price x the network's token mix for every model).
BASIS = 'list'
# The gain bar: the round trip over AMORTIZE_HOURS plus $0.01/h (one out-of-sample error of the
# 1-h gain on the slowest homes, calibration-2026-09-28.md). The share-of-home part (gain >= home
# $/h, i.e. ratio >= 2) is gone with the rest of the old stack (Oct 6).
TAU_USD_PER_HOUR = 0.01
AMORTIZE_HOURS = 2
HOME_TRAILING_SECONDS = 72 * 3600  # own home $/h: the last 72 h on home ...
HOME_TRAILING_MIN_SECONDS = 4 * 3600  # ... with >= 4 ready hours, else 14 days
# Home's network rate is read over the same window as the own home rate it scales.
BASE_HOURS = {'72h': HOME_TRAILING_SECONDS // 3600, '14d': 14 * 24}
MAX_BASE_SPREAD = 1.0  # a home network rate with a 90% relative error >= 100% is no base
MIN_BASE_REQUESTS = 30  # ... nor one resting on fewer requests
SPAN_GAP_SECONDS = 1800  # home's ready minutes this close form one stint (clock-hour rate)
PRIOR_SUCCESS_SECONDS = 600  # ready time on a model that counts as a prior success
# Excursion windows kept out of the home choice: all of manager.HOME_WINDOW (30 days), at
# MAX_PER_DAY a day.
HOME_WINDOW_SECONDS = 30 * 86400
MAX_WINDOWS = 90
# --- caps -----------------------------------------------------------------
MAX_PER_DAY = 3  # excursion moves started in any 24 h
DWELL_SECONDS = 1800  # minimum time on a model before leaving it (home or target)
COOLDOWN_SECONDS = 3600  # after a faded or failed excursion to the same model
EARLY_BLOCK_SECONDS = 86400  # after an early exit
# --- ending ---------------------------------------------------------------
EARLY_EXIT_SECONDS = 3600  # the earliest early exit (PLAN 6.6)
# Pay is judged only after the target's ramp: this Mac's command -> first paid job plus
# the ramp minutes below, never less than 10 min.
RAMP_FLOOR_SECONDS = 600
PAY_BLOCK_MINUTES = 20  # realized pay's error: the spread of its 20-minute block rates
# Without comparable network figures home's level while away is unknown: x/÷ 2 (gemma's 2 h
# network rate in Andrew's cell went 942 -> 206 req/h in one day).
TRAILING_SPREAD = math.log(2)
SETTLEMENT_SECONDS = 120  # credits of the last 2 min may not be recorded yet
# A runaway cap only: excursions end on evidence (the way back, early exit). Niche up-shifts on
# Andrew's Mac averaged 6.4-8.7 h (gap-1), so a 4 h clock split regimes into round trips.
MAX_MINUTES = 24 * 60
# --- switch cost (PLAN 2.3, 6.3) ------------------------------------------
# Command -> first paid job, per model, from this Mac's switches in the last 30 days (a
# model needs DEAD_MIN_SWITCHES of them); else 5 min, the fallback in code-switching-costs
# (measured medians: gemma 115 s, gpt-oss 212 s, qwen3.6 >= 732 s).
DEAD_FALLBACK_SECONDS = 300
DEAD_LOOKBACK_SECONDS = 30 * 86400
DEAD_MIN_SWITCHES = 3  # the smallest sample whose median is not an extreme value
DEAD_CACHE_SECONDS = 3600
# Ramps from Strategy Lab's R6 (work/strategy-lab-2026-10-01/out/r6.md, strategylab/r6.py on
# the strategy-lab branch): gemma earned 0.68 / 0.84 / 0.79 / 0.97 of steady pay in minutes 0-5 /
# 5-10 / 10-20 / 20-30 after a switch, ~5 steady minutes lost. After R3, niche pay right after a
# switch runs at the calibration's ~0.6 of the raw curve, so no extra ramp beyond gemma's.
RAMP_MINUTES = (('gemma', 5), ('gpt-oss', 5))  # earnings-minutes lost while warming
NICHE_RAMP_MINUTES = 5
RELIABLE = ('gemma', 'gpt-oss', '-9b')  # 1 of 117 failed
P_FAIL_RELIABLE, P_FAIL_LARGE, P_FAIL_DEFAULT = 0.01, 0.25, 0.047
LARGE_SHARE = 0.65  # of physical RAM, with no ready time on this Mac
FAIL_DARK_MINUTES = 9  # dark time of a failed load with auto-restore
# What a restart really costs (work/reliability-research-2026-09-29/own-evidence.md §1.6: 149
# successful switches Sep 6-29, from Andrew's history).
# - Base reward: the gap between the base credits either side of a switch, minus the 0.45
#   periods a Mac misses anyway at random moments with no switch, gaps over 2 h (asleep,
#   offline) left out: 0.97 periods lost per switch (a window method gives 0.80), so 1. The
#   gross gap (median 14.9 min, ~2 periods) counted those background misses too. Agreed by
#   BK Strategy Lab and BK Guardian, Oct 1.
EPOCHS_LOST = 1.0  # base-reward periods lost per `darkbloom start`
# - First job: "warm and ready" -> the first job on the new model took p50 105 s but p90 3,353 s
#   (55.9 min); 26 of 146 switches waited over 20 min. dead_seconds (this Mac's per-model median)
#   misses that tail, so each leg of the round trip also pays its expected extra wait: the slow
#   share x (p90 - p50), ~578 s (the mean capped at 1 h was 664 s against the 105 s median).
FIRST_JOB_P50_SECONDS = 105
FIRST_JOB_P90_SECONDS = 3353
FIRST_JOB_SLOW_SHARE = 26 / 146
FIRST_JOB_TAIL_SECONDS = FIRST_JOB_SLOW_SHARE * (FIRST_JOB_P90_SECONDS - FIRST_JOB_P50_SECONDS)
FLOORS = ((24, 10), (32, 12), (48, 16), (64, 18), (96, 22), (128, 26), (192, 30), (512, 40))
EPOCHS_PER_MONTH = 30 * 288
# --- ledger ---------------------------------------------------------------
LEDGER_DAYS = 14
KILL_MIN_COUNT = 3  # ended excursions before the kill switch may judge
BOOK_DELAY_SECONDS = 300  # book an excursion once its credits have settled
# End codes with no return trip home to charge to the excursion.
NO_RETURN = frozenset({'manual', 'external', 'replaced'})
MAX_ROWS = 10
CACHE_SECONDS = 60
# Oct 6: the trials of models this Mac hadn't calibrated (a looser 90% bound on sustained demand,
# once a week) went with the 90% bound they loosened; the one rule treats every model alike.
# --- lessons (per model) ------------------------------------------------------------
# One ledger row's noise sets the most a single excursion can teach: a null excursion (gemma
# against its own trailing 72 h rate on Andrew's Mac, Sep 6-28, ready-hour windows) read
# |ln(realized / counterfactual)| >= 0.73 one time in ten over 4 h (n 55; 1.1 over 2 h, n 116) and
# read as a loss 50-67% of the time, so one row is worth up to about x2 (ln 2, the ledger's own
# TRAILING_SPREAD) and a small shortfall only moves the bar a little. For scale: 57 of Andrew's 58
# legacy trips away from gemma (>= 30 ready min, Sep 8-26) paid less than gemma's trailing rate.
LESSON_SECONDS = LEDGER_DAYS * 86400
LESSON_MAX = math.log(2)
# The user, an outside change, a failed load or the kill switch ended it: nothing about the model.
LESSON_SKIP = NO_RETURN | {'off', 'changed', 'paused'}

# Excursion kinds with their own exits, ledger pause and learning: the pay-evidence 'faded' rule
# and this lane's kill switch don't apply to them ('spike', starved_excursions.KIND).
# 'manual-trial' (manager.TRIAL_KIND): a trial you started from the model picker; only its time,
# End now or a failed load end it, and as your choice it never counts toward the kill switch or
# a model's lessons. 'rule' (switch_rules.KIND, beta 52): a trip one of your switch rules started;
# like your trial it is your choice, and none of this lane's exits end it, not even the early exit
# on pay (end_check; switch_rules records and shows that one instead).
OWN_EXITS = frozenset({'spike', 'starved-home', 'manual-trial', 'rule'})
# Your own choices: never a model's lesson (lessons) nor this lane's 3 a day (started_today).
OWN_CHOICES = frozenset({'manual-trial', 'rule'})
KIND_TEXT = {
    'spike': 'Demand-spike excursion',
    'starved-home': 'Starved-home excursion',
    'manual-trial': 'Your trial',
    'rule': 'Your switch rule',
}

HOLDS = {
    'early-exit': EARLY_BLOCK_SECONDS,
    'faded': COOLDOWN_SECONDS,
    'collapsed': COOLDOWN_SECONDS,  # the collapse exit (Oct 6): no straight way back to it
    'changed': COOLDOWN_SECONDS,
    # b53: home because Macs like this one got no work on the model either (manager.drought_end)
    'class-drought': COOLDOWN_SECONDS,
}


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def rounded(v, digits=4):
    return round(v, digits) if finite(v) else None


def gemma_family(model):
    return isinstance(model, str) and 'gemma' in model.lower()


# --- pure economics ---------------------------------------------------------


def floor_usd_per_month(memory_gb):
    """Base-reward floor for this Mac's memory tier (PLAN 2.2)."""
    value = FLOORS[2][1] if not finite(memory_gb) else FLOORS[0][1]
    for gb, usd in FLOORS:
        if finite(memory_gb) and memory_gb + 0.5 >= gb:
            value = usd
    return value


def ramp_minutes(model):
    name = model.lower()
    return next((m for key, m in RAMP_MINUTES if key in name), NICHE_RAMP_MINUTES)


def dead_seconds(model, dead):
    """This Mac's median seconds from a switch command to the first paid job on `model`."""
    value = (dead or {}).get(model)
    return value if finite(value) and value >= 0 else DEAD_FALLBACK_SECONDS


def ramp_seconds(model, dead):
    """Seconds after the switch command before pay on `model` is judged."""
    return max(RAMP_FLOOR_SECONDS, dead_seconds(model, dead) + 60 * ramp_minutes(model))


def failure_chance(model, required_gb, total_gb, prior_success):
    name = model.lower()
    if any(key in name for key in RELIABLE):
        return P_FAIL_RELIABLE
    if (
        finite(required_gb)
        and finite(total_gb)
        and total_gb > 0
        and required_gb > LARGE_SHARE * total_gb
        and not prior_success
    ):
        return P_FAIL_LARGE
    return P_FAIL_DEFAULT


def tail_seconds(model, tail):
    """The expected extra wait for a first paid job on `model` beyond this Mac's median
    (dead_seconds): `tail` (model -> seconds, first_request.tails: its demand band now), else
    the pooled FIRST_JOB_TAIL_SECONDS."""
    value = (tail or {}).get(model) if isinstance(tail, dict) else None
    return value if finite(value) and value >= 0 else FIRST_JOB_TAIL_SECONDS


COST_PARTS = ('go', 'back', 'base', 'fail')  # switch_cost_parts' $ parts, summed in this order


def switch_cost_parts(
    model, predicted, home_rate, p_fail, memory_gb, home, dead=None, p_home=None, tail=None
):
    """switch_cost in its parts (Switch rules' cost breakdown, beta 52): {'go' (the way out: the
    target's $/h over goMinutes), 'back' (the way home: home's $/h over backMinutes), 'base'
    (EPOCHS_LOST base periods per restart, both legs), 'fail' (a failed load's dark minutes, either
    leg), 'goMinutes', 'backMinutes' (each leg's command -> first paid job, its tail and its
    ramp), 'floorUsdPerMonth'}. COST_PARTS sum to switch_cost exactly."""
    floor = floor_usd_per_month(memory_gb)
    p_home = P_FAIL_RELIABLE if p_home is None else p_home
    dark = FAIL_DARK_MINUTES / 60 * (home_rate + floor / 720)
    wait = lambda m: (dead_seconds(m, dead) + tail_seconds(m, tail)) / 60 + ramp_minutes(m)
    return {
        'go': predicted * wait(model) / 60,
        'back': home_rate * wait(home) / 60,
        'base': 2 * EPOCHS_LOST * floor / EPOCHS_PER_MONTH,
        'fail': (p_fail + p_home) * dark,
        'goMinutes': wait(model),
        'backMinutes': wait(home),
        'floorUsdPerMonth': floor,
    }


def switch_cost(
    model, predicted, home_rate, p_fail, memory_gb, home, dead=None, p_home=None, tail=None
):
    """Round-trip cost in $ of an excursion to `model` and back to `home` (PLAN 6.3 plus the
    return leg): each leg loses its target's $/h over this Mac's command -> first paid job,
    the expected tail of that wait (tail_seconds: per model and demand band from `tail`, else
    FIRST_JOB_TAIL_SECONDS) and the target's ramp, plus EPOCHS_LOST base periods, and a
    failure's dark minutes. The sum of switch_cost_parts (the same sum, in the same order)."""
    parts = switch_cost_parts(
        model, predicted, home_rate, p_fail, memory_gb, home, dead, p_home, tail
    )
    return sum(parts[k] for k in COST_PARTS)


def required_gain(home_rate, cost):
    """The expected gain per hour a move needs: its round trip over AMORTIZE_HOURS plus
    TAU_USD_PER_HOUR (Oct 6: no longer also home's own $/h; `home_rate` is unused)."""
    return cost / AMORTIZE_HOURS + TAU_USD_PER_HOUR


def usable(point):
    """A network $/h point ({'usdPerHour', 'spread', 'requests'?}) firm enough to scale by."""
    p = point if isinstance(point, dict) else {}
    requests = p.get('requests')
    return bool(
        finite(p.get('usdPerHour'))
        and p['usdPerHour'] > 0
        and finite(p.get('spread'))
        and 0 <= p['spread'] < MAX_BASE_SPREAD
        and (requests is None or (finite(requests) and requests >= MIN_BASE_REQUESTS))
    )


def counterfactual(trailing, before, during, quiet=False):
    """What home would have paid per hour: this Mac's trailing home $/h x the network's home
    $/h change from `before` (home's network rate over the window of the trailing rate) to
    `during`, with a 90% interval from both windows' sampling error ({'usdPerHour', 'spread',
    'source', 'dedicated'}). No clamp: Saturday night to Sunday morning moved dedicated gemma
    5.3x in Andrew's cell (gap-2). Without comparable, usable network figures it is the
    trailing rate, x/÷ exp(TRAILING_SPREAD).
    quiet: a starved-home trip (starved_excursions) left a home its class peers got no work on,
    so a `during` rate near or at $0 on few requests is the evidence, not a missing one: any
    finite `during` >= 0 at the same level counts (its spread when known)."""
    if not finite(trailing):
        return None
    b, d = before or {}, during or {}
    level = (b.get('source'), b.get('dedicated'))
    seen = usable(d) or (
        quiet
        and finite(d.get('usdPerHour'))
        and d['usdPerHour'] >= 0
        and d.get('source') not in (None, 'none')
    )
    if not (
        usable(b)
        and seen
        and (level[0] is None or level == (d.get('source'), d.get('dedicated')))
    ):
        return {
            'usdPerHour': trailing,
            'low': trailing * math.exp(-TRAILING_SPREAD),
            'high': trailing * math.exp(TRAILING_SPREAD),
            'basis': 'trailing',
        }
    value = trailing * d['usdPerHour'] / b['usdPerHour']
    spread = math.hypot(
        *(e['spread'] if finite(e.get('spread')) and e['spread'] >= 0 else 0.0 for e in (b, d))
    )
    return {
        'usdPerHour': value,
        'low': value * math.exp(-spread),
        'high': value * math.exp(spread),
        'basis': 'network-scaled',
    }


def network_point(e):
    """The fields counterfactual() needs from a network_evidence estimate."""
    e = e if isinstance(e, dict) else {}
    return {
        'usdPerHour': e.get('usd_per_h'),
        'spread': e.get('req_spread'),
        'source': e.get('source'),
        'dedicated': e.get('dedicated_only'),
        'requests': e.get('requests'),
    }


# Peer evidence (window_evidence's levels) and the home bases (network_evidence's levels) that
# describe the same Macs closely enough to cap one by the other: this class, else its chip.
PEER_SOURCES = ('cell', 'chip')
BASE_SOURCES = ('cell', 'neighbour')


def predicted_ratio(c, network):
    """The candidate's ratio to home after this Mac joins (its window average x `joining`),
    capped at its window $/h (joined) over home's network $/h in the window of the own home
    rate, when that base is usable and both sides read this class or its chip on dedicated boxes
    (network_evidence never says 'chip': its same-chip level is 'neighbour'): a quiet hour at
    home inflates the ratio. None (or inf) when it can't be priced."""
    ratio = c.get('ratio')
    joining = c.get('joining') if finite(c.get('joining')) else 1.0
    ratio = ratio * joining if isinstance(ratio, (int, float)) and not isinstance(ratio, bool) else None
    usd, base = c.get('usdPerHour'), (network or {}).get('usdPerHour')
    if (
        ratio is not None
        and finite(usd)
        and usable(network)
        and c.get('source') in PEER_SOURCES
        and network.get('source') in BASE_SOURCES
        and c.get('dedicated') is True
        and network.get('dedicated') is True
    ):
        return min(ratio, usd * joining / base)
    return ratio


def daily_limit(rules):
    """Excursions per 24 h: MAX_PER_DAY, or the policy's lower maxSwitchesPerDay (dispatch
    enforces that one: demand_optimizer.excursion_limit)."""
    v = (rules if isinstance(rules, dict) else {}).get('maxSwitchesPerDay')
    return min(MAX_PER_DAY, v) if finite(v) else MAX_PER_DAY


def realized_high(minutes, realized):
    """One-sided 90% upper bound of realized $/ready-hour from its PAY_BLOCK_MINUTES block
    rates (Student-t), or None with fewer than two blocks."""
    k = len(minutes) // PAY_BLOCK_MINUTES
    if k < 2 or not finite(realized):
        return None
    rates = []
    for i in range(k):
        block = minutes[i * PAY_BLOCK_MINUTES : (i + 1) * PAY_BLOCK_MINUTES]
        seconds = sum(x['seconds'] for x in block)
        rates.append(sum(x['usd'] for x in block) * 3600 / seconds if seconds else 0.0)
    return realized + t90_one_sided(k - 1) * statistics.stdev(rates) / math.sqrt(k)


def lesson_penalty(r, dead=None):
    """Log-units penalty from one ledger row: ln(counterfactual / realized) when, once warm, it
    paid less per hour than home would have, up to LESSON_MAX; LESSON_MAX after an early exit
    (judged an hour after the ramp); 0 for rows the user, an outside change, a failed load or
    the kill switch ended, and for trips with less than an hour of pay after the ramp (as early
    exit waits for). The switch itself is the gain bar's cost (need), not the model's lesson,
    so realized pay counts from the ramp's end: the ramp is taken to earn nothing."""
    code = r.get('endCode')
    if code in LESSON_SKIP:
        return 0.0
    if code == 'early-exit':
        return LESSON_MAX
    real, cf = r.get('realizedUsdPerHour'), r.get('homeCounterfactualUsdPerHour')
    # Realized pay (book) and the ramp (dead time) both count from the switch command.
    start = r.get('leftAt') if finite(r.get('leftAt')) else r.get('startedAt')
    end, model = r.get('endedAt'), r.get('model')
    if not (finite(real) and finite(cf) and cf > 0 and finite(start) and finite(end)):
        return 0.0
    ramp = ramp_seconds(model, dead) if isinstance(model, str) else RAMP_FLOOR_SECONDS
    ready = end - start - ramp
    if ready < EARLY_EXIT_SECONDS:
        return 0.0
    warm = real * (end - start) / ready
    if warm >= cf:
        return 0.0
    return min(LESSON_MAX, math.log(cf / warm)) if warm > 0 else LESSON_MAX


def lessons(records, now, home=None, dead=None):
    """model -> {'factor', 'penalty', 'until', 'triedAt', 'endedAt', 'home', 'code',
    'realizedUsdPerHour', 'homeUsdPerHour'} from ledger rows (pure): each losing row's penalty
    fades linearly to 0 over LESSON_SECONDS after it ended, several add up, and the model's
    ratios are divided by factor = exp(penalty). The latest losing row describes it. With
    `home`, only rows measured against that home count (ratios are against the current home)."""
    out = {}
    for r in records or []:
        model, end = r.get('model'), r.get('endedAt')
        if not isinstance(model, str) or not finite(end) or not 0 <= now - end < LESSON_SECONDS:
            continue
        if home is not None and r.get('from') != home:
            continue
        if r.get('kind') in OWN_CHOICES:
            continue  # your trial or switch rule (your timing and choice), not an evidence call
        p = lesson_penalty(r, dead)
        if p <= 0:
            continue
        item = out.setdefault(model, {'model': model, 'penalty': 0.0, 'endedAt': -math.inf})
        item['penalty'] += p * (1 - (now - end) / LESSON_SECONDS)
        if end >= item['endedAt']:
            item.update(
                triedAt=r.get('startedAt'),
                endedAt=end,
                until=end + LESSON_SECONDS,
                home=r.get('from'),
                code=r.get('endCode'),
                realizedUsdPerHour=r.get('realizedUsdPerHour'),
                homeUsdPerHour=r.get('homeCounterfactualUsdPerHour'),
            )
    for item in out.values():
        item['factor'] = math.exp(item['penalty'])
    return out


def day(at):
    t = datetime.fromtimestamp(at)
    return '%s %d' % (t.strftime('%b'), t.day)


def lesson_text(item):
    """"qwen3.5-35b-a3b: tried Sep 28, paid less than gemma-4-26b-qat-4bit; needs stronger
    evidence until Oct 12." (the UI builds the same sentence with display names)."""
    tried = item.get('triedAt') if finite(item.get('triedAt')) else item.get('endedAt')
    return '%s: tried %s, %s %s; needs stronger evidence until %s.' % (
        item['model'],
        day(tried),
        'ended early, paying less than' if item.get('code') == 'early-exit' else 'paid less than',
        item.get('home') or 'the home model',
        day(item['until']),
    )


# --- the window (pure) ------------------------------------------------------


def window_minutes(cell):
    """This class's evidence window in minutes: its CLASS_WINDOW_MINUTES entry (the class,
    else its chip), else WINDOW_MINUTES, never under MIN_WINDOW_MINUTES."""
    value = WINDOW_MINUTES
    if isinstance(cell, str):
        value = CLASS_WINDOW_MINUTES.get(cell, CLASS_WINDOW_MINUTES.get(chip_of(cell), WINDOW_MINUTES))
    return max(MIN_WINDOW_MINUTES, value if finite(value) else WINDOW_MINUTES)


def window_checks(cell):
    """Ten-minute checks in this class's window (45 min -> 5, as the backtest rounded up)."""
    return math.ceil(window_minutes(cell) * 60 / CHECK_SECONDS)


def chip_of(cell):
    """'M5 Pro|48' -> 'M5 Pro'."""
    return cell.rpartition('|')[0] if isinstance(cell, str) and '|' in cell else None


def public_checks(data, cell):
    """network_cells10m.rows() output -> {bucket at: {'seconds', 'ppr' (the network's prompt
    tokens per request, or None), 'prices' ({model: (input, output)} micro-$ per million
    tokens), 'cell' / 'chip' ({model: [Macs, requests, completion tokens]}: dedicated Macs with
    the model loaded at every poll, in this exact class / the same chip at any memory) and
    'all' ({model: Macs}: the same network-wide)}, for buckets with a counter window only.
    B33 leaves this Mac out, so these are the OTHER Macs."""
    if not isinstance(data, dict) or not isinstance(cell, str):
        return {}
    bf = {f: i for i, f in enumerate(data.get('bucketFields') or ())}
    mf = {f: i for i, f in enumerate(data.get('modelFields') or ())}
    cf = {f: i for i, f in enumerate(data.get('cellFields') or ())}
    need = (('at', 'seconds', 'requests', 'prompt_tokens'), ('at', 'model', 'input_price', 'output_price'),
            ('at', 'cell', 'model', 'dedicated', 'macs', 'requests', 'tokens'))  # fmt: skip
    if any(k not in f for keys, f in zip(need, (bf, mf, cf)) for k in keys):
        return {}
    out = {}
    for b in data.get('buckets') or ():
        at, seconds = b[bf['at']], b[bf['seconds']]
        if not finite(at) or not finite(seconds) or seconds <= 0:
            continue
        req, pt = b[bf['requests']], b[bf['prompt_tokens']]
        out[at] = {
            'seconds': seconds,
            'ppr': pt / req if finite(req) and finite(pt) and req > 0 and pt >= 0 else None,
            'prices': {},
            'cell': {},
            'chip': {},
            'all': {},
        }
    for r in data.get('models') or ():
        b = out.get(r[mf['at']])
        price = (r[mf['input_price']], r[mf['output_price']])
        if b is not None and isinstance(r[mf['model']], str) and all(finite(p) and p >= 0 for p in price):
            b['prices'][r[mf['model']]] = price
    chip = chip_of(cell)
    for r in data.get('cells') or ():
        b = out.get(r[cf['at']])
        model, macs = r[cf['model']], r[cf['macs']]
        if b is None or r[cf['dedicated']] != 1 or not isinstance(model, str):
            continue
        if not finite(macs) or macs <= 0:
            continue
        req, tok = r[cf['requests']], r[cf['tokens']]
        if not (finite(req) and finite(tok) and req >= 0 and tok >= 0):
            continue
        b['all'][model] = b['all'].get(model, 0) + macs
        levels = (('cell', r[cf['cell']] == cell), ('chip', chip is not None and chip_of(r[cf['cell']]) == chip))
        for level, member in levels:
            if member:
                g = b[level].setdefault(model, [0, 0, 0])
                g[0] += macs
                g[1] += req
                g[2] += tok
    return out


def check_slots(series, now, count):
    """The `count` newest ten-minute buckets that have closed by `now`, oldest first. A bucket is
    written at the first poll after it, so within CHECK_GRACE_SECONDS of its end it may not be
    there yet: the window then ends one bucket earlier."""
    end = int(now // CHECK_SECONDS) * CHECK_SECONDS
    newest = end - CHECK_SECONDS
    if newest not in (series or {}) and now - end < CHECK_GRACE_SECONDS:
        newest -= CHECK_SECONDS
    return [newest - i * CHECK_SECONDS for i in range(count - 1, -1, -1)]


def level_pay(bucket, level, model, price, ppr):
    """(Macs, $ per Mac-hour at list price or None when it can't be priced) of `model` at
    `level` in one bucket. Idle windows count as $0."""
    g = bucket[level].get(model)
    if not g:
        return 0, None
    macs, req, tok = g
    if req == 0 and tok == 0:
        return macs, 0.0
    if price is None or ppr is None:
        return macs, None
    usd = (req * ppr * price[0] + tok * price[1]) / 1e12
    return macs, usd * 3600 / (macs * bucket['seconds'])


def window_evidence(series, model, home, cell, now, count=None, peers=MIN_PEERS, strict=True):
    """Pure: `model` against `home` at every ten-minute check of the window (public_checks
    `series`), at the first level (this class, else the same chip at any memory) where both had
    >= `peers` Macs at every check present (`strict`, the move). Not strict (the way back): a
    check without them, or that can't be priced, is left out like a missing one, and the level
    with the most usable checks is read (the class on a tie), so one empty bucket can't send a
    trip home. {'source' ('cell' | 'chip' | 'none'), 'dedicated',
    'needed' (checks in the window), 'checks' (present ones, oldest first: {at, usdPerHour,
    homeUsdPerHour, macs, homeMacs}), 'complete', 'usdPerHour' / 'homeUsdPerHour' (window means),
    'ratio' (their ratio; inf when home paid $0 and it didn't), 'latestRatio', 'ahead' (checks
    where it paid more), 'streak' (the newest checks in a row where it did), 'since' (the start
    of that streak), 'lastCheckAt' (the end of the newest check), 'everyCheck' (complete and
    ahead at all), 'joining' (n / (n + 1), n its Macs network-wide at the newest check),
    'providers' (the fewest Macs on either at a check), 'present' (the window's buckets with any
    public data at all, whatever the pair)}."""
    count = count or window_checks(cell)
    out = {
        'source': 'none',
        'dedicated': True,
        'needed': count,
        'checks': [],
        'complete': False,
        'usdPerHour': None,
        'homeUsdPerHour': None,
        'ratio': None,
        'latestRatio': None,
        'ahead': 0,
        'streak': 0,
        'since': None,
        'lastCheckAt': None,
        'everyCheck': False,
        'joining': None,
        'providers': 0,
        'present': 0,
    }
    series = series if isinstance(series, dict) else {}
    present = [at for at in check_slots(series, now, count) if at in series]
    out['present'] = len(present)
    if not present or not model or not home:
        return out
    known = {m: next((series[at]['prices'][m] for at in reversed(sorted(series)) if m in series[at]['prices']), None)
             for m in (model, home)}  # fmt: skip
    pprs = [series[at]['ppr'] for at in present if series[at]['ppr'] is not None]
    ppr_default = statistics.median(pprs) if pprs else None
    found = []
    for level in ('cell', 'chip'):
        rows = []
        for at in present:
            b = series[at]
            ppr = b['ppr'] if b['ppr'] is not None else ppr_default
            price = lambda m: b['prices'].get(m) or known[m]
            n, usd = level_pay(b, level, model, price(model), ppr)
            hn, hu = level_pay(b, level, home, price(home), ppr)
            if n < peers or hn < peers or usd is None or hu is None:
                if strict:
                    rows = None
                    break
                continue
            rows.append(
                {'at': at, 'usdPerHour': usd, 'homeUsdPerHour': hu, 'macs': n, 'homeMacs': hn,
                 'network': b['all'].get(model, n)}  # fmt: skip
            )
        if rows:
            found.append((level, rows))
            if strict:
                break
    if not found:
        return out
    level, rows = max(found, key=lambda f: len(f[1]))  # the class first on a tie
    out['source'] = level

    def ratio(a, b):
        return a / b if b > 0 else math.inf if a > 0 else None

    tu = sum(r['usdPerHour'] for r in rows) / len(rows)
    hu = sum(r['homeUsdPerHour'] for r in rows) / len(rows)
    # Paid more: strictly, past float noise (the same pay summed over different Mac counts).
    ahead = [r['usdPerHour'] > r['homeUsdPerHour'] * (1 + 1e-9) for r in rows]
    streak = 0
    for i in range(len(rows) - 1, -1, -1):
        # A streak runs through consecutive checks only: a missing bucket breaks it.
        if not ahead[i] or (i < len(rows) - 1 and rows[i + 1]['at'] - rows[i]['at'] != CHECK_SECONDS):
            break
        streak += 1
    n = rows[-1]['network']
    out.update(
        checks=[{k: r[k] for k in ('at', 'usdPerHour', 'homeUsdPerHour', 'macs', 'homeMacs')} for r in rows],
        complete=len(rows) == count,
        usdPerHour=tu,
        homeUsdPerHour=hu,
        ratio=ratio(tu, hu),
        latestRatio=ratio(rows[-1]['usdPerHour'], rows[-1]['homeUsdPerHour']),
        ahead=sum(ahead),
        streak=streak,
        since=rows[len(rows) - streak]['at'] if streak else None,
        lastCheckAt=rows[-1]['at'] + CHECK_SECONDS,
        everyCheck=len(rows) == count and all(ahead),
        joining=n / (n + 1),
        providers=min(min(r['macs'], r['homeMacs']) for r in rows),
    )
    return out


# --- pure state helpers ---------------------------------------------------


def peer_reading(series, model, home, cell, now):
    """Pure: what other Macs like this one earn on `model` and on `home` now, however few of them:
    window_evidence at one Mac and without the every-check rule, so the standing can say "4 Macs
    like yours" where the rule (MIN_PEERS at every check) says no evidence. {'usdPerHour',
    'macs', 'homeUsdPerHour', 'homeMacs'}, each None without data. Display only."""
    w = window_evidence(series, model, home, cell, now, peers=1, strict=False)
    last = w['checks'][-1] if w['checks'] else None
    return {
        'usdPerHour': w['usdPerHour'],
        'macs': last['macs'] if last else None,
        'homeUsdPerHour': w['homeUsdPerHour'],
        'homeMacs': last['homeMacs'] if last else None,
    }


OWN_SECONDS = 7 * 86400
OWN_MIN_SECONDS = 3600


def own_rates(earned, now):
    """Pure: this Mac's own realized $ per ready hour on each solo model over the last 7 days
    (>= 1 ready hour): {model: {'usdPerHour', 'hours'}}. Paid jobs only, base rewards excluded."""
    out = {}
    for model, e in (earned or {}).items():
        if len(members(model)) != 1:
            continue
        minutes = [x for x in (e or {}).get('minutes', []) if x.get('at', 0) >= now - OWN_SECONDS]
        seconds = sum(x['seconds'] for x in minutes)
        if seconds >= OWN_MIN_SECONDS:
            out[model] = {
                'usdPerHour': rounded(sum(x['usd'] for x in minutes) * 3600 / seconds),
                'hours': rounded(seconds / 3600, 1),
            }
    return out


def paused(m, now):
    """The ledger's kill switch. It never lifts by itself: only turning excursions off and
    on again does (policy_saved). `now` is unused."""
    off = (m or {}).get('excursionsOff')
    return off if isinstance(off, dict) else None


def holds(m, now):
    """model -> {'until', 'code'} for models cooling down after an excursion ended badly."""
    return {
        k: v
        for k, v in ((m or {}).get('excursionHolds') or {}).items()
        if isinstance(v, dict) and finite(v.get('until')) and v['until'] > now
    }


def enabled(rules):
    return (rules if isinstance(rules, dict) else {}).get('managerExcursions', 1) == 1


def finished(m, excursion, record, now):
    """Bookkeeping when an excursion ends (caller holds the optimizer lock): hold the model
    after an early exit or a faded/failed run, and queue the record for the ledger."""
    model, code = record.get('target'), record.get('endCode')
    kept = holds(m, now)
    if model and code in HOLDS:
        kept[model] = {'until': now + HOLDS[code], 'code': code}
    if kept:
        m['excursionHolds'] = kept
    else:
        m.pop('excursionHolds', None)
    evidence = excursion.get('evidence') if isinstance(excursion.get('evidence'), dict) else {}
    entry = {
        k: record.get(k)
        for k in (
            'target',
            'from',
            'startedAt',
            'leftAt',
            'endingAt',  # told to go home (the deleted spike lane's learning: the end of its warm time)
            'endedAt',
            'predictedUsdPerHour',
            'endCode',
            'endReason',
            'kind',
        )
    }
    entry.update(
        {
            k: evidence.get(k)
            for k in (
                'homeUsdPerHour',
                'homeWallUsdPerHour',
                'homeNetworkUsdPerHour',
                'homeNetworkSpread',
                'homeNetworkSource',
                'homeNetworkDedicated',
                'homeNetworkRequests',
                'memoryGB',
                'trial',
            )
        }
    )
    if finite(entry.get('startedAt')) and finite(entry.get('endedAt')):
        m['unbooked'] = (m.get('unbooked') or [])[-9:] + [entry]
        if entry.get('kind') == 'manual-trial':
            # Your trial's paid jobs count in this Mac's own history once it is over (BK Main,
            # Oct 2: gathering that data is the point of a trial): no window keeps them out of
            # the home choice (manager.home_rates). While it runs, windows() keeps it out, so
            # the home can't flip to the model mid-trial.
            return
        start = entry['leftAt'] if finite(entry.get('leftAt')) else entry['startedAt']
        kept = [w for w in windows(m, now) if finite(w[2]) and w[2] > now - HOME_WINDOW_SECONDS]
        m['excursionWindows'] = kept[-(MAX_WINDOWS - 1) :] + [[model, start, entry['endedAt']]]


def windows(m, now):
    """[model, start, end] of recent excursions, the active one open-ended. Pay earned on an
    excursion reflects a passing regime, so it never counts toward choosing the home. Your
    finished trials ('manual-trial') have no window (finished): their pay counts like any
    other time on that model; a running one is kept out until it ends."""
    out = [
        list(w)
        for w in (m or {}).get('excursionWindows') or []
        if isinstance(w, (list, tuple)) and len(w) == 3 and finite(w[1]) and finite(w[2])
    ]
    active = (m or {}).get('excursion') or {}
    start = active.get('leftAt') if finite(active.get('leftAt')) else active.get('startedAt')
    if active.get('target') and finite(start):
        out.append([active['target'], start, math.inf])
    return out


# --- pure rules ---------------------------------------------------------------


# Why a model can't be a target yet, in the plain words the evidence table shows.
WHY_UNDER_BAR = 'under %g× what runs' % RATIO_BAR
WHY_NOT_EVERY = 'not ahead at every check'
WHY_INCOMPLETE = 'not enough checks yet'
WHY_DEGRADED = 'OpenRouter marks it degraded'
WAITING = frozenset({WHY_NOT_EVERY, WHY_INCOMPLETE})  # what a model that is building waits for


def evaluate(state, context, now):
    """Per-model eligibility for an excursion from this context, or None without evidence data.

    Returns {'gate', 'environment', 'rows', 'byModel', 'passing', 'predicted', 'needed',
    'windowMinutes'}: `passing` lists the models that pass every per-model check (best gain
    first) whatever the global gate; a row is `eligible` only when it passes and no gate
    applies; `building` marks a model that clears the bar and the gain and waits only for the
    rest of the window."""
    x = context.get('excursions') if isinstance(context, dict) else None
    if not isinstance(x, dict):
        return None
    from manager import admission, pinned  # manager imports this module

    m = state.get('manager') or {}
    rules = context.get('rules') or {}
    home = context.get('home') or {}
    name = home.get('model')
    rate = x.get('homeUsdPerHour') if finite(x.get('homeUsdPerHour')) else None
    rows = context.get('rows') or {}
    chosen = any(r.get('selected') for r in rows.values())
    blocked = context.get('blocked') or {}
    cooling = holds(m, now)
    total = x.get('memoryGB')
    dead = x.get('deadSeconds') or {}
    # R6 (Oct 2): each leg's first-job tail in its model's demand band now (first_request).
    tail = x.get('firstJobTailSeconds') or {}
    p_home = failure_chance(name, None, total, True) if name else P_FAIL_RELIABLE
    network = x.get('homeNetwork') or {}
    taught = x.get('lessons') or {}
    # R3: what this Mac really earned on each model against what the network-wide demand curve
    # predicted for it, out of sample (pay_calibration). Not for the rule's peer evidence (Macs of
    # this class or chip already carry the class's level: PEER_SOURCES, Oct 6 review); any other
    # source's expected $/h and switch cost are scaled by it. The public tests (every check, the
    # bar) read the network as it is.
    calibration = x.get('calibration')
    needed = window_checks(x.get('cell'))
    gate = None
    if not enabled(rules):
        gate = 'off'
    elif paused(m, now):
        gate = 'paused'
    elif not name:
        gate = 'no home'
    elif pinned(home):
        gate = 'pinned'
    elif context.get('current') != name:
        gate = 'away'
    elif (x.get('today') or 0) >= daily_limit(rules) or (
        # Your switch rules' trips count toward maxSwitchesPerDay, never this lane's 3 a day
        # (todayAll: every excursion start; the same as today without switch rules).
        finite(rules.get('maxSwitchesPerDay'))
        and (x.get('todayAll') or 0) >= rules['maxSwitchesPerDay']
    ):
        gate = 'daily limit'
    elif finite(x.get('lastSwitchAt')) and now - x['lastSwitchAt'] < DWELL_SECONDS:
        gate = 'dwell'
    elif x.get('environment'):
        gate = 'environment'
    out, passing, predictions = [], [], {}
    for c in x.get('candidates') or []:
        model = c.get('model')
        if not isinstance(model, str) or model == name:
            continue
        row = rows.get(model) or {}
        ratio = c.get('ratio')
        mult = predicted_ratio(c, network)
        lesson = taught.get(model) or {}
        factor = lesson['factor'] if finite(lesson.get('factor')) and lesson['factor'] > 1 else 1.0
        k = 1.0 if c.get('source') in PEER_SOURCES else pay_calibration.factor(calibration, model)
        checks = c.get('checks') or []
        r = {
            'model': model,
            'usdPerHour': rounded(rate * mult * k) if rate is not None and finite(mult) else None,
            'ratio': rounded(ratio, 3),
            'latestRatio': rounded(c.get('latestRatio'), 3),
            'providers': c.get('providers') or 0,
            'source': c.get('source') or 'none',
            'dedicated': c.get('dedicated'),
            # What other Macs like this one earn on it now (list price, newest window, however few
            # of them), for the model-by-model standing; the rule's own tests are above.
            'peerUsdPerHour': rounded(c.get('peerUsdPerHour')),
            'peerMacs': c.get('peerMacs'),
            'checks': len(checks),
            'needed': c.get('needed') or needed,
            'ahead': c.get('ahead') or 0,
            'streak': c.get('streak') or 0,
            'joining': rounded(c.get('joining'), 3),
            'lessonFactor': rounded(factor, 3) if factor > 1 else None,
            'calibration': rounded(k, 3),
            'building': False,
            'eligible': False,
            'why': None,
        }
        why = None
        if len(members(model)) != 1:
            why = 'gemma pair' if any(gemma_family(p) for p in members(model)) else 'pair'
        elif not row.get('available'):
            why = 'not available'
        elif chosen and not row.get('selected'):
            why = 'not selected'
        elif admission(row, {'memoryHeadroomGB': 1, **rules}):
            why = 'memory'
        elif blocked.get(model):
            why = 'blocked'
        elif model in cooling:
            why = 'cooling down'
        elif c.get('openRouter') == 'unhealthy':
            why = WHY_DEGRADED  # serving_health: OpenRouter steers its requests elsewhere now
        elif (
            r['source'] == 'none'
            or not checks
            or (r['providers'] or 0) < MIN_PEERS
            or not usable(network)  # no firm base for home's network rate (the cap, the ledger)
        ):
            why = 'no evidence'
        elif rate is None or rate <= 0:
            why = 'no home rate'
        elif not finite(mult) or not finite(c.get('joining')):
            why = 'no evidence'  # home paid $0 with no base to price the move by
        else:
            budget = row.get('loadBudget') or {}
            required = budget.get('requiredGB') if finite(budget.get('requiredGB')) else row.get('memoryGB')
            p = failure_chance(model, required, total, c.get('priorSuccess'))
            joined = ratio * c['joining'] if ratio is not None else None

            def judge(f):
                """(why, predicted, cost, need) with the model's average divided by f."""
                predicted = rate * mult * k / f
                cost = switch_cost(model, predicted, rate, p, total, name, dead, p_home, tail)
                need = required_gain(rate, cost)
                if joined is None or joined / f < RATIO_BAR:
                    return WHY_UNDER_BAR, predicted, cost, need
                if predicted - rate < need:
                    return 'gain too small', predicted, cost, need
                if not c.get('complete'):
                    return WHY_INCOMPLETE, predicted, cost, need
                if not c.get('everyCheck'):
                    return WHY_NOT_EVERY, predicted, cost, need
                return None, predicted, cost, need

            why, predicted, cost, need = judge(factor)
            if why and factor > 1 and judge(1.0)[0] is None:
                why = 'paid less before'  # a lesson from its ledger row holds it back
            predictions[model] = predicted
            r.update(
                gainUsdPerHour=rounded(predicted - rate),
                needUsdPerHour=rounded(need),
                costUsd=rounded(cost),
                pFail=p,
                building=why in WAITING and r['streak'] > 0,
            )
            if r['building'] or why is None:
                r.update(since=c.get('since'), lastCheckAt=c.get('lastCheckAt'))
            if why is None:
                passing.append((predicted - rate, model))
        r['why'] = why or gate
        r['eligible'] = r['why'] is None
        out.append(r)
    passing = [model for _, model in sorted(passing, key=lambda p: (-p[0], p[1]))]
    by_model = {r['model']: r for r in out}
    ranked = [by_model[k] for k in passing] + sorted(
        (r for r in out if r['model'] not in passing),
        key=lambda r: (-(r['ratio'] if finite(r['ratio']) else -1), r['model']),
    )
    head = []
    if name:
        head = [
            {
                'model': name,
                'usdPerHour': rounded(rate),
                'ratio': 1.0,
                'latestRatio': 1.0,
                'providers': network.get('providers') or 0,
                'source': network.get('source') or 'none',
                'dedicated': network.get('dedicated'),
                'peerUsdPerHour': rounded((x.get('homePeer') or {}).get('usdPerHour')),
                'peerMacs': (x.get('homePeer') or {}).get('macs'),
                'eligible': False,
                'why': 'home',
            }
        ]
    return {
        'gate': gate,
        'environment': x.get('environment') if gate == 'environment' else None,
        'rows': (head + ranked)[:MAX_ROWS],
        'byModel': by_model,
        'passing': passing,
        'predicted': predictions,
        'needed': needed,
        'windowMinutes': window_minutes(x.get('cell')),
    }


def armed(arming):
    return bool(
        arming
        and finite(arming.get('needed'))
        and (arming.get('checks') or 0) >= arming['needed']
    )


def early_exit(excursion, now, context):
    """Pure: the early exit on pay, {'code': 'early-exit', 'reason'}, or None: an hour after the
    ramp, even the 90% upper bound of realized pay per ready hour is below the lower bound of
    what home would have paid. end_check applies it to every excursion but a switch-rule trip;
    switch_rules.end_check applies it to that one ('rule-pay')."""
    x = context.get('excursions') if isinstance(context, dict) else None
    active = x.get('active') if isinstance(x, dict) else None
    if not isinstance(active, dict) or active.get('model') != (excursion or {}).get('target'):
        return None
    started = excursion.get('startedAt')
    elapsed = now - started if finite(started) else 0
    realized, high = active.get('realizedUsdPerHour'), active.get('realizedHigh')
    low = (active.get('home') or {}).get('low')
    if (
        elapsed >= EARLY_EXIT_SECONDS
        and (active.get('readySeconds') or 0) >= EARLY_EXIT_SECONDS  # an hour after the ramp
        and finite(realized)
        and finite(high)
        and finite(low)
        and high < low
    ):
        return {
            'code': 'early-exit',
            'reason': 'it paid $%.3f/h after warming up; the model it left would likely have paid at least $%.3f/h'
            % (realized, low),
        }
    return None


def end_check(state, excursion, now, context):
    """Pure (manager.manager_excursion_end): {'code', 'reason'} to go home, else None. A trip
    your switch rule started ('rule') ends only by its own rules (switch_rules.end_check): not
    when excursions are turned off or paused (its pay exit is switch_rules.end_check's)."""
    if (excursion or {}).get('kind') == 'rule':
        return None
    rules = context.get('rules') or {}
    if not enabled(rules):
        return {'code': 'off', 'reason': 'excursions were turned off'}
    if paused(state.get('manager') or {}, now):
        return {'code': 'paused', 'reason': 'the switch record turned excursions off'}
    x = context.get('excursions')
    active = x.get('active') if isinstance(x, dict) else None
    if not isinstance(active, dict) or active.get('model') != excursion.get('target'):
        return None
    started = excursion.get('startedAt')
    elapsed = now - started if finite(started) else 0
    paid = early_exit(excursion, now, context)
    if paid:
        return paid
    if excursion.get('kind') in OWN_EXITS:
        return None  # judged by its lane's own exits (starved_excursions; the deleted spike lane's)
    if not active.get('network'):
        return None
    home = (context.get('home') or {}).get('model')
    fell = collapsed(active.get('window'), excursion.get('target'), home)
    if fell:
        return fell  # at once, inside the dwell too
    if elapsed >= DWELL_SECONDS:
        return way_back(active.get('window'), home)
    return None


def collapsed(w, target, home):
    """Pure: {'code': 'collapsed', 'reason'} when, at each of the newest COLLAPSE_CHECKS checks
    with data for the pair (in a row, ten minutes apart), the model paid under COLLAPSE_RATIO x
    home's (window_evidence with any number of peers, as the way back reads it), else None. No
    public data in the window at all (an outage) decides nothing; nor do fewer checks."""
    w = w if isinstance(w, dict) else {}
    checks = w.get('checks') or []
    if not w.get('present') or len(checks) < COLLAPSE_CHECKS:
        return None
    newest = checks[-COLLAPSE_CHECKS:]
    if any(b['at'] - a['at'] != CHECK_SECONDS for a, b in zip(newest, newest[1:])):
        return None  # a gap between them: not two straight checks
    if not all(
        finite(c.get('usdPerHour'))
        and finite(c.get('homeUsdPerHour'))
        and min(c.get('macs') or 0, c.get('homeMacs') or 0) >= COLLAPSE_MIN_PEERS
        and c['usdPerHour'] < COLLAPSE_RATIO * c['homeUsdPerHour']
        for c in newest
    ):
        return None
    return {
        'code': 'collapsed',
        'reason': '%s fell below half of what %s pays (last %d min on Macs like this one)'
        % (target or 'it', home or 'home', COLLAPSE_CHECKS * CHECK_SECONDS // 60),
    }


def way_back(w, home):
    """Pure: {'code': 'faded', 'reason'} once home's average over the window is back to at
    least the model's (window_evidence with any number of peers, on >= RETURN_MIN_SHARE of its
    checks), or when the window has public data but none for the pair; else None (staying, or
    too few checks to judge yet: after a gap in the public data the next checks decide). No
    public data in the window at all (the feed down an hour, the Mac asleep) decides nothing:
    the early exit on pay and the 24-hour cap still apply."""
    w = w if isinstance(w, dict) else {}
    checks = w.get('checks') or []
    if not checks:
        if not w.get('present'):
            return None  # an outage of the public data, not a fade
        return {'code': 'faded', 'reason': 'public evidence for it is no longer visible'}
    needed = w.get('needed') if finite(w.get('needed')) else len(checks)
    if len(checks) < math.ceil(needed * RETURN_MIN_SHARE):
        return None
    usd, base = w.get('usdPerHour'), w.get('homeUsdPerHour')
    if not (finite(usd) and finite(base)) or base * (1 + 1e-9) < usd:
        return None
    return {
        'code': 'faded',
        'reason': '%s pays as much again (last %d min on Macs like this one: $%.3f/h vs $%.3f/h)'
        % (home or 'home', len(checks) * CHECK_SECONDS // 60, base, usd),
    }


# --- views --------------------------------------------------------------------


def evidence_view(context, evaluation):
    x = context.get('excursions') if isinstance(context, dict) else None
    if not isinstance(x, dict) or not evaluation:
        return None
    return {
        'cell': x.get('cell'),
        'updatedAt': x.get('updatedAt'),
        'home': (context.get('home') or {}).get('model'),
        'homeUsdPerHour': rounded(x.get('homeUsdPerHour')),
        'homeBasis': x.get('homeBasis'),
        'gate': evaluation['gate'],
        'environment': evaluation['environment'],
        'rows': copy.deepcopy(evaluation['rows']),
        # The rule's numbers (Oct 6): the window, ten-minute checks, the bar and the peers.
        'windowMinutes': evaluation.get('windowMinutes'),
        'checks': evaluation.get('needed'),
        'checkSeconds': CHECK_SECONDS,
        'bar': RATIO_BAR,
        'minPeers': MIN_PEERS,
        'own': copy.deepcopy(x.get('own') or {}),
        # R3: rows' $/h are scaled by 'calibration'; here rho, the scored hours and when.
        'calibration': calibration_summary(x.get('calibration')),
        # Models with a lesson from the ledger, in plain words and as fields for the UI.
        'lessons': [
            {
                'model': item['model'],
                'triedAt': item.get('triedAt'),
                'endedAt': item.get('endedAt'),
                'until': item.get('until'),
                'home': item.get('home'),
                'code': item.get('code'),
                'realizedUsdPerHour': rounded(item.get('realizedUsdPerHour')),
                'homeUsdPerHour': rounded(item.get('homeUsdPerHour')),
                'factor': rounded(item.get('factor'), 3),
                'text': lesson_text(item),
            }
            for item in sorted(
                (x.get('lessons') or {}).values(), key=lambda i: (-(i.get('until') or 0), i['model'])
            )
            if finite(item.get('until'))
        ],
    }


def calibration_summary(cal):
    """The pooled side of the pay calibration (each row carries its own factor)."""
    v = pay_calibration.view(cal)
    return {k: v.get(k) for k in ('status', 'rho', 'rhoHours', 'at', 'error') if k in v} if v else None


# --- ledger ---------------------------------------------------------------------


class Ledger:
    """One row per finished excursion (a few a day at most; kept like other optimizer evidence)."""

    COLUMNS = (
        ('started_at', 'startedAt'),
        ('ended_at', 'endedAt'),
        ('model', 'model'),
        ('home', 'from'),
        ('predicted', 'predictedUsdPerHour'),
        ('realized', 'realizedUsdPerHour'),
        ('counterfactual', 'homeCounterfactualUsdPerHour'),
        ('gain', 'gainUsd'),
        ('predicted_gain', 'predictedGainUsd'),
        ('end_code', 'endCode'),
        ('end_reason', 'endReason'),
        ('counterfactual_low', 'homeCounterfactualLow'),  # its 90% interval
        ('counterfactual_high', 'homeCounterfactualHigh'),
        ('trial', 'trial'),  # a trial excursion (exploration): outside the kill switch
        ('left_at', 'leftAt'),  # the switch command: realized pay and the ramp count from here
        ('kind', 'kind'),  # 'spike': started by the demand-spike lane (deleted in 58; old rows)
        # Median public demand per warm provider (active + queued) / warm while away, for the
        # model and for home: later pay statistics can be read against load (Andrew, Sep 29).
        ('pressure', 'pressure'),
        ('home_pressure', 'homePressure'),
    )

    def __init__(self, history):
        self.h = history
        self.version = 0
        with history.lock:
            history.db.execute(
                'CREATE TABLE IF NOT EXISTS manager_excursions(account TEXT,device TEXT,'
                'started_at REAL,ended_at REAL,model TEXT,home TEXT,predicted REAL,realized REAL,'
                'counterfactual REAL,gain REAL,predicted_gain REAL,end_code TEXT,end_reason TEXT,'
                'PRIMARY KEY(account,device,started_at))'
            )
            have = {r[1] for r in history.db.execute('PRAGMA table_info(manager_excursions)')}
            for column, kind in (
                ('counterfactual_low', 'REAL'),
                ('counterfactual_high', 'REAL'),
                ('trial', 'INTEGER'),
                ('left_at', 'REAL'),
                ('kind', 'TEXT'),
                ('pressure', 'REAL'),
                ('home_pressure', 'REAL'),
            ):
                if column not in have:
                    history.db.execute(
                        'ALTER TABLE manager_excursions ADD COLUMN %s %s' % (column, kind)
                    )
            history.db.commit()

    def add(self, account, device, r):
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR REPLACE INTO manager_excursions(account,device,%s) VALUES(?,?,%s)'
                % (','.join(c for c, _ in self.COLUMNS), ','.join('?' * len(self.COLUMNS))),
                (account, device, *(r.get(k) for _, k in self.COLUMNS)),
            )
            self.h.db.commit()
            self.version += 1

    def records(self, account, device, since):
        with self.h.lock:
            rows = self.h.db.execute(
                'SELECT %s FROM manager_excursions WHERE account=? AND device=? AND ended_at>=? '
                'ORDER BY ended_at' % ','.join(c for c, _ in self.COLUMNS),
                (account, device, since),
            ).fetchall()
        return [dict(zip((k for _, k in self.COLUMNS), tuple(r))) for r in rows]

    def summary(self, account, device, now):
        rows = self.records(account, device, now - LEDGER_DAYS * 86400)
        return {
            'count': len(rows),
            'gainUsd': sum(r['gainUsd'] for r in rows if finite(r['gainUsd'])),
            'predictedUsd': sum(
                r['predictedGainUsd'] for r in rows if finite(r['predictedGainUsd'])
            ),
        }

    def pressure(self, model, start, end):
        """Median public demand per warm provider for a solo `model` in [start, end): (active +
        queued) / max(warm, 1) from the capacity feed, the latest sample per 30 s; None without
        samples."""
        if not isinstance(model, str) or len(members(model)) != 1 or not end > start:
            return None
        try:
            with self.h.lock:
                rows = self.h.db.execute(
                    'SELECT at,active,queued,warm FROM opt_network '
                    'WHERE model=? AND at>=? AND at<? ORDER BY at',
                    (model, start, end),
                ).fetchall()
        except sqlite3.Error:
            return None
        found = {}
        for at, active, queued, warm in rows:
            if all(finite(v) and v >= 0 for v in (active, queued, warm)):
                found[int(at // 30)] = (active + queued) / max(warm, 1)
        return round(statistics.median(found.values()), 4) if found else None

    def realized(self, account, device, start, end):
        """Inference credits this Mac earned in [start, end), $ (base rewards excluded)."""
        with self.h.lock:
            row = self.h.db.execute(
                """SELECT COALESCE(SUM(micro_usd),0) FROM opt_credits WHERE account=? AND at>=? AND at<?
                AND model!='base_reward' AND provider IN (SELECT provider FROM opt_identity WHERE device=?)""",
                (account, start, end, device),
            ).fetchone()
        return (row[0] or 0) / 1e6


def book(optimizer, ledger, entry, account, device):
    """Background: write one finished excursion to the ledger; returns the record or None."""
    start = entry.get('leftAt') if finite(entry.get('leftAt')) else entry.get('startedAt')
    end = entry.get('endedAt')
    if not finite(start) or not finite(end) or end <= start:
        return None
    hours = (end - start) / 3600
    usd = ledger.realized(account, device, start, end)
    trailing = entry.get('homeUsdPerHour') if finite(entry.get('homeUsdPerHour')) else None
    # Realized pay here is per clock hour (all credits in the window), so home's is too.
    wall = entry.get('homeWallUsdPerHour') if finite(entry.get('homeWallUsdPerHour')) else trailing
    home = entry.get('from')
    before = {
        'usdPerHour': entry.get('homeNetworkUsdPerHour'),
        'spread': entry.get('homeNetworkSpread'),
        'source': entry.get('homeNetworkSource'),
        'dedicated': entry.get('homeNetworkDedicated'),
        'requests': entry.get('homeNetworkRequests'),
    }
    during = None
    ne = getattr(optimizer, 'network_evidence', None)
    if ne is not None and home and finite(before['usdPerHour']) and before['usdPerHour'] > 0:
        try:
            during = network_point(
                ne.estimate(home, hours=max(1, math.ceil(hours)), now=end, basis=BASIS)
            )
        except Exception:
            log.exception('Could not read the network home rate for the excursion ledger')
    cf = counterfactual(wall, before, during, quiet=entry.get('kind') == 'starved-home') or {}
    rate = cf.get('usdPerHour')
    # Costs the credits in [start, end) do not show: base periods lost by both switches (base
    # rewards are left out on both sides) and, after a return home, home's ramp.
    back = entry.get('endCode') not in NO_RETURN
    floor = floor_usd_per_month(entry.get('memoryGB'))
    unseen = (1 + back) * EPOCHS_LOST * floor / EPOCHS_PER_MONTH
    if back and home and rate is not None:
        unseen += rate * ramp_minutes(home) / 60
    predicted = entry.get('predictedUsdPerHour')
    record = {
        'model': entry.get('target'),
        'from': home,
        'startedAt': entry.get('startedAt'),
        'endedAt': end,
        'predictedUsdPerHour': predicted if finite(predicted) else None,
        'realizedUsdPerHour': usd / hours,
        'homeCounterfactualUsdPerHour': rate,
        'homeCounterfactualLow': cf.get('low'),
        'homeCounterfactualHigh': cf.get('high'),
        'counterfactualBasis': cf.get('basis', 'trailing'),
        'unseenCostUsd': unseen,
        'gainUsd': usd - rate * hours - unseen if rate is not None else None,
        'predictedGainUsd': (predicted - trailing) * hours
        if finite(predicted) and trailing is not None
        else None,
        'endCode': entry.get('endCode'),
        'endReason': entry.get('endReason'),
        'trial': bool(entry.get('trial')),
        'leftAt': start,
        'kind': entry.get('kind'),
        'pressure': ledger.pressure(entry.get('target'), start, end),
        'homePressure': ledger.pressure(home, start, end),
    }
    ledger.add(account, device, record)
    return record


def booked_text(r):
    gain = r.get('gainUsd')
    return '%s to %s ended (%s): $%.3f/h realized vs $%s/h expected on the model it left%s.' % (
        KIND_TEXT.get(r.get('kind'), 'Excursion'),
        r['model'],
        r.get('endReason') or r.get('endCode') or 'returned',
        r['realizedUsdPerHour'],
        '%.3f' % r['homeCounterfactualUsdPerHour']
        if finite(r.get('homeCounterfactualUsdPerHour'))
        else '?',
        ', %s$%.3f against staying' % ('+' if gain >= 0 else '-', abs(gain))
        if finite(gain)
        else '',
    )


# --- data (I/O) -------------------------------------------------------------------


def excursion_starts(h, account, device, now):
    """(excursion starts in the last 24 h but your switch rules', every excursion start) from
    history `h`'s automatic moves (demand_switch_runs): the Manager's lanes share MAX_PER_DAY;
    maxSwitchesPerDay counts them all (switch_rules, decision 8, Oct 3). The same two numbers
    without switch rules."""
    try:
        with h.lock:
            rows = h.db.execute(
                'SELECT payload FROM demand_switch_runs WHERE account=? AND device=? AND at>? AND at<=?',
                (account, device, now - 86400, now),
            ).fetchall()
    except sqlite3.Error:
        return 0, 0
    lanes = total = 0
    for (payload,) in rows:
        try:
            run = json.loads(payload)
            if run.get('kind') != 'excursion':
                continue
        except (TypeError, ValueError, AttributeError):
            continue
        total += 1
        proposal = run.get('manager')
        proposal = proposal.get('proposal') if isinstance(proposal, dict) else None
        lanes += not (isinstance(proposal, dict) and proposal.get('kind') == 'rule')
    return lanes, total


class ExcursionData:
    """Builds context['excursions'] for the pure rules. Background and GET previews share it."""

    def __init__(self, optimizer):
        self.o = optimizer
        self.ledger = Ledger(optimizer.h)
        self.lock = threading.Lock()
        self.key = self.value = None
        self.value_at = None
        self.dead = (None, None, {})  # (account/device, at, model -> seconds)

    def invalidate(self):
        with self.lock:
            self.key = self.value = None

    def context(self, settings, live, raw, rows, home, current, now):
        m = settings.get('manager') or {}
        name = (home or {}).get('model')
        excursion = m.get('excursion') if (m.get('excursion') or {}).get('target') == current else None
        models = sorted(
            r['id']
            for r in rows
            if r.get('available') and len(members(r['id'])) == 1 and r['id'] != name
        )
        key = (
            live.get('account', ''),
            live.get('device', ''),
            name,
            current,
            tuple(models),
            (excursion or {}).get('startedAt'),
            settings.get('lastSwitchAt'),
            self.ledger.version,
            int(now // CACHE_SECONDS),
        )
        with self.lock:
            if self.key == key:
                return copy.deepcopy(self.value)
        value = self.build(settings, live, rows, home, current, now, models, excursion)
        with self.lock:
            self.key, self.value = key, value
        return copy.deepcopy(value)

    def build(self, settings, live, rows, home, current, now, models, excursion):
        from manager import history_rates

        o = self.o
        account, device = live.get('account', ''), live.get('device', '')
        name = (home or {}).get('model')
        ne = getattr(o, 'network_evidence', None)
        everything = sorted({r['id'] for r in rows} | ({current} if current else set()))
        earned, _ = o.demand_auto.evidence(account, device, everything, now)
        rate, basis = self.home_rate(earned, home, now, history_rates)
        wall = self.wall_rate(account, device, earned, name, basis, now)
        dead = self.dead_seconds(account, device, now)
        tail = self.first_job_tails(account, device, models + ([name] if name else []), now)
        cell = updated = None
        home_network = {}
        if ne is not None:
            try:
                cell = ne.own_cell()
                with ne.lock:
                    updated = (ne.last_window or {}).get('at')
                if name and basis in BASE_HOURS:
                    e = ne.estimate(name, cell, hours=BASE_HOURS[basis], now=now, basis=BASIS)
                    home_network = {
                        **network_point(e),
                        'providers': e.get('providers'),
                    }
            except Exception:
                log.exception('Network evidence for the home model failed')
        # The one rule's checks: the public ten-minute buckets of the window (None: unreadable).
        series = self.public_checks(cell, now)
        health = getattr(o, 'serving_health', None)
        candidates = []
        home_peer = None
        for model in models:
            c = {
                'model': model,
                'priorSuccess': ((earned.get(model) or {}).get('seconds') or 0)
                >= PRIOR_SUCCESS_SECONDS,
                'openRouter': self.open_router(health, model, now),
            }
            if name:
                c.update(window_evidence(series, model, name, cell, now))
                thin = peer_reading(series, model, name, cell, now)
                c.update(peerUsdPerHour=thin['usdPerHour'], peerMacs=thin['macs'])
                if home_peer is None and thin['homeUsdPerHour'] is not None:
                    home_peer = {'usdPerHour': thin['homeUsdPerHour'], 'macs': thin['homeMacs']}
            candidates.append(c)
        active = None
        if excursion and name:
            saved = excursion.get('evidence') if isinstance(excursion.get('evidence'), dict) else {}
            trailing = saved.get('homeUsdPerHour') if finite(saved.get('homeUsdPerHour')) else rate
            before = {
                'usdPerHour': saved.get('homeNetworkUsdPerHour'),
                'spread': saved.get('homeNetworkSpread'),
                'source': saved.get('homeNetworkSource'),
                'dedicated': saved.get('homeNetworkDedicated'),
                'requests': saved.get('homeNetworkRequests'),
            }
            active = self.active(
                ne,
                earned,
                excursion,
                current,
                name,
                cell,
                now,
                ramp_seconds(current, dead),
                trailing,
                before,
                quiet=excursion.get('kind') == 'starved-home',
                series=series,
            )
        environment = None
        if name and current == name:
            try:
                environment = o.environment_reason(live, now)
            except Exception:
                environment = 'Waiting for current readings.'
        try:
            summary = self.ledger.summary(account, device, now)
            taught = lessons(
                self.ledger.records(account, device, now - LESSON_SECONDS), now, name, dead
            )
        except sqlite3.Error:
            log.exception('Could not read the excursion ledger')
            summary, taught = {}, {}
        total = (live.get('hardware') or {}).get('memoryTotalGB')
        calibration = None
        if name and getattr(o, 'pay_calibration', None) is not None:
            try:
                calibration = o.pay_calibration.current(account, device, name, now)
            except Exception:
                log.exception('Pay calibration failed; candidates are not scaled')
        return {
            'cell': cell,
            'updatedAt': updated,
            'homeUsdPerHour': rate,
            'homeBasis': basis,
            'homeWallUsdPerHour': wall,
            'homeNetwork': home_network,
            'memoryGB': total if finite(total) else None,
            'deadSeconds': dead,
            'firstJobTailSeconds': tail,
            # This lane's 3 a day (MAX_PER_DAY) counts its own starts; maxSwitchesPerDay counts
            # every excursion start, your switch rules' too (todayAll).
            **dict(zip(('today', 'todayAll'), self.starts_today(account, device, now))),
            'lastSwitchAt': settings.get('lastSwitchAt'),
            'environment': environment,
            'candidates': candidates,
            'homePeer': home_peer,
            'own': own_rates(earned, now),
            'active': active,
            'ledger': summary,
            'lessons': taught,
            'calibration': calibration,
        }

    @staticmethod
    def home_rate(earned, home, now, history_rates):
        """Own realized home $/ready-hour: last 72 h (>= 4 h), else 14 days, else the saved home."""
        name = (home or {}).get('model')
        if not name:
            return None, None
        minutes = [
            x
            for x in (earned.get(name) or {}).get('minutes', [])
            if x.get('at', 0) >= now - HOME_TRAILING_SECONDS
        ]
        seconds = sum(x['seconds'] for x in minutes)
        if seconds >= HOME_TRAILING_MIN_SECONDS:
            return sum(x['usd'] for x in minutes) * 3600 / seconds, '72h'
        rates = history_rates(earned, now)
        if name in rates:
            return rates[name]['usdPerHour'], '14d'
        if finite(home.get('usdPerHour')):
            return home['usdPerHour'], 'saved'
        return None, None

    def wall_rate(self, account, device, earned, name, basis, now):
        """Own home $ per clock hour over its stints (ready minutes <= SPAN_GAP_SECONDS apart)
        in the window of the home rate: every credit counts, as in the ledger's realized pay
        (never less than the credits of its ready minutes, which are known)."""
        from manager import HOME_LOOKBACK

        window = {'72h': HOME_TRAILING_SECONDS, '14d': HOME_LOOKBACK}.get(basis)
        if not name or not window:
            return None
        minutes = [
            x for x in (earned.get(name) or {}).get('minutes', []) if x.get('at', 0) >= now - window
        ]
        spans = []
        for at in sorted(x['at'] for x in minutes):
            if spans and at - spans[-1][1] <= SPAN_GAP_SECONDS:
                spans[-1][1] = at + 60
            else:
                spans.append([at, at + 60])
        seconds = sum(b - a for a, b in spans)
        if seconds < HOME_TRAILING_MIN_SECONDS:
            return None
        try:
            # Credits are what was paid at the time; the minutes (earned) are on the pay since the
            # hosted file's pay epoch, so the ledger's earlier part is scaled the same way.
            e = demand_curves.pay_epoch(now)
            usd = sum(
                demand_curves.rebase_usd(
                    e, name, lambda x, y: self.ledger.realized(account, device, x, y), a, b
                )
                for a, b in spans
            )
        except sqlite3.Error:
            log.exception('Could not read home credits')
            return None
        return max(usd, sum(x['usd'] for x in minutes)) * 3600 / seconds

    def public_checks(self, cell, now):
        """public_checks over the buckets the window can use (network_cells10m, B33's table), or
        None when they can't be read (no table yet, a database error)."""
        import network_cells10m

        if not isinstance(cell, str):
            return None
        span = (window_checks(cell) + 2) * CHECK_SECONDS
        try:
            data = network_cells10m.rows(self.o.h, now - span, now + 1, max_seconds=None)
        except (sqlite3.Error, ValueError) as error:
            log.warning('Could not read the ten-minute network data: %s', error)
            return None
        return public_checks(data, cell)

    @staticmethod
    def open_router(health, model, now):
        """OpenRouter's state for `model` (serving_health: 'ok', 'unhealthy', 'unknown'), or None
        without the reader. 'unknown' never holds a move."""
        if health is None or not callable(getattr(health, 'state', None)):
            return None
        try:
            return health.state(model, now)
        except Exception:
            log.exception('OpenRouter status unavailable for %s', model)
            return None

    @staticmethod
    def active(
        ne,
        earned,
        excursion,
        current,
        home,
        cell,
        now,
        ramp,
        trailing,
        before,
        quiet=False,
        series=None,
    ):
        """Realized pay per ready hour on the target from the switch command + its ramp, with its
        90% upper bound, what home would have paid per ready hour over the same window
        (counterfactual) and the window's public pay for the way back ('window':
        window_evidence with any number of peers; 'network': the ten-minute data was read)."""
        left = excursion.get('leftAt') if finite(excursion.get('leftAt')) else None
        start = (left if left is not None else excursion.get('startedAt', now)) + ramp
        end = now - SETTLEMENT_SECONDS
        minutes = [
            x
            for x in (earned.get(current) or {}).get('minutes', [])
            if x.get('at', 0) >= start and x.get('at', 0) + 60 <= end
        ]
        wall = end - start
        ready = sum(x['seconds'] for x in minutes)
        realized = sum(x['usd'] for x in minutes) * 3600 / ready if ready >= 600 else None
        out = {
            'model': current,
            'rampSeconds': ramp,
            'realizedUsdPerHour': realized,
            'realizedHigh': realized_high(sorted(minutes, key=lambda x: x['at']), realized),
            'realizedSeconds': max(0, wall),
            'readySeconds': ready,
            'network': series is not None,
            'window': window_evidence(series, current, home, cell, now, peers=1, strict=False),
            'home': None,
        }
        during = None
        if ne is not None:
            try:
                if wall >= 600:
                    hours = max(1, math.ceil(wall / 3600))
                    during = network_point(
                        ne.estimate(home, cell, hours=hours, now=now, basis=BASIS)
                    )
            except Exception:
                log.exception('Network evidence for the active excursion failed')
        out['home'] = counterfactual(trailing, before, during, quiet)
        return out

    def dead_seconds(self, account, device, now):
        """model -> this Mac's median seconds from a switch command to the first paid job."""
        key = (account, device)
        with self.lock:
            if self.dead[0] == key and 0 <= now - self.dead[1] < DEAD_CACHE_SECONDS:
                return dict(self.dead[2])
        try:
            value = self.measure_dead(account, device, now)
        except sqlite3.Error:
            log.exception('Could not measure switch dead times')
            value = {}
        with self.lock:
            self.dead = (key, now, value)
        return dict(value)

    def first_job_tails(self, account, device, models, now):
        """model -> the first-job tail switch_cost adds for a switch to it now (R6, Oct 2:
        first_request.tails, this Mac's own waits by demand band, else the defaults); {} (the
        pooled FIRST_JOB_TAIL_SECONDS) when it can't be read."""
        try:
            return first_request.tails(self.o.h, account, device, models, now)
        except Exception:
            log.exception('Could not read first-job waits')
            return {}

    def measure_dead(self, account, device, now):
        """model -> the median of its dead_samples, for models with DEAD_MIN_SWITCHES of them."""
        found = self.dead_samples(account, device, now)
        return {
            model: statistics.median(values)
            for model, values in found.items()
            if len(values) >= DEAD_MIN_SWITCHES
        }

    def dead_samples(self, account, device, now):
        """model -> [seconds]: successful switches ('switching' then 'switched' for the same solo
        model, not a restart of the model already serving) in DEAD_LOOKBACK_SECONDS; for each, the
        first paid job on that model from this Mac after the command. An episode with none before
        the next command counts with its observed time, a lower bound; the open episode counts
        once it has been paid. (Switch rules show how many switches a model's figure rests on.)"""
        h = self.o.h
        with h.lock:
            events = h.db.execute(
                "SELECT at,kind,model FROM opt_events WHERE account=? AND device=? AND at>=? AND at<=? "
                "AND kind IN ('switching','switched','failed','recovered','switch-deferred') ORDER BY at",
                (account, device, now - DEAD_LOOKBACK_SECONDS, now),
            ).fetchall()
        switches, serving, command = [], None, None
        for at, kind, model in events:
            if kind == 'switching':
                if switches and switches[-1][2] is None:
                    switches[-1][2] = at  # the next command censors the previous episode
                command = (model, at, serving)
                continue
            if kind == 'switched':
                if command and command[0] == model != command[2] and len(members(model)) == 1:
                    switches.append([model, command[1], None])
                serving = model
            elif kind != 'switch-deferred':  # a deferred switch left the model serving
                serving = None
            command = None
        found = {}
        for model, start, stop in switches:
            with h.lock:
                row = h.db.execute(
                    'SELECT at FROM opt_credits WHERE account=? AND at>=? AND at<? AND model=? '
                    'AND micro_usd>0 AND provider IN (SELECT provider FROM opt_identity WHERE device=?) '
                    'ORDER BY at LIMIT 1',
                    (account, start, now if stop is None else stop, model, device),
                ).fetchone()
            if row or stop is not None:
                found.setdefault(model, []).append((row[0] if row else stop) - start)
        return found

    def started_today(self, account, device, now):
        """This lane's excursion starts in the last 24 h (starts_today)."""
        return self.starts_today(account, device, now)[0]

    def starts_today(self, account, device, now):
        """excursion_starts on this optimizer's history."""
        return excursion_starts(self.o.h, account, device, now)
