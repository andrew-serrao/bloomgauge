"""Switch rules (beta 52): your own points for leaving the home model and coming back.

Andrew, Oct 3 (work/beta52/switch-rules-plan.md, BK Main's 14 decisions): beside the Manager's
own lanes, a person can say, per model, "switch to it when demand reaches X requests per warm Mac
for H minutes, and come back when it drops below Y". The page is Models -> Rules (Mac
and the owner's phone); this module is the engine and its API.

Settings (state['switchRules'] in the optimizer's own saved state, written by Optimizer.save(),
not demandPolicy; read/repaired mirror demand_optimizer.repaired_policy):
    {version: 1, revision, mode: 'off' | 'custom', home: selection | None,
     rules: {<solo model>: {allowed, switchAt, backBelow, holdMinutes}}, savedAt, source}
  - mode (beta 58, Andrew Oct 8): 'off' (the default, also with nothing saved; Andrew's Autopilot
    pivot, Oct 8 19:4x: model switching is off by default) applies no rules and the Manager runs
    Recommended alone; 'custom' applies the saved `rules` (MANAGER_DEFAULTS are the page's starting
    points). The saved rules are kept while Off is chosen. Saves from earlier builds: 'both' reads
    as 'custom' when it has rules (else 'off'), 'mine' (Only my rules, retired) as 'custom',
    'manager' (Standard, removed in 1.66) as 'off'.
  - switchAt / backBelow on GRID (0.1 ... 4 requests per warm Mac), backBelow <= switchAt;
    holdMinutes in HOLDS (decision 1: no 5 minutes, two 5-minute windows is the minimum); at most
    MAX_RULES rules, solo models only. A rule's own Allowed is enough: the model needn't be in the
    models BloomGauge can use (decision 7).
  No switchRules saved: no rules run (settings_of, mode 'off').

Arming (pure, evaluate): demand is the public capacity feed (opt_network, ~every 30 s, the latest
sample per 30 s; capacity_feed.capacity_samples): (active + queued) / max(warm, 1). A rule
arms when the median of each of the last needed(hold) = max(2, hold / 5) 5-minute windows is at
or over switchAt, each window with >= MIN_SAMPLES samples, the newest sample under FRESH_SECONDS
old. In Custom, money is not in the decision (rules arm on demand alone); the trip's record, the
Manager's point and the page's warnings carry it. Standard (mode 'manager', 1.63: the Manager's
defaults priced on pay now) went with the home model in 1.66; a save of it reads as 'off'.
Several armed: the best calibrated pay now first
(pay_calibration.rate at the newest window's joining load), else the biggest margin over the
switch point.

It waits (a `why` per rule, WHY_TEXT) when: the rule is off; the model is home or in the home pair,
isn't downloaded or available, is too big for this Mac ever to load (model_fit, as the model
controls say; never for one this Mac holds, serves or has served: too_big), doesn't fit memory
right now (manager.admission) or failed to load recently; its re-arm hold runs (REARM_SECONDS after
a trip that ended badly or "Go back now", decision 13); the rules pause (Manual, Darkbloom
Autopilot, a Darkbloom list of 3+ models, a pinned home, a trial: decision 6); another model
serves; the minimum run since the last switch (minRunMinutes); maxSwitchesPerDay (rule trips count
there and in the restart budget, never in the Manager lanes' 3 a day: decision 8); the Mac isn't
ready (Optimizer.environment_reason: power, heat, readings); or the restart budget says wait
(previewed here; asked again at dispatch).

The move is an excursion of kind 'rule' (propose): the Manager's 5-minute confirmation, its
minimum run, the restart budget (voluntary_held -> guardian_hold, as 'manager.rule') and every
check at dispatch apply as to any excursion (decision 2: the page says "+5 min final check"), so
a rule never bypasses Guardian. The excursion bookkeeping, the ledger (kind 'rule', outside the
evidence lane's kill switch and lessons: excursions.OWN_EXITS, OWN_CHOICES), the switch alerts
(decision 14) and the way home apply.

A rule trip goes home (end_check) when demand drops back: the median of each of the last
EXIT_WINDOWS 5-minute windows under backBelow, only from WARM_SECONDS after it was warm
(startedAt); when its rule is turned off or removed; at the 24-hour safety cap; and by the
watchdog, like any excursion. Your own pay ends it too (1.63, Andrew Oct 19; was decision 4's
"recorded and shown"): an hour after the ramp, when even the 90% upper bound of what this Mac earned
on it is under the lower bound of what home would have paid (excursions.early_exit), code
'rule-pay'. A trip that ends by an unload, a failed load, the serving model changing, no paid job
before demand dropped, its own pay, the 24-hour cap or "Go back now" holds that rule for
REARM_SECONDS (finished).

The API (Mac and the owner's phone; handle_get / handle_post, wired in collector.py beside
model_slots): GET /api/switch-rules (RuleData.view), GET /api/switch-rules/week (week_series:
7 days of 10-minute medians), POST /api/switch-rules {action: 'save', expectedRevision, mode,
home?, rules} (409 on a stale revision). "Go back now" is POST /api/optimizer/control
'end-excursion' (manager.ManagerControl.end_excursion_now).
"""

import copy, logging, statistics, threading, time
from urllib.parse import urlsplit

import capacity_feed
import excursions
import expected_source
import first_request
import model_fit
import pay_calibration
from model_combinations import members

log = logging.getLogger('bloom.switch_rules')

KIND = 'rule'
STATE_KEY = 'switchRules'
HOLDS_KEY = 'ruleHolds'  # state['manager']: model -> until (the re-arm hold)
VERSION = 1
MODES = ('off', 'custom')
# The Manager's default rules (beta 58; Andrew Oct 8: "a default that matches my current rules",
# as saved on his Mac that day): switchAt / backBelow in requests per warm Mac, hold in minutes.
# None: the Manager never switches to it by rule. The page reads them from the API (`defaults`).
MANAGER_DEFAULTS = {
    'gemma-4-26b-qat-4bit': (0.3, 0.1, 20),
    'EigenLabs/Qwen3.8-27B-4bit-mtp': (0.6, 0.4, 20),
    'qwen3.6-35b-a3b-vl-mtp-mxfp8': (0.3, 0.2, 20),
    'qwen3.5-35b-a3b': (0.75, 0.5, 20),
    'Qwen3.5-9B': (1.0, 0.75, 20),
    'nvidia-nemotron-3.5-lightning': (1.0, 0.75, 20),
    'ternary-bonsai-2-27b': (2.0, 1.0, 20),
    'gpt-oss-20b': None,
    # Ternary Bonsai 2 9B (Oct 15, launch day): no rule on purpose. There is no pay or demand
    # history for it yet, and a brand-new model has almost no warm Macs, so (active + queued) /
    # max(warm, 1) is a raw request count that would trip any default on every Mac in Manager mode
    # at once. Set a Custom rule once its pay is known.
    'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit': None,
    # Nemotron 3.5 Super and GLM 5.3 Flash (Oct 22, provider 0.10.0): no rule, as for the 9B. About
    # 3 warm Macs each, so (active + queued) / max(warm, 1) is a raw request count (the Oct 23 feed
    # shows 257 and 276 requests a day). They need 128 GB and 256 GB; set a Custom rule once their
    # pay is known.
    'nvidia-nemotron-3.5-super': None,
    'glm-5.3-flash': None,
}
# No per-Mac stagger (Andrew, Oct 20: "no turn"). Until 1.62 a Mac's default rules held 0 to 25
# minutes longer, fixed per Darkbloom device id, so Macs on the same public feed would not all trip
# and come back together (BK Guardian's sim, herd_sim.py: 6 groups clean at 30 eligible Macs per
# model, 3 groups bounced from ~15). Standard prices each Mac on its own pay and switch cost, and the
# wait it added (a Mac that drew 15 waited 20 + 15 + 5) cost more than a herd we have not seen. If
# switch-backs show up as more Macs run Standard, a short stagger (0 to 10 minutes) is the first fix.
SOURCES = ('mac', 'phone')
# The page's slider steps (mockup v2), requests per warm Mac.
GRID = (
    0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5, 0.6, 0.75, 0.9,
    1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.5, 3.0, 3.5, 4.0,
)  # fmt: skip
HOLDS = (10, 15, 20, 30, 60)  # minutes (decision 1)
DEFAULT_HOLD = 20
# A window up to this share under the bar still counts (Andrew, Oct 21: "add the 10% grace"): a lead
# that hovers at the bar must not reset the whole hold on one wobble. The bar already carries
# pay_now.NOISE_SHARE for estimate error; 10% of it is well inside that. Mirrored in
# lib/manager-watch.ts (GRACE_PERCENT).
GRACE_SHARE = 0.10
MAX_RULES = 16
MAX_ID = 200
RULE_KEYS = ('allowed', 'switchAt', 'backBelow', 'holdMinutes')
# --- arming ---------------------------------------------------------------------------------------
WINDOW_SECONDS = capacity_feed.WINDOW_SECONDS  # load now: capacity_feed.now_pressure
MIN_WINDOWS = 2  # two 5-minute windows: the shortest hold
MAX_WINDOWS = max(HOLDS) * 60 // WINDOW_SECONDS
MIN_SAMPLES = capacity_feed.MIN_SAMPLES  # of ~10 per window
FRESH_SECONDS = capacity_feed.FRESH_SECONDS
MAX_BUDGET_CHECKS = 3
# --- leaving --------------------------------------------------------------------------------------
EXIT_WINDOWS = 2  # back below in each of the last two 5-minute windows (10 minutes) ...
WARM_SECONDS = 600  # ... counted only from 10 minutes after the model was warm
REARM_SECONDS = 3600  # after a trip that ended badly, or "Go back now", that rule waits an hour
# Ends that hold the rule: Go back now ('ended'), Darkbloom unloaded it ('idle'), a failed load
# ('load-failed'; a failed switch blocks the model anyway), the serving model changed under it
# ('changed': a restore after a failure), demand dropped before any paid job ('rule-unpaid') and
# the 24-hour cap ('max-duration').
REARM_CODES = frozenset(
    {'ended', 'idle', 'load-failed', 'changed', 'rule-unpaid', 'rule-pay', 'max-duration'}
)
SPAN_SECONDS = MAX_WINDOWS * WINDOW_SECONDS
# --- the week view --------------------------------------------------------------------------------
WEEK_STEP = 600
WEEK_BINS = 7 * 86400 // WEEK_STEP  # 1008
WEEK_MIN_SAMPLES = 5  # of ~20 per 10 minutes
WEEK_CACHE_SECONDS = 600
# This Mac's own paid hours sent with the week (Andrew Oct 29: every readout on own + load + chip
# group): an hour counts from half an hour warm; the page scales a model's curve to them.
WEEK_OWN_MIN_WARM = 0.5
CONTEXT_CACHE_SECONDS = 600  # this Mac's switch counts for the cost breakdown
# --- the API --------------------------------------------------------------------------------------
PATH = '/api/switch-rules'
WEEK_PATH = '/api/switch-rules/week'
ACTION = 'switch-rules'
MAX_BODY = 8192
PAUSES = ('legacy', 'off', 'autopilot', 'many-models', 'pinned', 'trial')

finite = excursions.finite
rounded = excursions.rounded
label = capacity_feed.label
load = capacity_feed.load
per_mac = capacity_feed.per_mac

PAUSE_TEXT = {
    'legacy': 'switch rules run with the Manager, and this Mac uses the older demand-following mode',
    'off': 'switch rules run while the Manager is on, and this Mac is set to Manual',
    'autopilot': 'Darkbloom Autopilot is on for this Mac',  # any phase: not "chooses"
    'many-models': (
        'Darkbloom serves a list of 3 or more models, which BloomGauge doesn’t replace'
    ),
    'pinned': 'you picked a model to keep, so BloomGauge doesn’t switch away from it',
    'trial': 'a trial you started is running',
    'setup-preview': 'this is the setup preview',
}
WHY_TEXT = {
    'not allowed': 'the rule is off',
    'home': 'it is the model the Manager runs',
    'in home pair': 'it is already part of the pair the Manager runs',
    'not downloaded': 'it isn’t downloaded on this Mac',
    'not available': 'it isn’t available to run now',
    'too big': 'it is too big for this Mac to load',  # the row's whyText says how big (too_big)
    'memory': 'it doesn’t fit in memory right now',
    'blocked': 'it failed to load recently',
    're-arm hold': 'its last trip ended early, so it waits an hour',
    'no readings': 'there are no load readings for it yet',
    'stale': 'its load readings are out of date',
    'thin data': 'there aren’t enough load readings yet',
    'below': 'load is under the switch point',
    'building': 'load is at or over the switch point; waiting out the hold',
    'no estimate': 'there is no pay estimate for it yet',
    'no home': 'the Manager has no model to run yet',
    'away': 'another model is serving',
    'min run': 'the last switch was too recent',
    'daily cap': 'today’s switches are used up',
    'environment': 'the Mac isn’t ready for a switch',
    'restart budget': 'the restart limit says wait',
    **PAUSE_TEXT,
}
# Waits a status line doesn't repeat while home holds (the decision says why already, or nothing
# would change by saying it).
QUIET = frozenset({'not allowed', 'home', 'in home pair', 'away', 'no home', 'too big'})


class Stale(ValueError):
    """A save made on rules that changed since the page read them (409)."""

    code = 'stale'


# --- settings -------------------------------------------------------------------------------------


def grid_value(value):
    """`value` as its GRID step, or None off the grid."""
    if not finite(value):
        return None
    return next((g for g in GRID if abs(g - value) < 1e-9), None)


def nearest_grid(value):
    if not finite(value):
        return None
    return min(GRID, key=lambda g: (abs(g - value), g))


def model_id(value):
    """A solo model id a rule can name."""
    return (
        isinstance(value, str)
        and 0 < len(value) <= MAX_ID
        and value == value.strip()
        and members(value) == [value]
    )


def home_id(value):
    """A home selection: one model, or a pair the Manager can hold (manager.hold_error)."""
    if not isinstance(value, str) or not 0 < len(value) <= 2 * MAX_ID + 32 or not members(value):
        return False
    from manager import hold_error  # manager imports this module

    return hold_error(value) is None


def needed(hold):
    """5-minute windows a rule with this hold needs at or over its switch point."""
    return max(MIN_WINDOWS, int(hold) * 60 // WINDOW_SECONDS)


def validate(data):
    """A save's {mode, home?, rules} checked against the page's choices: (mode, home, rules), or
    ValueError in plain words."""
    mode = data.get('mode')
    if mode not in MODES:
        raise ValueError('Choose Off or Custom rules.')
    home = data.get('home')
    if home is not None and not home_id(home):
        raise ValueError('Choose one model, or a pair without Gemma.')
    rules = data.get('rules')
    if not isinstance(rules, dict):
        raise ValueError('The Manager’s rules are missing. Refresh the page and try again.')
    if len(rules) > MAX_RULES:
        raise ValueError('Save at most %d switch rules.' % MAX_RULES)
    out = {}
    for model, rule in rules.items():
        if not model_id(model):
            raise ValueError('Each switch rule is for one model, not a pair.')
        if not isinstance(rule, dict) or set(rule) != set(RULE_KEYS):
            raise ValueError('A switch rule is incomplete. Refresh the page and try again.')
        if type(rule['allowed']) is not bool:
            raise ValueError('A switch rule is incomplete. Refresh the page and try again.')
        at, back = grid_value(rule['switchAt']), grid_value(rule['backBelow'])
        if at is None or back is None:
            raise ValueError('Switch and back points go from 0.1 to 4, on the slider’s steps.')
        if back > at:
            raise ValueError('The back point must be at or below the switch point.')
        if type(rule['holdMinutes']) is not int or rule['holdMinutes'] not in HOLDS:
            raise ValueError('Hold for 10, 15, 20, 30 or 60 minutes.')
        out[model] = {
            'allowed': rule['allowed'],
            'switchAt': at,
            'backBelow': back,
            'holdMinutes': rule['holdMinutes'],
        }
    return mode, home, out


def repaired(value):
    """A saved copy as this version reads it: (settings, repaired keys). Valid choices are kept;
    a mode, home or rule this build can't read is moved to the nearest allowed value or dropped
    (numbers to the nearest step, a back point over its switch point to it, rules past MAX_RULES
    in model order); never a reason to turn automatic control off. ValueError only when there is
    nothing to read."""
    if not isinstance(value, dict):
        raise ValueError('The saved switch rules are unreadable.')
    fixed = set()
    mode = value.get('mode')
    if mode not in MODES:
        # Earlier builds: 'both' with rules and 'mine' were your rules; 'both' without any was
        # the Manager alone, which switched by no rule: off. 'manager' (Standard, removed with the
        # home model in 1.66) reads as off: the Manager runs Recommended alone.
        has_rules = isinstance(value.get('rules'), dict) and bool(value['rules'])
        if mode not in ('both', 'mine', 'manager'):
            fixed.add('mode')  # a mode this build can't read; the two old names are a rename
        mode = 'custom' if mode == 'mine' or (mode == 'both' and has_rules) else 'off'
    home = value.get('home')
    if home is not None and not home_id(home):
        home = None
        fixed.add('home')
    revision = value.get('revision')
    if type(revision) is not int or revision < 0:
        revision = 0
        fixed.add('revision')
    saved = value.get('rules')
    if not isinstance(saved, dict):
        saved = {}
        fixed.add('rules')
    rules = {}
    for model in sorted(k for k in saved if isinstance(k, str)):
        rule = saved[model]
        if len(rules) >= MAX_RULES or not model_id(model) or not isinstance(rule, dict):
            fixed.add('rules')
            continue
        allowed = rule.get('allowed')
        at = nearest_grid(rule.get('switchAt'))
        back = nearest_grid(rule.get('backBelow'))
        hold = rule.get('holdMinutes')
        if at is None:
            fixed.add('rules')
            continue
        if back is None or back > at:
            back = at
        if not finite(hold):
            hold = DEFAULT_HOLD
        hold = min(HOLDS, key=lambda h: (abs(h - hold), h))
        item = {
            'allowed': allowed if type(allowed) is bool else False,
            'switchAt': at,
            'backBelow': back,
            'holdMinutes': hold,
        }
        if item != {k: rule.get(k) for k in RULE_KEYS} or set(rule) - set(RULE_KEYS):
            fixed.add('rules')
        rules[model] = item
    if len(rules) != len(saved):
        fixed.add('rules')
    at = value.get('savedAt')
    source = value.get('source')
    out = {
        'version': VERSION,
        'revision': revision,
        'mode': mode,
        'home': home,
        'rules': rules,
        'savedAt': at if finite(at) else None,
        'source': source if source in SOURCES else None,
    }
    if value.get('version') != VERSION:
        fixed.add('version')
    return out, sorted(fixed)


def read(state):
    """The saved switch rules in `state` (the optimizer's state or a copy), repaired, or None when
    none are saved (or they can't be read)."""
    saved = (state or {}).get(STATE_KEY) if isinstance(state, dict) else None
    if saved is None:
        return None
    try:
        return repaired(saved)[0]
    except ValueError:
        return None


def default_rules():
    """MANAGER_DEFAULTS as rules (the ones it switches by; None entries left out)."""
    return {
        model: {'allowed': True, 'switchAt': at, 'backBelow': back, 'holdMinutes': hold}
        for model, value in MANAGER_DEFAULTS.items()
        if value
        for at, back, hold in (value,)
    }


def settings_of(state):
    """The settings that apply: the saved ones, else no rules (mode 'off', nothing saved:
    revision 0)."""
    saved = read(state)
    if saved is not None:
        return saved
    return {
        'version': VERSION,
        'revision': 0,
        'mode': 'off',
        'home': None,
        'rules': {},
        'savedAt': None,
        'source': None,
    }


def active(saved):
    """The rules that apply under `saved` (settings_of): none in 'off', the saved rules in
    'custom'."""
    if (saved or {}).get('mode') == 'custom':
        return saved.get('rules') or {}
    return {}


def summary(state):
    """Your switch rules in short (the optimizer snapshot and the control poll): {'mode',
    'revision', 'home', 'rules' (how many), 'allowed' (how many are on), 'savedAt'}, or None
    without saved rules."""
    saved = read(state)
    if saved is None:
        return None
    rules = active(saved)
    return {
        'mode': saved['mode'],
        'revision': saved['revision'],
        'home': saved['home'],
        'rules': len(rules),
        'allowed': sum(1 for r in rules.values() if r['allowed']),
        'savedAt': saved['savedAt'],
    }


def holds(m, now):
    """model -> until: rules that can't switch again yet (REARM_SECONDS)."""
    return {
        k: v
        for k, v in ((m or {}).get(HOLDS_KEY) or {}).items()
        if isinstance(k, str) and finite(v) and v > now
    }


# --- pure readings --------------------------------------------------------------------------------


def reading(samples, now):
    """One model's reading from its (at, pressure, joining) samples: {'latestAt', 'windows':
    MAX_WINDOWS 5-minute windows up to now, oldest first (capacity_feed.windows: medians of
    pressure and joining, None under MIN_SAMPLES)}."""
    samples = sorted(s for s in samples or () if finite(s[0]) and finite(s[1]) and s[0] <= now)
    return {
        'latestAt': samples[-1][0] if samples else None,
        'windows': capacity_feed.windows(samples, now, WINDOW_SECONDS, MAX_WINDOWS, MIN_SAMPLES),
    }


def newest(r, key='pressure'):
    ws = (r or {}).get('windows') or []
    return ws[-1].get(key) if ws else None


def signal(r, rule, now):
    """Whether a rule's demand test passes: {'armed', 'building', 'why' (None armed, else
    'no readings', 'stale', 'thin data', 'building' or 'below'), 'pressure' (the newest 5-minute
    median), 'latestAt', 'windows' (the needed windows' medians, oldest first), 'passing' (newest
    windows in a row at or over switchAt), 'needed'}."""
    need = needed(rule['holdMinutes'])
    r = r or {}
    ws = (r.get('windows') or [])[-need:]
    medians = [w.get('pressure') for w in ws]
    passing = 0
    for p in reversed(medians):
        if not (finite(p) and p >= rule['switchAt'] - 1e-9):
            break
        passing += 1
    latest = r.get('latestAt')
    out = {
        'armed': False,
        'building': False,
        'why': None,
        'pressure': rounded(medians[-1] if medians else None, 3),
        'latestAt': latest,
        'windows': [rounded(p, 3) for p in medians],
        'passing': passing,
        'needed': need,
    }
    if not finite(latest):
        out['why'] = 'no readings'
    elif not 0 <= now - latest < FRESH_SECONDS:
        out['why'] = 'stale'
    elif len(ws) < need:
        out['why'] = 'thin data'
    elif passing >= need:
        out['armed'] = True
    elif passing:
        out['building'] = True
        out['why'] = 'building'
    elif not finite(medians[-1]):
        out['why'] = 'thin data'
    else:
        out['why'] = 'below'
    return out


def back_below(r, rule, now):
    """The newest EXIT_WINDOWS 5-minute medians when each is under the rule's backBelow (fresh),
    else None."""
    r = r or {}
    ws = (r.get('windows') or [])[-EXIT_WINDOWS:]
    latest = r.get('latestAt')
    if not (finite(latest) and 0 <= now - latest < FRESH_SECONDS) or len(ws) < EXIT_WINDOWS:
        return None
    medians = [w.get('pressure') for w in ws]
    if all(finite(p) and p < rule['backBelow'] - 1e-9 for p in medians):
        return medians
    return None


# --- pure rules -----------------------------------------------------------------------------------


def pause_reason(state, data, home, m):
    """Why every rule waits now (PAUSES), or None: Manual, Darkbloom Autopilot, a Darkbloom list
    of 3+ models, a pinned home, a trial."""
    from manager import is_trial, pinned  # manager imports this module

    if (state or {}).get('mode') != 'demand':
        return 'off'
    if (data or {}).get('autopilot'):
        return 'autopilot'
    if (data or {}).get('manyModels'):
        return 'many-models'
    if pinned(home):
        return 'pinned'
    if is_trial((m or {}).get('excursion')) or isinstance(
        ((m or {}).get('resume') or {}).get('trial'), dict
    ):
        return 'trial'
    return None


TRIPS_PER_DAY = 4  # lib/switch-rules.ts TRIPS_PER_DAY: the rules' planned trips a day


def why_text(why, big=None, budget=None):
    """A wait's words for the page: the model controls' own sentence for 'too big' (`big`), the
    restart budget's own reason for 'restart budget' (`budget`: its refusal, e.g. the Guardian's
    "gpt-oss-20b doesn't fit in this Mac's memory…", never a generic "the restart limit says
    wait" for it), else WHY_TEXT; None when nothing waits."""
    if not why:
        return None
    if why == 'too big' and big:
        return big
    if why == 'restart budget' and isinstance(budget, str) and budget:
        return budget
    return WHY_TEXT.get(why, why)


def too_big(model, row, fit, current=None):
    """The model controls' "Too big for this Mac…" (model_fit.too_big_reason) when this Mac can
    never load `model`, else None. `fit` (RuleData.fit): {'memoryGB', 'weights' (the catalog's
    estimate per model; else the row's memoryGB), 'proven' (models this Mac holds, serves or has
    served)}. Never for a model in `proven` or in `current` (serving now: its own proof that it
    loads), and never without this Mac's memory or the model's size."""
    if model in members(current):
        return None
    return model_fit.never_here(model, row, fit)  # the Manager's own verdict


def evaluate(state, context, evaluation, now):
    """Per-rule rows and the rules that may start a trip now (best first), or None without saved
    switch rules. `context['switchRules']` (RuleData.context) has the readings; without it every
    rule says 'no readings'. `evaluation` (the evidence lane's) is unused: rules have their own
    gates. Always a ruling since beta 58: with nothing saved (mode 'off') it has no rows."""
    saved = settings_of(state)
    context = context if isinstance(context, dict) else {}
    rules = active(saved)
    from manager import admission, cache_note  # manager imports this module

    data = context.get('switchRules') if isinstance(context.get('switchRules'), dict) else {}
    m = state.get('manager') or {}
    policy = context.get('rules') or {}
    home = context.get('home') or {}
    name = home.get('model')
    current = context.get('current')
    rows = context.get('rows') or {}
    readings = data.get('models') or {}
    blocked = context.get('blocked') or {}
    rearm = holds(m, now)
    budget = data.get('budget') or {}
    cal = data.get('pay')
    paused = pause_reason(state, data, home, m)
    gate = until = None
    last = state.get('lastSwitchAt')
    run = policy.get('minRunMinutes')
    cap = policy.get('maxSwitchesPerDay')
    if not name:
        gate = 'no home'
    elif current != name:
        gate = 'away'
    elif finite(last) and finite(run) and now - last < run * 60:
        gate, until = 'min run', last + run * 60
    elif finite(cap) and ((data.get('today') or {}).get('all') or 0) >= cap:
        gate = 'daily cap'
    elif data.get('environment'):
        gate = 'environment'
    home_pressure = newest(readings.get(name)) if name else None
    out = []
    for model in sorted(rules):
        rule = rules[model]
        row = rows.get(model) or {}
        sig = signal(readings.get(model), rule, now)
        memory = None
        big = too_big(model, row, data.get('fit'), current)
        if not big and row.get('neverLoads'):
            big = row.get('reason')  # the Manager's own fit check (manager.fit_rows): same words
        if not rule['allowed']:
            why = 'not allowed'
        elif model == name:
            why = 'home'
        elif name and model in members(name):
            why = 'in home pair'
        elif not row or row.get('downloaded') is False:
            why = 'not downloaded'
        elif not row.get('available') and not row.get('neverLoads'):
            why = 'not available'
        elif big:
            why = 'too big'  # never loads here: it never arms (the page shows it as unavailable)
        elif admission(row, {'memoryHeadroomGB': 1, **policy}):
            why = 'memory'
            memory = (cache_note(row.get('loadBudget')) or '').rstrip('; ') or None
        elif blocked.get(model):
            why = 'blocked'
        elif model in rearm:
            why = 're-arm hold'
        elif paused:
            why = paused
        elif not sig['armed']:
            why = sig['why']
        elif gate:
            why = gate
        elif budget.get(model):
            why = 'restart budget'  # previewed by RuleData; dispatch asks again
        else:
            why = None
        joining = newest(readings.get(model), 'joining')
        priced = pay_calibration.rate(cal, model, joining) if isinstance(cal, dict) else None
        out.append(
            {
                'model': model,
                **rule,
                **sig,
                'eligible': why is None,
                'why': why,
                'whyText': why_text(why, big=big, budget=budget.get(model)),
                'until': rearm.get(model)
                if why == 're-arm hold'
                else until
                if why == 'min run'
                else None,
                'budget': budget.get(model) or None,
                'margin': rounded(sig['pressure'] / rule['switchAt'], 3)
                if finite(sig['pressure'])
                else None,
                'payUsdPerHour': rounded(priced, 5),
                **({'memory': memory} if memory else {}),
            }
        )
    # Best calibrated pay now first, then the biggest margin over the switch point.
    rank = lambda r: (
        0 if finite(r['payUsdPerHour']) else 1,
        -(r['payUsdPerHour'] or 0),
        -(r['margin'] or 0),
        r['model'],
    )
    ranked = sorted(out, key=rank)
    return {
        'mode': saved['mode'],
        'revision': saved['revision'],
        'home': name,
        'savedHome': saved['home'],
        'paused': paused,
        'gate': gate,
        'environment': data.get('environment') if gate == 'environment' else None,
        'homePressure': rounded(home_pressure, 3),
        'rows': ranked,
        'eligible': [r['model'] for r in ranked if r['eligible']],
        'byModel': {r['model']: r for r in out},
        'pay': capacity_feed.pay_summary(cal),
    }


def rule_text(rule):
    """'switch at 1.4, back below 1, hold 20 min'."""
    return 'switch at %s, back below %s, hold %d min' % (
        step_text(rule['switchAt']),
        step_text(rule['backBelow']),
        rule['holdMinutes'],
    )


def step_text(value):
    """1.4, 1, 0.75: a grid step as the page shows it."""
    return ('%g' % value) if finite(value) else '?'


def dollars(value):
    """'$0.052' (an hourly rate to the tenth of a cent), '?' without one."""
    return '$%.3f' % value if finite(value) else '?'


def costs(model, home, x, pay, home_pay):
    """{'costUsd', 'paybackMinutes', 'parts'} of a round trip to `model` now (excursions.
    switch_cost_parts with this Mac's first-job times, tails, failure chances and memory from the
    evidence context `x`), priced at `pay` there and `home_pay` at home; None without a home
    price."""
    x = x if isinstance(x, dict) else {}
    base = home_pay if finite(home_pay) else x.get('homeUsdPerHour')
    if not (finite(base) and finite(pay) and isinstance(model, str) and isinstance(home, str)):
        return None
    there = pay
    total = x.get('memoryGB')
    prior = next(
        (c.get('priorSuccess') for c in x.get('candidates') or [] if c.get('model') == model),
        False,
    )
    p = excursions.failure_chance(model, None, total, prior)
    p_home = excursions.failure_chance(home, None, total, True)
    parts = excursions.switch_cost_parts(
        model,
        there,
        base,
        p,
        total,
        home,
        x.get('deadSeconds') or {},
        p_home,
        x.get('firstJobTailSeconds') or {},
    )
    cost = sum(parts[k] for k in excursions.COST_PARTS)
    gain = there - base
    return {
        'costUsd': rounded(cost, 5),
        'paybackMinutes': rounded(cost / gain * 60, 1) if gain > 0 else None,
        'parts': {k: rounded(v, 6) for k, v in parts.items()},
        'failureChance': p,
    }


def propose(state, context, ruling, now):
    """Pure (manager.decide): an excursion proposal for the best rule that may switch now, or
    None."""
    if not ruling or not ruling.get('eligible'):
        return None
    r = ruling['byModel'][ruling['eligible'][0]]
    rows = context.get('rows') or {}
    x = context.get('excursions') or {}
    home = context['home']['model']
    rate = x.get('homeUsdPerHour')
    network = x.get('homeNetwork') or {}
    data = context.get('switchRules') or {}
    cal = data.get('pay')
    home_pay = pay_calibration.rate(cal, home, ruling.get('homePressure')) if cal else None
    money = costs(r['model'], home, x, r.get('payUsdPerHour'), home_pay)
    rule = {k: r[k] for k in RULE_KEYS}
    reason = (
        'your switch rule for it is met: %s for %d minutes, at or over your switch point %s. '
        'Back to %s when load drops below %s.'
        % (
            per_mac(r.get('pressure')),
            r['holdMinutes'],
            step_text(r['switchAt']),
            label(home, rows),
            step_text(r['backBelow']),
        )
    )
    return {
        'target': r['model'],
        'kind': KIND,
        'reason': reason,
        # Judged against home's own rate in the ledger, as the spike lane's trips were: no gain is
        # booked as predicted.
        'predictedUsdPerHour': round(rate, 5) if finite(rate) else 0.0,
        'maxMinutes': excursions.MAX_MINUTES,
        'evidence': {
            'kind': KIND,
            'test': 'load',
            'rule': rule,
            'mode': ruling.get('mode'),
            'revision': ruling.get('revision'),
            'pressure': r.get('pressure'),
            'windows': r.get('windows'),
            'homePressure': ruling.get('homePressure'),
            # Money is not in the decision, this is what the trip was worth at today's pay.
            'payUsdPerHour': r.get('payUsdPerHour'),
            'homePayUsdPerHour': rounded(home_pay, 5),
            'costUsd': (money or {}).get('costUsd'),
            'paybackMinutes': (money or {}).get('paybackMinutes'),
            # What the ledger needs to judge it against staying home (excursions.book).
            'homeUsdPerHour': rounded(rate, 5),
            'homeBasis': x.get('homeBasis'),
            'homeWallUsdPerHour': rounded(x.get('homeWallUsdPerHour'), 5),
            'homeNetworkUsdPerHour': rounded(network.get('usdPerHour'), 5),
            'homeNetworkSpread': rounded(network.get('spread')),
            'homeNetworkSource': network.get('source'),
            'homeNetworkDedicated': network.get('dedicated'),
            'homeNetworkRequests': rounded(network.get('requests'), 1),
            'memoryGB': x.get('memoryGB'),
        },
    }


def note(ruling, context):
    """A status suffix while home holds: the rules wait (and why), a rule that is met but can't
    switch now and why, or one building up. '' otherwise."""
    if not ruling:
        return ''
    rows = context.get('rows') or {}
    allowed = [r for r in ruling['rows'] if r.get('allowed')]
    if not allowed:
        return ''
    if ruling.get('paused'):
        return ' Your switch rules wait: %s.' % PAUSE_TEXT.get(ruling['paused'], ruling['paused'])
    for r in ruling['rows']:
        if r.get('armed') and not r['eligible'] and r['why'] not in QUIET:
            why = r['why']
            text = (
                r.get('budget')
                if why == 'restart budget' and r.get('budget')
                else ruling.get('environment')
                if why == 'environment' and ruling.get('environment')
                else r.get('memory')
                if why == 'memory' and r.get('memory')
                else 'the last switch was under %d minutes ago'
                % ((context.get('rules') or {}).get('minRunMinutes') or 0)
                if why == 'min run'
                else WHY_TEXT.get(why, why)
            )
            met = '%s for %d minutes' % (per_mac(r.get('pressure')), r['holdMinutes'])
            return ' Your switch rule for %s is met (%s), but %s' % (
                label(r['model'], rows),
                met,
                text.rstrip('.') + '.',
            )
    for r in ruling['rows']:
        if r.get('building') and r['eligible'] is False and r['why'] == 'building':
            return ' Your switch rule for %s: %s, at or over %s for %d of %d minutes.' % (
                label(r['model'], rows),
                per_mac(r.get('pressure')),
                step_text(r['switchAt']),
                r['passing'] * WINDOW_SECONDS // 60,
                r['holdMinutes'],
            )
    return ''


def stay_note(excursion, context, now=None):
    """A rule trip's live demand for the status line, or ''."""
    if (excursion or {}).get('kind') != KIND:
        return ''
    data = context.get('switchRules') if isinstance(context, dict) else None
    out = ''
    if isinstance(data, dict):
        busy = newest((data.get('models') or {}).get(excursion.get('target')))
        rule = (excursion.get('evidence') or {}).get('rule') or {}
        if finite(busy):
            out = ' Now %s%s.' % (
                per_mac(busy),
                ' (back below %s)' % step_text(rule.get('backBelow'))
                if finite(rule.get('backBelow'))
                else '',
            )
    return out


def end_check(state, excursion, now, context):
    """Pure: {'code', 'reason'} when a rule trip should go home, else None: its rule turned off
    or removed ('rule-off'); demand back under the rule's backBelow in the last EXIT_WINDOWS
    5-minute windows, from WARM_SECONDS after it was warm ('rule-back', or 'rule-unpaid' when no
    paid job came on it); or 'rule-pay' once this Mac's own pay on it is clearly under home's
    (excursions.early_exit). The 24-hour cap and the watchdog are the Manager's
    (manager.excursion_end); the evidence lane's exits never apply (excursions.end_check)."""
    if (excursion or {}).get('kind') != KIND:
        return None
    model = excursion.get('target')
    saved = settings_of(state)
    if saved.get('mode') == 'off':
        return {'code': 'rule-off', 'reason': 'switch rules were turned off'}
    rule = active(saved).get(model)
    if not rule:
        return {'code': 'rule-off', 'reason': 'its switch rule was removed'}
    if not rule['allowed']:
        return {'code': 'rule-off', 'reason': 'its switch rule was turned off'}
    data = context.get('switchRules') if isinstance(context, dict) else None
    paid_less = excursions.early_exit(excursion, now, context)  # this Mac's own pay
    if paid_less:
        return {'code': 'rule-pay', 'reason': paid_less['reason']}
    started = excursion.get('startedAt')
    if not finite(started) or now - started < WARM_SECONDS:
        return None
    if not isinstance(data, dict):
        return None
    paid = data.get('paid') or {}
    unpaid = paid.get('model') == model and not finite(paid.get('lastAt'))
    low = back_below((data.get('models') or {}).get(model), rule, now)
    if low is None:
        return None
    return {
        'code': 'rule-unpaid' if unpaid else 'rule-back',
        'reason': 'load for it fell below your back point %s (%s for %d minutes)%s'
        % (
            step_text(rule['backBelow']),
            per_mac(low[-1]),
            EXIT_WINDOWS * WINDOW_SECONDS // 60,
            ', and no paid job came on it' if unpaid else '',
        ),
    }


def finished(m, excursion, record, now):
    """Bookkeeping when any excursion ends (manager.finish_excursion; caller holds the optimizer
    lock): a rule trip that ended badly or by "Go back now" (REARM_CODES) holds its rule for
    REARM_SECONDS. Without such a trip or holds nothing changes."""
    kept = holds(m, now)
    if (
        (excursion or {}).get('kind') == KIND
        and isinstance(record.get('target'), str)
        and record.get('endCode') in REARM_CODES
    ):
        kept[record['target']] = now + REARM_SECONDS
    if kept:
        m[HOLDS_KEY] = kept
    else:
        m.pop(HOLDS_KEY, None)


def trip_view(excursion, ruling=None, context=None, now=None):
    """An active rule trip for the page: {'model', 'home' (= 'from', where it goes back to),
    'startedAt', 'switchAt', 'backBelow', 'holdMinutes' (its rule as it started, also as 'rule'),
    'leftAt', 'backFrom' (the back-below test counts from then), 'endReason', 'endCode',
    'pressure' (its newest 5-minute median)}, or None."""
    if (excursion or {}).get('kind') != KIND:
        return None
    evidence = excursion.get('evidence') if isinstance(excursion.get('evidence'), dict) else {}
    rule = evidence.get('rule') if isinstance(evidence.get('rule'), dict) else {}
    data = (context or {}).get('switchRules') if isinstance(context, dict) else None
    busy = newest(((data or {}).get('models') or {}).get(excursion.get('target')))
    started = excursion.get('startedAt')
    return {
        'model': excursion.get('target'),
        'home': excursion.get('from'),
        'from': excursion.get('from'),
        'startedAt': started,
        'switchAt': rule.get('switchAt'),
        'backBelow': rule.get('backBelow'),
        'holdMinutes': rule.get('holdMinutes'),
        'test': evidence.get('test') or 'load',
        'leftAt': excursion.get('leftAt'),
        'rule': copy.deepcopy(evidence.get('rule')),
        'backFrom': started + WARM_SECONDS if finite(started) else None,
        'endReason': excursion.get('endReason'),
        'endCode': excursion.get('endCode'),
        'pressure': rounded(busy, 3),
    }


LAST_TRIP_KEYS = ('target', 'from', 'startedAt', 'endedAt', 'endReason', 'endCode')
ROW_KEYS = (
    'model',
    'allowed',
    'switchAt',
    'backBelow',
    'holdMinutes',
    'pressure',
    'latestAt',
    'windows',
    'passing',
    'needed',
    'armed',
    'building',
    'eligible',
    'why',
    'whyText',
    'until',
    'budget',
    'payUsdPerHour',
    'test',
    'payNow',
    'gain',
    'need',
    'needParts',
    'marginShare',
    'marginBasis',
)


def view(ruling, excursion=None, context=None, now=None):
    """What the UI and the decision journal read (manager.view 'rules', only with saved switch
    rules): {'mode', 'revision', 'rules' (the saved rules), 'allowed' (how many are on), 'home',
    'savedHome', 'paused', 'gate', 'homePressure', 'thresholds', 'rows': [{ROW_KEYS}], 'trip'}
    or None."""
    if not ruling:
        return None
    return {
        'mode': ruling.get('mode'),
        'revision': ruling.get('revision'),
        'rules': {r['model']: {k: r[k] for k in RULE_KEYS} for r in ruling['rows']},
        'allowed': sum(1 for r in ruling['rows'] if r.get('allowed')),
        'home': ruling.get('home'),
        'savedHome': ruling.get('savedHome'),
        'paused': ruling.get('paused'),
        'gate': ruling.get('gate'),
        'homePressure': ruling.get('homePressure'),
        'thresholds': {
            'windowMinutes': WINDOW_SECONDS // 60,
            'minWindows': MIN_WINDOWS,
            'exitMinutes': EXIT_WINDOWS * WINDOW_SECONDS // 60,
            'backAfterMinutes': WARM_SECONDS // 60,
            'rearmMinutes': REARM_SECONDS // 60,
        },
        'rows': [{k: copy.deepcopy(r.get(k)) for k in ROW_KEYS} for r in ruling['rows']],
        'trip': trip_view(excursion, ruling, context, now),
        'watch': None,  # Standard's watch went with Standard (1.66); kept one release for the page
    }


STATE_TEXT = {
    'off': 'Off',
    'idle': 'Waiting for load',
    'building': 'Load is at the switch point; waiting out the hold',
    'armed': 'Switching after the Manager’s 5-minute final check',
    'away': 'Serving it now, by your rule',
}


def trip_model(m):
    """The model a rule trip serves now, else None."""
    trip = (m or {}).get('excursion')
    return trip.get('target') if isinstance(trip, dict) and trip.get('kind') == KIND else None


def rule_state(model, rule, row, why, away):
    """The page's one-word state of a model's rule: 'off' (no rule, or turned off), 'away' (its
    trip runs), 'armed' (met, may switch now), 'building' (met in the newest windows, waiting out
    the hold), 'blocked' (something holds it: `why`) or 'idle' (demand under the switch point, or
    no fresh readings)."""
    if not rule or not rule.get('allowed'):
        return 'off'
    if away == model:
        return 'away'
    row = row or {}
    if row.get('armed') and why is None:
        return 'armed'
    if why == 'building':
        return 'building'
    if why in (None, 'below', 'stale', 'thin data', 'no readings'):
        return 'idle'
    return 'blocked'


def state_text(state, why, text=None):
    """A short line for the state: the wait's reason when blocked (`text`: the row's own words,
    why_text, else WHY_TEXT)."""
    if state == 'blocked' and why == 'too big':
        return 'Never switches: it can’t load on this Mac'  # the row's reason says why
    if state == 'blocked':
        text = text or WHY_TEXT.get(why, why) or ''
        return 'Waiting: %s' % text if text else 'Waiting'
    return STATE_TEXT.get(state)


# --- data (I/O) -----------------------------------------------------------------------------------


class RuleData:
    """Builds context['switchRules'] for the pure rules (ManagerControl.decide; previews too), and
    answers the page (view, week_series, save)."""

    def __init__(self, optimizer):
        self.o = optimizer
        self.lock = threading.Lock()
        self.feed = capacity_feed.FeedReader(optimizer)  # usual levels, pay and paid work
        self.week_cache = (None, None)
        self.switch_cache = (None, None)
        self.zones_cache = (None, 0, None, None)

    # -- the engine's readings --

    def context(self, settings, live, raw, rows, home, current, now, evidence=None):
        """{'at', 'home', 'models': {model: reading()}, 'budget': {model: refusal or None},
        'today': {'lanes', 'all'}, 'environment', 'autopilot', 'manyModels', 'fit' (self.fit, for
        the ruled models), 'pay'? (serving home), 'paid'? (on a rule trip)} for home, every ruled
        model and every downloaded solo model; None while switch rules are off (the default:
        nothing is read; a rule trip still ends, end_check)."""
        live = live if isinstance(live, dict) else {}
        applied = settings_of(settings)
        if applied.get('mode') == 'off':
            return None
        rules = active(applied)
        o = self.o
        raw = raw if isinstance(raw, dict) else {}
        name = (home or {}).get('model')
        m = settings.get('manager') or {}
        trip = m.get('excursion') if isinstance(m.get('excursion'), dict) else {}
        trip = trip if trip.get('kind') == KIND and trip.get('target') == current else None
        solo = {
            r['id']
            for r in rows or []
            if isinstance(r.get('id'), str)
            and members(r['id']) == [r['id']]
            and r.get('downloaded', True)
        }
        models = sorted(
            ({*rules, *solo, *members(name)} | ({current} if trip else set())) - {None}
        )
        samples = capacity_feed.capacity_samples(o.h, models, now - SPAN_SECONDS, now)
        readings = {k: reading(samples.get(k), now) for k in models}
        account, device = live.get('account', ''), live.get('device', '')
        lanes, total = excursions.excursion_starts(o.h, account, device, now)
        out = {
            'at': now,
            'home': name,
            'models': readings,
            'budget': {},
            'today': {'lanes': lanes, 'all': total},
            'environment': None,
            'autopilot': self.autopilot(raw),
            'manyModels': self.many(raw),
            'fit': self.fit(live, raw, rows, rules, current, now),
        }
        if trip:
            out['paid'] = self.feed.paid(live, current, trip.get('startedAt'), now)
        elif name and current == name:
            try:
                out['environment'] = o.environment_reason(live, now)
            except Exception:
                out['environment'] = 'Waiting for current readings.'
            out['pay'] = self.feed.pay(live, name, now)
            armed = [
                k
                for k, rule in sorted(rules.items())
                if settings.get('mode') == 'demand'  # Manual: the rules wait, nothing to ask
                and rule['allowed']
                and k != name
                and signal(readings.get(k), rule, now)['armed']
            ]
            for model in armed[:MAX_BUDGET_CHECKS]:
                # A preview (not recorded): the switch asks the budget again before its command.
                out['budget'][model] = o.guardian_check(
                    'manager.rule',
                    'voluntary',
                    'Switch rule for %s.' % model,
                    target=model,
                    raw=raw,
                )
            if armed:  # the Manager's own point, kept with a trip's record (propose)
                out['usual'] = self.feed.usual(armed, now)
        return out

    def autopilot(self, raw):
        """Darkbloom Autopilot owns the model choice now (autopilot.blocks_models), else False."""
        state = getattr(self.o, 'autopilot_state', None)
        if not callable(state):
            return False
        try:
            import autopilot

            return bool(autopilot.blocks_models(state(raw)))
        except Exception:
            log.exception('Autopilot state for the switch rules failed')
            return False

    def many(self, raw):
        """Darkbloom serves a list of 3 or more models of its own (manager.many_models), else 0."""
        from manager import LIST_MODELS, downloaded_models, many_models

        advertised = raw.get('advertised_models') if isinstance(raw, dict) else None
        seen = {m for m in advertised or [] if isinstance(m, str) and m}
        if len(seen) >= LIST_MODELS:
            return len(seen)
        try:
            _, options, _ = self.o.read_options()
            return many_models(
                self.o.home, options, advertised, downloaded_models(self.o, raw), for_commands=True
            )
        except Exception:
            return 0

    def fit(self, live, raw, rows, models, current, now):
        """too_big's inputs for `models` (model_fit.fit_inputs, the Manager's own): {'memoryGB'
        (this Mac's), 'weights' (Darkbloom's estimate from the catalog), 'proven' (of the models
        model_fit says never load here, the ones this Mac holds anyway: loaded now, served or
        earned here before (guardian_budget.served_here, the fit hold's own records, else the
        optimizer's runtime proof), or advertised or serving now)}. The same exemption as the
        model controls, setup and Macs like yours: this Mac's own proof beats the prediction. A
        failed check counts as proof. Advertised counts here, for this page's own "too big" (beta
        52), but the engine (evaluate) also takes the Manager's verdict on its rows
        (manager.fit_rows 'neverLoads', where advertised is no proof: 24 GB Macs advertise
        gpt-oss-20b and never load it), so a rule never arms toward a model either calls too big."""
        live = live if isinstance(live, dict) else {}
        raw = raw if isinstance(raw, dict) else {}
        from provider_reporting import observed_models

        serving = [*observed_models(raw.get('advertised_models')), current]
        serving.append((live.get('provider') or {}).get('model'))
        return model_fit.fit_inputs(
            self.o, live, raw, rows, models, now, serving=[m for m in serving if m]
        )

    # -- the page --

    def view(self, remote=False, now=None):
        """GET /api/switch-rules (module docstring; field list in the report to BK Main)."""
        import manager
        from demand_optimizer import policy as demand_policy

        o = self.o
        now = time.time() if now is None else now
        with o.lock:
            settings = copy.deepcopy(o.state)
            live = copy.deepcopy(o.live) or {}
            raw = copy.deepcopy(o.raw) or {}
        saved = read(settings)
        try:
            policy = demand_policy(settings.get('demandPolicy'))
        except (TypeError, ValueError):
            policy = demand_policy()
        managed = manager.enabled(policy)
        decision = None
        if managed:
            try:
                decision = (
                    o.display_decision(now, settings, live, raw)
                    if callable(getattr(o, 'display_decision', None))
                    else o.demand_decision(now, settings, live, raw)
                )
            except Exception:
                log.exception('The switch rules preview could not run the Manager')
        mv = (decision or {}).get('manager') or {}
        home = mv.get('home') if isinstance(mv.get('home'), dict) else None
        name = (home or {}).get('model')
        current = (decision or {}).get('currentModel')
        m = settings.get('manager') or {}
        rows = o.candidates({}, {}, live, settings)
        by_id = {r['id']: r for r in rows}
        applied = settings_of(settings)
        ruled = active(applied)  # what applies now (none: 'off')
        listed = sorted(
            {r['id'] for r in rows if members(r['id']) == [r['id']] and r.get('downloaded')}
            | set(ruled)
            | set(members(name))
        )
        samples = capacity_feed.capacity_samples(o.h, listed, now - SPAN_SECONDS, now)
        readings = {k: reading(samples.get(k), now) for k in listed}
        usual = self.feed.usual(listed, now) if listed else {}
        cal = self.feed.pay(live, name, now) if name else None
        x = self.evidence()
        detail = self.dead_detail(live, now)
        engine = mv.get('rules') if isinstance(mv.get('rules'), dict) else {}
        engine_rows = {r.get('model'): r for r in engine.get('rows') or []}
        paused = self.paused(settings, managed, home, raw)
        rearm = holds(m, now)
        fit = self.fit(live, raw, rows, listed, current, now)
        models = []
        for model in listed:
            row = by_id.get(model) or {}
            rule = ruled.get(model)
            r = engine_rows.get(model) or {}
            sig = signal(readings.get(model), rule, now) if rule else {}
            why = r.get('why') if r else None
            text = r.get('whyText') if r else None
            # Never loads here (model_fit): unavailable with the model controls' words, whether
            # or not a rule is on (a saved rule is kept; it never arms: evaluate).
            big = (
                too_big(model, row, fit, current)
                if row.get('downloaded') and model != name and model not in members(name)
                else None
            )
            if big:
                why, text = 'too big', big
            elif not r:
                why = (
                    'home'
                    if model == name
                    else 'in home pair'
                    if name and model in members(name)
                    else 'not downloaded'
                    if not row.get('downloaded')
                    else 'not available'
                    if not row.get('available')
                    else 're-arm hold'
                    if model in rearm
                    else paused
                )
            level = usual.get(model) or {}
            state_now = rule_state(model, rule, r or sig, why, trip_model(m))
            models.append(
                {
                    'id': model,
                    'name': row.get('name') or model,
                    'downloaded': bool(row.get('downloaded')),
                    'available': bool(row.get('available')) and not big,
                    'reason': big or row.get('reason'),
                    'isHome': model == name,
                    'inHomePair': bool(name and len(members(name)) == 2 and model in members(name)),
                    'pressureNow': rounded(newest(readings.get(model)), 3),
                    'pressureAt': readings.get(model, {}).get('latestAt'),
                    'usual': rounded(level.get('pressure'), 3),
                    'usualScope': level.get('scope'),
                    'rule': copy.deepcopy(rule),
                    'armed': bool(r.get('armed', sig.get('armed', False))),
                    'building': bool(r.get('building', sig.get('building', False))),
                    'passing': r.get('passing', sig.get('passing', 0)),
                    'needed': r.get('needed', sig.get('needed')),
                    'eligible': bool(r.get('eligible', False)) and not big,
                    'why': why,
                    'whyText': text or why_text(why),
                    'state': state_now,
                    'stateText': state_text(state_now, why, text),
                    'until': r.get('until') or rearm.get(model),
                    'cost': self.cost_parts(model, row, x, detail, live),
                }
            )
        models.sort(key=lambda r: (not r['isHome'], r['name'].lower(), r['id']))
        excursion = m.get('excursion') if isinstance(m.get('excursion'), dict) else None
        trip = engine.get('trip') or trip_view(excursion)
        last = m.get('lastExcursion') if isinstance(m.get('lastExcursion'), dict) else {}
        return {
            'available': paused is None,
            'reason': paused,
            'reasonText': PAUSE_TEXT.get(paused) if paused else None,
            'saved': saved is not None,
            'mode': applied['mode'],
            'home': (saved or {}).get('home'),
            'managerHome': name,
            'homeNow': {'model': name, 'source': (home or {}).get('source')} if name else None,
            'serving': current,
            'rules': copy.deepcopy((saved or {}).get('rules') or {}),  # Custom rules (kept)
            'defaults': default_rules(),
            'revision': (saved or {}).get('revision') or 0,
            'savedAt': (saved or {}).get('savedAt'),
            'source': (saved or {}).get('source'),
            'canManage': True,
            'remote': bool(remote),
            'choices': {
                'grid': list(GRID),
                'holds': list(HOLDS),
                'defaultHold': DEFAULT_HOLD,
                'maxRules': MAX_RULES,
                'windowMinutes': WINDOW_SECONDS // 60,
                'minWindows': MIN_WINDOWS,
                'exitMinutes': EXIT_WINDOWS * WINDOW_SECONDS // 60,
                'backAfterMinutes': WARM_SECONDS // 60,
                'rearmMinutes': REARM_SECONDS // 60,
            },
            'models': models,
            'costInputs': self.cost_inputs(name, x, detail, live, now),
            'budget': self.budget(now),
            'policy': {
                'minRunMinutes': policy['minRunMinutes'],
                'maxSwitchesPerDay': policy['maxSwitchesPerDay'],
                'confirmationMinutes': policy['confirmationMinutes'],
            },
            'trip': trip,
            'holds': rearm,
            'lastTrip': {
                k: copy.deepcopy(last.get(k))
                for k in LAST_TRIP_KEYS
            }
            if last.get('kind') == KIND
            else None,
            'managerLanes': {
                'spike': False,  # the demand-spike lane: retired Oct 6, deleted in 58
                'starved': False,  # the starved-home lane went with the home model (1.66)
            },
            'pay': capacity_feed.pay_summary(cal),
            'at': now,
        }

    def paused(self, settings, managed, home, raw):
        """The GET's `reason` (PAUSES) from the saved state, else None."""
        if not managed:
            return 'legacy'
        m = settings.get('manager') or {}
        data = {'autopilot': self.autopilot(raw), 'manyModels': self.many(raw)}
        return pause_reason(settings, data, home, m)

    def evidence(self):
        """The Manager's latest evidence context (excursions.ExcursionData, cached per minute; no
        I/O here): this Mac's first-job times, tails, memory, home's rate and each candidate's
        prior success. {} before the Manager has built one."""
        data = getattr(getattr(self.o, 'manager', None), 'excursions', None)
        lock = getattr(data, 'lock', None)
        if lock is None:
            return {}
        with lock:
            return copy.deepcopy(data.value) if isinstance(data.value, dict) else {}

    def dead_detail(self, live, now):
        """model -> {'seconds', 'count'}: this Mac's switches to each model with a first paid job
        (excursions.ExcursionData.dead_samples), cached CONTEXT_CACHE_SECONDS."""
        account, device = (live or {}).get('account', ''), (live or {}).get('device', '')
        key = (account, device, int(now // CONTEXT_CACHE_SECONDS))
        with self.lock:
            if self.switch_cache[0] == key:
                return copy.deepcopy(self.switch_cache[1])
        value = {}
        data = getattr(getattr(self.o, 'manager', None), 'excursions', None)
        if data is not None and account and device:
            try:
                found = data.dead_samples(account, device, now)
                value = {
                    k: {
                        'seconds': statistics.median(v)
                        if len(v) >= excursions.DEAD_MIN_SWITCHES
                        else None,
                        'count': len(v),
                    }
                    for k, v in found.items()
                }
            except Exception:
                log.exception('Could not count this Mac’s switches for the switch rules')
        with self.lock:
            self.switch_cache = (key, value)
        return copy.deepcopy(value)

    def cost_parts(self, model, row, x, detail, live):
        """One model's switch-cost inputs: {'firstJobSeconds', 'firstJobSource' ('own': this Mac's
        median over DEAD_MIN_SWITCHES or more switches, else 'default'), 'firstJobCount',
        'rampMinutes', 'failureChance', 'failureWhy' ('reliable', 'large-first-load' or
        'usual')}."""
        seen = (detail or {}).get(model) or {}
        dead = (x or {}).get('deadSeconds') or {}
        own = seen.get('seconds') if finite(seen.get('seconds')) else dead.get(model)
        total = (x or {}).get('memoryGB')
        if not finite(total):
            total = ((live or {}).get('hardware') or {}).get('memoryTotalGB')
        prior = next(
            (
                c.get('priorSuccess')
                for c in (x or {}).get('candidates') or []
                if c.get('model') == model
            ),
            None,
        )
        required = (row or {}).get('memoryGB')
        p = excursions.failure_chance(model, required, total, bool(prior))
        name = model.lower()
        return {
            'firstJobSeconds': excursions.dead_seconds(model, {model: own} if finite(own) else {}),
            'firstJobSource': 'own' if finite(own) else 'default',
            'firstJobCount': seen.get('count') or 0,
            'rampMinutes': excursions.ramp_minutes(model),
            'failureChance': p,
            'failureWhy': 'reliable'
            if any(key in name for key in excursions.RELIABLE)
            else 'large-first-load'
            if p == excursions.P_FAIL_LARGE
            else 'usual',
        }

    def cost_inputs(self, home, x, detail, live, now):
        """The round trip's shared inputs (excursions.switch_cost_parts): each demand band's
        first-job tail and whether it is this Mac's own (first_request), home's first-job time,
        ramp and failure chance, home's own $/h, the base-reward floor and periods lost, a failed
        load's dark minutes, and how many switches it all rests on."""
        account, device = (live or {}).get('account', ''), (live or {}).get('device', '')
        try:
            summary = first_request.summary(self.o.h, account, device, now)
        except Exception:
            summary = first_request.summarize([])
        detail_tails = {}
        for band in first_request.BANDS:
            own = first_request.own(summary, band)
            detail_tails[band] = {
                'seconds': first_request.tail_seconds(summary, band),
                'waitSeconds': first_request.wait_seconds(summary, band),
                'source': 'own' if own else 'default',
                'switches': ((summary or {}).get(band) or {}).get('switches') or 0,
            }
        sources = {t['source'] for t in detail_tails.values()}
        total = (x or {}).get('memoryGB')
        if not finite(total):
            total = ((live or {}).get('hardware') or {}).get('memoryTotalGB')
        own_home = ((detail or {}).get(home) or {}) if home else {}
        dead = (x or {}).get('deadSeconds') or {}
        home_dead = own_home.get('seconds') if finite(own_home.get('seconds')) else dead.get(home)
        switches, since = self.switches(account, device, now)
        return {
            # Each demand band's first-job tail in seconds (switch_cost_parts adds it to the
            # first-job time), and whether they are this Mac's own ('own', 'default' or 'mixed').
            'tails': {b: t['seconds'] for b, t in detail_tails.items()},
            'tailsSource': sources.pop() if len(sources) == 1 else 'mixed',
            'tailsDetail': detail_tails,
            'busyFrom': first_request.BUSY_PRESSURE,
            'homeFirstJobSeconds': excursions.dead_seconds(home, {home: home_dead})
            if home and finite(home_dead)
            else excursions.DEAD_FALLBACK_SECONDS,
            'homeFirstJobSource': 'own' if finite(home_dead) else 'default',
            'homeFirstJobCount': own_home.get('count') or 0,
            'homeRampMinutes': excursions.ramp_minutes(home)
            if home
            else excursions.NICHE_RAMP_MINUTES,
            'homeFailureChance': excursions.failure_chance(home, None, total, True)
            if home
            else excursions.P_FAIL_RELIABLE,
            'homeUsdPerHour': rounded((x or {}).get('homeUsdPerHour'), 5),
            'homeBasis': (x or {}).get('homeBasis'),
            'floorUsdPerMonth': excursions.floor_usd_per_month(total),
            'memoryGB': total if finite(total) else None,
            'epochsLost': excursions.EPOCHS_LOST,
            'epochsPerMonth': excursions.EPOCHS_PER_MONTH,
            'darkMinutes': excursions.FAIL_DARK_MINUTES,
            'switchCount': switches,
            'since': since,
        }

    def switches(self, account, device, now):
        """(this Mac's solo-model switches in first_request's 30 days, the first one's time)."""
        if not account or not device:
            return 0, None
        try:
            with self.o.h.lock:
                rows = self.o.h.db.execute(
                    'SELECT at,model FROM opt_events WHERE account=? AND device=? '
                    "AND kind='switched' AND at>=? AND at<=? ORDER BY at",
                    (account, device, now - first_request.LOOKBACK_SECONDS, now),
                ).fetchall()
        except Exception:
            return 0, None
        ats = [at for at, model in rows if len(members(model)) == 1]
        return len(ats), ats[0] if ats else None

    def budget(self, now):
        """The restart budget's room for switch-rule trips (guardian_budget.RestartBudget.view):
        {'perHour', 'perDay', 'voluntaryPerDay' (the day less what is kept for repairs),
        'usedHour', 'usedToday', 'left'}, None without it (the public build)."""
        budget = getattr(self.o, 'guardian_budget', None)
        if budget is None:
            return None
        try:
            seen = budget.view(now)
        except Exception:
            log.exception('Restart budget unavailable for the switch rules')
            return None
        limits = seen.get('limits') or {}
        # The restart budget has no daily cap since 1.62.2 (Andrew, Oct 21); the rules' replay and
        # 'left' still plan on TRIPS_PER_DAY trips a day, as the 6 less 2 kept for repairs gave.
        day = voluntary = TRIPS_PER_DAY
        return {
            'perHour': limits.get('hour'),
            'perDay': day,
            'voluntaryPerDay': voluntary,
            'usedHour': seen.get('hour') or 0,
            'usedToday': seen.get('day') or 0,
            'left': max(0, voluntary - (seen.get('day') or 0)),
        }

    def week_series(self, now=None):
        """GET /api/switch-rules/week: {'from', 'step': WEEK_STEP, 'models': {model: [10-minute
        median requests per warm Mac or None (under WEEK_MIN_SAMPLES samples)] x WEEK_BINS},
        'own': week_own's, 'at'}
        for home, every downloaded solo model and every ruled one, ending at the last whole 10
        minutes. Cached WEEK_CACHE_SECONDS."""
        o = self.o
        now = time.time() if now is None else now
        end = int(now // WEEK_STEP) * WEEK_STEP
        start = end - WEEK_BINS * WEEK_STEP
        with o.lock:
            settings = copy.deepcopy(o.state)
            live = copy.deepcopy(o.live) or {}
            raw = copy.deepcopy(o.raw) or {}
        rows = o.candidates({}, {}, live, settings)
        saved = settings_of(settings)
        home = ((settings.get('manager') or {}).get('home') or {}).get('model')
        from model_combinations import selection_key

        current = selection_key(raw.get('advertised_models'))
        models = tuple(
            sorted(
                {r['id'] for r in rows if members(r['id']) == [r['id']] and r.get('downloaded')}
                | set(saved.get('rules') or {})
                | set(default_rules())
                | set(members(home))
                | set(members(current))
            )
        )
        key = (models, int(now // WEEK_CACHE_SECONDS))
        with self.lock:
            if self.week_cache[0] == key:
                return copy.deepcopy(self.week_cache[1])
        samples = capacity_feed.capacity_samples(o.h, list(models), start - 1, end)
        series = {}
        for model in models:
            bins = [[] for _ in range(WEEK_BINS)]
            for at, p, _ in samples.get(model) or ():
                i = int((at - start) // WEEK_STEP)
                if 0 <= i < WEEK_BINS:
                    bins[i].append(p)
            series[model] = [
                round(statistics.median(b), 3) if len(b) >= WEEK_MIN_SAMPLES else None for b in bins
            ]
        value = {
            'from': start,
            'step': WEEK_STEP,
            'models': series,
            'own': self.week_own(live, models, start, end, now),
            'at': now,
        }
        with self.lock:
            self.week_cache = (key, value)
        return copy.deepcopy(value)

    def week_own(self, live, models, start, end, now):
        """{model: [[hour, paid USD, warm hours], ...]} of this Mac's own warm hours in the week
        (expected_pay.hourly over the Manager's evidence, the same minutes Pays now reads), hours
        under WEEK_OWN_MIN_WARM warm left out; {} without the evidence. Display only."""
        auto = getattr(self.o, 'demand_auto', None)
        account, device = (live or {}).get('account', ''), (live or {}).get('device', '')
        if expected_source.expected_pay is None or auto is None or not account or not device:
            return {}
        try:
            earned, _ = auto.evidence(account, device, list(models), now)
        except Exception:
            log.exception('switch rules: own week evidence')
            return {}
        out = {}
        for model in models:
            minutes = (earned.get(model) or {}).get('minutes') or []
            hours = expected_source.expected_pay.hourly(minutes, start, end)
            rows = [
                [h, round(usd, 6), round(warm, 4)]
                for h, (usd, warm) in sorted(hours.items())
                if warm >= WEEK_OWN_MIN_WARM
            ]
            if rows:
                out[model] = rows
        return out

    # -- saving --

    def action(self, data, source='mac'):
        """POST /api/switch-rules {action: 'save', expectedRevision, mode, home?, rules}: saved in
        the optimizer's state (Optimizer.save) as the next revision; Stale (409) when the rules
        changed since the page read them. Returns the new view."""
        if not isinstance(data, dict) or data.get('action') != 'save':
            raise ValueError('Choose Save to keep your switch rules.')
        if set(data) - {'action', 'expectedRevision', 'mode', 'home', 'rules'} or not {
            'expectedRevision',
            'mode',
            'rules',
        } <= set(data):
            raise ValueError('The Manager’s rules are incomplete. Refresh the page and try again.')
        expected = data['expectedRevision']
        if type(expected) is not int or expected < 0:
            raise ValueError('The Manager’s rules are incomplete. Refresh the page and try again.')
        mode, home, rules = validate(data)
        o = self.o
        now = time.time()
        with o.lock:
            before = read(o.state)
            revision = (before or {}).get('revision') or 0
            if expected != revision:
                raise Stale(
                    'Your switch rules changed on another screen. Look at them again, then save.'
                )
            o.state[STATE_KEY] = {
                'version': VERSION,
                'revision': revision + 1,
                'mode': mode,
                'home': home,
                'rules': rules,
                'savedAt': now,
                'source': source if source in SOURCES else 'mac',
            }
            o.save()
            account, device = o.state.get('account', ''), o.state.get('device', '')
        on = sum(1 for r in rules.values() if r['allowed'])
        text = (
            'Manager Switching Rules saved: switching off.'
            if mode == 'off'
            else 'Manager Switching Rules saved: custom rules, %s on.' % ('1 rule' if on == 1 else '%d rules' % on)
        )
        try:
            o.store.event(account, device, now, 'manager', None, text)
        except Exception:
            log.exception('Could not log the switch rules save')
        wake = getattr(getattr(o, 'automatic_control', None), 'wake', None)
        if wake is not None:
            wake.set()
        return self.view(remote=source == 'phone')


# --- the collector's routes -----------------------------------------------------------------------


def attach(optimizer):
    """The collector's switch rules (None if they can't start: the rest of the app keeps
    running). The engine's own RuleData (ManagerControl.rules) when the Manager has one."""
    try:
        data = getattr(getattr(optimizer, 'manager', None), 'rules', None)
        return data if isinstance(data, RuleData) else RuleData(optimizer)
    except Exception:
        log.exception('Switch rules are unavailable')
        return None


def unavailable(remote=False, reason='unavailable'):
    return {
        'available': False,
        'reason': reason,
        'reasonText': PAUSE_TEXT.get(reason),
        'saved': False,
        'mode': 'off',
        'home': None,
        'managerHome': None,
        'homeNow': None,
        'serving': None,
        'rules': {},
        'defaults': default_rules(),
        'revision': 0,
        'savedAt': None,
        'source': None,
        'canManage': False,
        'remote': bool(remote),
        'choices': {
            'grid': list(GRID),
            'holds': list(HOLDS),
            'defaultHold': DEFAULT_HOLD,
            'maxRules': MAX_RULES,
            'windowMinutes': WINDOW_SECONDS // 60,
            'minWindows': MIN_WINDOWS,
            'exitMinutes': EXIT_WINDOWS * WINDOW_SECONDS // 60,
            'backAfterMinutes': WARM_SECONDS // 60,
            'rearmMinutes': REARM_SECONDS // 60,
        },
        'models': [],
        'costInputs': None,
        'budget': None,
        'policy': None,
        'trip': None,
        'holds': {},
        'lastTrip': None,
        'managerLanes': None,
        'pay': None,
        'at': time.time(),
    }


def handle_get(handler, path):
    """GET /api/switch-rules and /api/switch-rules/week on the Mac and the owner's phone (the
    caller checked permitted())."""
    if path not in (PATH, WEEK_PATH):
        return False
    rules = getattr(handler.collector, 'switch_rules', None)
    if rules is None or handler.setup_preview:
        if path == WEEK_PATH:
            handler.respond_json({'from': None, 'step': WEEK_STEP, 'models': {}, 'at': time.time()})
        else:
            reason = 'setup-preview' if handler.setup_preview else 'unavailable'
            handler.respond_json(unavailable(handler.remote_view, reason))
        return True
    try:
        if path == WEEK_PATH:
            handler.respond_json(rules.week_series())
        else:
            handler.respond_json(rules.view(remote=handler.remote_view))
    except Exception as error:
        handler.request_failed(path, error)
    return True


def handle_post(handler):
    """POST /api/switch-rules: the Mac window (its session cookie) or the owner's phone, as the
    model controls: permitted() (owner identity and Origin), this route's X-Bloom-Action, on the
    phone the exact Origin, and a body of at most MAX_BODY bytes."""
    path = urlsplit(handler.path).path
    if path != PATH:
        return False
    rules = getattr(handler.collector, 'switch_rules', None)
    origins = handler.headers.get_all('Origin', [])
    if (
        rules is None
        or handler.setup_preview
        or not handler.session_ok()
        or not handler.permitted()
        or len(origins) > 1
        or handler.headers.get_all('X-Bloom-Action', []) != [ACTION]
        or (handler.remote_view and origins != ['https://' + handler.headers.get('Host', '')])
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(MAX_BODY)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    try:
        handler.respond_json(rules.action(data, 'phone' if handler.remote_view else 'mac'))
    except Stale as error:
        handler.respond_json({'error': str(error), 'code': 'stale'}, 409)
    except (ValueError, TypeError, KeyError) as error:
        handler.respond_refusal(error)
    except Exception as error:
        log.error('Request failed: %s (%s)', path, type(error).__name__)
        handler.respond_json(
            {'error': 'Could not save your switch rules. Look at them again before trying again.'},
            503,
        )
    return True
