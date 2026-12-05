"""The Manager: run the recommended model or your pick, recover instead of pausing.

It decides every automatic move (demand following, its only alternative, was removed in beta 58;
demand_optimizer.view only explains each model for display). The home model went in 1.66
(Andrew, Oct 27: "it should just be recommended model or whatever the user wants"; the plan's
steps 3-4, Oct 29): the model the Manager runs is your pick (a pin or a model you chose on Run,
never switched away from), else Recommended's target (recommend.py: the model expected pay
names for this Mac, moved to only after it leads for 15 minutes, at most twice an hour, with
every voluntary check), else the model serving, else, with nothing serving, a downloaded model
that fits (choose_home). Only your own switch rules (Custom) or your trial leave it and come
back; the evidence, starved-home and Standard lanes went with the home model.

Never a model this Mac can never load (beta 53): one rule, model_fit's (Darkbloom v0.9.17's load
rule), filters every candidate the Manager ranks (ManagerControl.fit -> fit_rows: an unavailable
row in model_fit's words). This Mac's own proof beats it: a model resident here now, or served or
earned here, is never left out; nor one whose size or this Mac's memory is unknown. A pin stays
yours.

A failed automatic switch never pauses: the manager checks whether the target
became ready anyway, else restores the previous model (or the one it runs); after two failed
restores the watchdog's back-off takes over and the user is told. A readiness
watchdog restores the model it runs (or your pick) when no model has been ready for
W = max(10 min, drain deadline + 3 x median load time).
State lives in `optimizer.state['manager']`; Optimizer owns every command.
"""

import copy, logging, math, pathlib, re, statistics, subprocess, threading, time
from datetime import datetime
import bloom_events
import capacity_feed
from cache_recovery import ENABLE_HINT
import excursions
import explore
import fit_proof
import model_fit
import model_names
from model_names import catalog_ids, display_names  # noqa: F401  (manager.display_names)
import model_standing
import move_grade
import recommend
import switch_rules
import unpaid_builds
import wave_check
from model_combinations import (
    PREFIX,
    default_config_path,
    members,
    provider_version,
    selection_key,
    same_selection,
    selection_label,
)
from model_readiness import session_key
from optimizer_store import device_id
from provider_sessions import matching_process, process_identity
from provider_reporting import (
    FAILED_LIFECYCLE,
    FAILED_SWITCH,
    admission_closed,
    admission_failed,
    state_fresh,
)
from demand_targets import GEMMA

# Mixed advertisements earned ~0.46x dedicated gemma in the same hardware cell (Strategy Lab's
# fact check, Oct 1: gemma next to another model gets less work, not none, ~0.53x $/h in-class):
# the stated reason is "earns about half" (hold_error, model_combinations).
SOLO_MODELS = frozenset({GEMMA})
# An exact pair Recommended may weigh (ManagerControl.pair_rows, PR #10 ported to Recommended):
# OptimizerStore's own proof for that pair key (tested: >= 6 ready hours on >= 2 dates in >= 3
# full two-hour blocks; eligible: and >= 20 paid jobs), and most of those minutes with both
# members warm. A pair's minutes count while it is advertised, even with one member still cold,
# so without the warm share a pair that mostly served alone would be priced as a pair.
PAIR_MIN_BOTH_WARM_PERCENT = 90
# The demand-spike lane's saved keys (B14/B40; retired Oct 6, deleted in 58): dropped once (book).
SPIKE_KEYS = ('spikeBars', 'spikeBarsFrom', 'spikeHolds', 'spikesPaused')
HOME_LOOKBACK = 14 * 86400  # history_rates (the excursions' realized rate of the model left)
HOME_MIN_HOURS = 4
# home_rates (this Mac's own pay per model, read by guardian_fit's ranking since the home model
# went): one realized $/ready-hour per 24 h block with >= 1 ready hour of the model, over all the
# evidence the optimizer reads (demand_optimizer.LOOKBACK). Each day weighs the same, so a
# one-day regime (qwen3.5-35b, Sep 9-10: 19 h at $0.22, then ~$0.00) cannot carry a model.
HOME_WINDOW = 30 * 86400
HOME_DAY_SECONDS = 3600
HOME_MIN_DAYS = 3
# Days are local calendar days, not 24 h counted back from now. One stint (ready minutes
# <= 1 h apart) counts as at most one day per full 24 h it spans, so a 26-36 h regime or pin
# is not three days.
HOME_STINT_GAP_SECONDS = 3600
# Macs like yours (NetworkEvidence.dedicated_table): the last 24 h of evidence, ~2 h of 5-minute
# windows on the model and a window in the last hour. Read by fitting_pick (a model that fits
# when nothing serves), darkbloom_setup's default pick and guardian_fit.
NETWORK_HOME_HOURS = 24
NETWORK_HOME_MIN_WINDOWS = 24
NETWORK_HOME_FRESH_SECONDS = 3600
# The bars the retired network home change used, still read by setup's default pick
# (darkbloom_setup.cell_pick) and the catalog watch.
NETWORK_HOME_CHANGE_HOURS = 20
NETWORK_HOME_GAIN = 2.0
# One-sided 90% Student-t quantiles for 1..30 degrees of freedom (days - 1); 1.282 beyond. The
# same 90% level as the network evidence's lower bound.
T90 = (
    3.078, 1.886, 1.638, 1.533, 1.476, 1.440, 1.415, 1.397, 1.383, 1.372,
    1.363, 1.356, 1.350, 1.345, 1.341, 1.337, 1.333, 1.330, 1.328, 1.325,
    1.323, 1.321, 1.319, 1.318, 1.316, 1.315, 1.314, 1.313, 1.311, 1.310,
)  # fmt: skip
# Auto-chosen failed targets: 24 h, then 48 h, then 96 h for repeat failures (PLAN §6.4); a
# model that becomes ready starts over. Manual picks are never blocked.
BLOCK_SECONDS = 86400
BLOCK_MAX_SECONDS = 4 * 86400
HOME_RETRY_SECONDS = 3600  # a failed return home retries after 1 h, 2 h, 4 h ... (<= 24 h)
# A pair Darkbloom refused is served as one model (pair_fallback) and goes back to the pair
# once BloomGauge's memory check fits it again: from 1 h, then 2 h, 4 h ... (<= 24 h) after
# each refusal in the last week.
PAIR_RETRY_SECONDS = 3600
PAIR_RETRY_MAX_SECONDS = 86400
PAIR_REFUSALS_SECONDS = 7 * 86400
# A pair you picked by hand (a Manual set of two) that never loads sends the Mac back to the model
# that was serving before the pick (pick_back), if that is decided within this long after it.
PICK_BACK_SECONDS = 6 * 3600
RETRY_SECONDS = 15 * 60  # a move that could not start (no command sent)
DEFER_RETRY_SECONDS = 60  # a deferred move retries after 1, 2, 4 ... min (<= RETRY_SECONDS)
RESTORE_GRACE_SECONDS = 180  # after a failed switch: does the target become ready anyway?
MEMORY_WAIT_SECONDS = 180  # a pre-warm waiting for memory fails after this; restore follows
OBSERVE_SECONDS = 180  # after launch or wake, readings settle before the watchdog acts
RESTORE_ATTEMPTS = 2  # failed restores before the watchdog's back-off takes over
RESTORE_RETRY_SECONDS = 60
# Darkbloom's daemon-state is rewritten about every 2 s, so a start that failed in its drain may
# be read a moment before the file says the drain timed out: wait up to (TRIES - 1) * SECONDS.
DRAIN_SETTLE_SECONDS = 2
DRAIN_SETTLE_TRIES = 4
TAKEOVER_SECONDS = 3600  # a takeover still waiting for its start (work, a gate) is dropped
RELOAD_DEFERRALS = 5  # watchdog/recovery reloads deferred in a row before a restart is used
# G4 (Oct 14: Darkbloom turned two reloads away with a 503 while 20 of 48 GB were in use, and the
# retries ran on): reloads Darkbloom itself turned away (the endpoint's 429/503 "could not admit
# the warm-up", not BloomGauge's own readiness waits) before a restart is used when BloomGauge's
# memory check says the model fits as it is. A refusal that repeats with room is not a memory
# shortage a retry cures. Short of memory, RELOAD_DEFERRALS holds as before. A refusal counted
# before a drain showed counts for nothing: a drain's 503 is the same 503 (0.9.22: "Provider
# capacity is temporarily unavailable."), see drain_voids_refusals.
RELOAD_REFUSALS = 2
WATCHDOG_MIN_SECONDS = 600
# B21 (Sep 30 01:08, 02:22, 03:36, 04:50): after each idle unload of gemma, daemon-state's load
# error for it was a memory refusal ("Insufficient memory (15.5 GB free, need 23.9 GB) ...")
# and its weights sat in file-backed pages Darkbloom doesn't count as free. The manager waited
# out the watchdog's window (~14 min dark), then its restore cleared the cache and loaded gemma
# at once. Waiting changes nothing there; the cleanup is the fix. So when BloomGauge may clear
# the cache for it (cache_refusal), the first restore goes after this instead of the window.
CACHE_REFUSAL_SECONDS = 30
WATCHDOG_BACKOFF_SECONDS = 1800
# 30 min, 1 h, then every 2 h, sooner after a state change. Two restores per 2 h is in line
# with the one-restart-an-hour App Attest budget (PLAN §6.5 gate 3).
WATCHDOG_BACKOFF_MAX = 2 * 3600
# The grace above is a floor: a failed target gets this Mac's p90 of command -> ready for that
# model (successful switches in 30 days) when there are >= 10 of them (fewer make the p90 just
# the maximum).
GRACE_MIN_SAMPLES = 10
LOAD_SAMPLES = 20  # per model, for the restore grace (load_timed)
LOAD_SECONDS = 90
WAKE_GAP_SECONDS = 90
IDLE_DEFAULT_MINUTES = 60  # Darkbloom's idle-unload default (IdleCommand.swift)
EXCURSION_MAX_MINUTES = 24 * 60  # runaway cap; excursions end on evidence (excursions.end_check)
STOPPED_WINDOW_SECONDS = 20 * 60  # BloomGauge restarts a provider its own command left stopped
# ...and keeps that start owed while a hold (the restart budget, Darkbloom updating itself,
# memory) makes it wait, from the latest hold; after this long it gives up and says so (A2).
STOPPED_OWED_SECONDS = 6 * 3600
STOPPED_GRACE_SECONDS = 90
UNLOADED_RETRY_SECONDS = 5 * 60
# `darkbloom stop` switches the launch agent off first and shows 'draining' a few seconds later,
# so a switch that is off while Darkbloom still takes work is a failed drain only once it has
# stayed off: read off on looks at least AGENT_OFF_LOOK_SECONDS apart, none more than
# AGENT_OFF_GAP_SECONDS after the last (a longer gap is a sleep), across AGENT_OFF_SECONDS.
AGENT_OFF_SECONDS = 3 * 60
AGENT_OFF_LOOK_SECONDS = 30
AGENT_OFF_GAP_SECONDS = 90
# Who closed a provider's admission (a drain or switch that timed out, or a drain nothing
# restarted): only a drain BloomGauge's own command started is repaired (Review A1). While
# BloomGauge runs it sees its own command's drain begin (the pending marker is set); a command
# sent within COMMAND_SLACK_SECONDS before the drain is first seen also explains it. After
# BloomGauge (re)opened, a command up to DRAIN_OWN_SECONDS old does (the CLI drains up to its
# 600-s deadline, then starts for up to 60 s), and a start that failed in this provider session
# up to FAILED_START_OWN_SECONDS old (restore_drained's window).
COMMAND_SLACK_SECONDS = 120
DRAIN_OWN_SECONDS = 600 + 60 + 300
FAILED_START_OWN_SECONDS = 6 * 3600
# A switch BloomGauge sent that it logged as failed but Darkbloom finished within this long (the app
# quit mid-command, Oct 30 10:24 CT): its own move when it lands, never an outside pick.
LATE_FINISH_SECONDS = 30 * 60
# A closed admission that isn't BloomGauge's is said (and told) only after this long: Darkbloom's
# own background drains (a self-update) replace the process right after they finish.
STUCK_GRACE_SECONDS = 3 * 60
# Oct 25 (Andrew: "repair restart waits for quiet, 30 min cap"; replaces the Sep 29 rule that a
# timed-out drain is repaired at once): a repair start sent while the request the drain waited
# for still runs drains behind that request, times out again and spends the restart budget
# (+640 s and +1445 s in the same stuck request). So the repair waits until nothing is in
# flight; after this long from when the failed drain was first seen it goes anyway. The automatic
# Force restart (serving_now.auto_force_seconds: 20 minutes into the request, 26 on Qwen 3.8 27B,
# whose normal full-length answer takes 21) ends such a request before this cap, and
# test_serving_now keeps every model's time inside it.
REPAIR_QUIET_SECONDS = 30 * 60
# MLX memory that means a model is really being loaded, in GB (a load allocates several).
LOADING_ACTIVE_GB = 0.5
BUSY = {'draining', 'switching', 'loading', 'starting', 'restarting', 'verifying', 'preloading'}
PIN_SOURCES = ('manual', 'external')
# Darkbloom's idle timeout unloaded a model that served: base rewards need a loaded model at
# each 5-minute settlement, so it is loaded again at once, at most once an hour per model.
# Darkbloom's default timeout is 60 idle minutes (IdleCommand.swift), so under that default a
# reloaded model cannot be unloaded again sooner; an earlier unload is some other policy, and
# an hourly reload stops the manager from fighting it in a loop.
IDLE_RELOAD_SECONDS = 3600
# A trial you start from the model picker with the Manager on (Andrew, Oct 2: "Try Qwen 3.8 for
# 2 h"): your pick switches as any pick does, then the Manager holds it as an excursion of this
# kind (its normal recovery, the same records and "Last excursion" result) and goes back to the
# home model when the time is up (hours None: until you end it). Evidence never ends it early;
# a failed load or reload does, with the reason in one sentence. Outside the excursion ledger's
# kill switch and lessons (excursions.OWN_EXITS): you chose it, it is not an evidence call.
TRIAL_KIND = 'manual-trial'
TRIAL_HOURS = (1, 2, 4)
# "needed 24.7 GB, 24.6 GB free" from Darkbloom's memory refusal ("Insufficient memory (24.6 GB
# free, need 24.7 GB) to load without evicting resident models").
MEMORY_FIGURES = re.compile(r'([\d.]+)\s*GB free,\s*need\s*([\d.]+)\s*GB', re.I)
# A gentle retry (BK Main, Oct 2, after 10:42): a pick or a trial whose load Darkbloom refused
# for being at most SHORT_RETRY_GB short of memory is loaded once more after
# SHORT_RETRY_SECONDS (memory pressure from another app often passes; Andrew's Qwen 3.8 was
# 0.1 GB short), before BloomGauge goes back. Exactly one retry per pick or trial
# (Optimizer.short_load_retry); a second short failure goes back.
SHORT_RETRY_GB = 1.0
SHORT_RETRY_SECONDS = 60

log = logging.getLogger('bloom.manager')


class Blocked(Exception):
    """A restore precondition failed; nothing was sent."""


class Busy(ValueError):
    """A model change refused only because another one is running. Nothing is wrong: the page
    says what to wait for, and it is not a problem to report (the collector answers 409)."""

    code = 'busy'


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def restore_cache_cause(o, budget, target, live, now):
    """B13: what to add to a restore's "Not enough free memory" when the file cache would have
    covered it and the cleanup is what is missing ('' when memory itself is short)."""
    try:
        could = o.purge_credit(target, live, now, require_permission=False)
        if not (could > 0 and budget['afterUnloadGB'] + could >= budget['requiredGB']):
            return ''
        lead = ' Clearing macOS’s file cache would free enough, but '
        if o.purge_shortfall(target, now):
            return lead + 'a cleanup for it did not free enough a short while ago.'
        if not o.cache_permission_ready():
            return lead + 'automatic cache cleanup is off.' + ENABLE_HINT
    except Exception:
        log.debug('Restore cache cause unavailable', exc_info=True)
    return ''


def restore_cache_blocked(target, purged, skipped):
    """B13: why a restore the cleanup didn't unblock stopped, when memory is what is short."""
    if purged:
        return 'Cleared macOS’s file cache, but there is still not enough free memory to restore %s.' % target
    if skipped:
        text = 'Not enough free memory to restore %s, and the file cache was not cleared (%s).' % (
            target,
            str(skipped).rstrip('.'),
        )
        return text + (ENABLE_HINT if 'cleanup is off' in str(skipped) else '')
    return 'Not enough free memory to restore %s yet.' % target


def enabled(rules):
    return (rules if isinstance(rules, dict) else {}).get('managerStrategy', 1) == 1


def strategy(rules):
    return 'manager' if enabled(rules) else 'legacy'


def active(state):
    return state.get('mode') == 'demand' and enabled(state.get('demandPolicy'))


def readable(text):
    """User-facing text names a pair "a + b", never its internal selection key."""
    if not isinstance(text, str) or PREFIX not in text:
        return text
    return re.sub(re.escape(PREFIX) + r'\[[^\]]*\]', lambda k: selection_label(k.group(0)), text)


def event_text(o, text, model=None):
    """An event or status sentence with models by their display names (beta 57, BK Main): any
    model in Darkbloom's catalog, the event's own model and the home (model_names.event_text: a
    leading "Loading <id>" stays raw; never raises)."""
    if not isinstance(text, str) or not text:
        return text
    catalog = getattr(o, 'catalog', None)
    try:
        home = ((o.state.get('manager') or {}).get('home') or {}).get('model')
    except Exception:  # never fails an event over a name
        home = None
    return model_names.event_text(text, catalog_ids(catalog) | {model, home}, catalog)


def log_event(o, account, device, at, kind, model, text, *rest):
    """o.store.event with the text in display names (event_text: the catalog and the home too;
    the store's own pass, OptimizerStore.event, is idempotent over it)."""
    o.store.event(account, device, at, kind, model, event_text(o, text, model), *rest)


def hold_error(selection):
    """Why the manager can't hold this serving selection, or None: one model, or a pair
    without a solo-only model (SOLO_MODELS). A pair is scored only on its own proven pay
    (ManagerControl.pair_rows); otherwise it is held and restored, never scored."""
    models = members(selection)
    if len(models) == 1 or (len(models) == 2 and not set(models) & SOLO_MODELS):
        return None
    if set(models) & SOLO_MODELS:
        return (
            'Gemma is served alone: next to another model it earns about half as much. '
            'Serve it alone, or a pair without it.'
        )
    return (
        'Automatic control needs one serving model, or a pair without Gemma. Choose it in Manual '
        'on Control → Now.'
    )


def pair_proven(evidence):
    """This Mac's own record for one exact pair key (OptimizerStore.evidence) is proof enough
    for Recommended to weigh that pair: True or False. Never True on missing or odd fields."""
    if not isinstance(evidence, dict):
        return False
    warm = evidence.get('bothWarmPercent')
    return (
        evidence.get('tested') is True
        and evidence.get('eligible') is True
        and finite(warm)
        and warm >= PAIR_MIN_BOTH_WARM_PERCENT
    )


def serving_list(raw):
    """Darkbloom's advertised models as a plain list (a set of 3+ has no selection key)."""
    values = raw.get('advertised_models') if isinstance(raw, dict) else None
    return [v for v in values if isinstance(v, str) and v] if isinstance(values, list) else []


def outside_pool(state, selection):
    """What serves now is one selection the Manager's saved models (state['models']) don't
    include: a model you tried or picked with the Manager off. The Manager runs only its pool
    (in_pool), so turning it on takes over from it, as from a selection it can't hold. False with
    no pool (nothing to leave) or no selection."""
    state = state if isinstance(state, dict) else {}
    pool = [x for x in state.get('models') or [] if isinstance(x, str) and x]
    return bool(selection and pool and not in_pool(selection, pool))


def takeover_target(state, current, rows, advertised=None):
    """Manager takes over from any selection (Andrew, Oct 10: "Should just be able to switch back
    to the manager and it takes over and changes what needs to be changed."; Oct 15, from a trial
    model: "switch to manager … with just two clicks"). For a serving selection the Manager can't
    hold (hold_error: a Gemma pair, a Manual set of 3+) or doesn't keep (outside_pool: a model you
    tried that isn't in its models), the one selection it starts instead, else None: the Manager's
    home when it can hold it and it is available; else a model of what serves now that it can hold
    alone and is in the pool (Gemma for a Gemma pair); else the first available pool model. `rows`:
    Optimizer.candidates; `advertised`: Darkbloom's list (a set of 3+ has no `current`). None for a
    selection it holds."""
    if current and not hold_error(current) and not outside_pool(state, current):
        return None
    state = state if isinstance(state, dict) else {}
    available = {
        r['id']
        for r in rows or []
        if isinstance(r, dict) and isinstance(r.get('id'), str) and r.get('available')
    }
    pool = [x for x in state.get('models') or [] if isinstance(x, str) and x]

    def usable(k):
        return bool(
            isinstance(k, str)
            and k
            and not hold_error(k)
            and all(x in available for x in members(k))
            and (not pool or in_pool(k, pool))
        )

    home = ((state.get('manager') or {}).get('home') or {}).get('model')
    if usable(home):
        return home
    serving = members(current) or [x for x in advertised or [] if isinstance(x, str)]
    for k in sorted(serving, key=lambda x: x not in SOLO_MODELS):  # Gemma first, then as listed
        if usable(k):
            return k
    return next((k for k in pool + sorted(available) if usable(k)), None)


def takeover_text(o, target):
    """The button's sub-line while the Manager takes over: "Switching to Gemma 4 26B alone…"."""
    alone = ' alone' if len(members(target)) == 1 else ''
    return 'Switching to %s%s…' % (model_name(o, target), alone)


def never_reason(selection, never):
    """model_fit's "Too big for this Mac…" when `selection` (a model, or a pair through either of
    its models) can never load on this Mac: `never` is ManagerControl.fit's {model: reason}."""
    never = never or {}
    return next((never[k] for k in members(selection) if never.get(k)), None)


def too_big_text(model, reason, catalog=None):
    """'GPT-OSS 20B is too big for this Mac: loading it needs about 22 GB…': model_fit's
    sentence with the model it is about, by its display name (no dollar amounts in it)."""
    text = readable('%s is %s' % (model, reason[:1].lower() + reason[1:]))
    return display_names(text, [model], catalog)


def never_home(home):
    """model_fit's reason when the home itself can never load here (choose_home's 'neverLoads':
    nothing else qualified), else None."""
    fit = (home or {}).get('neverLoads') or {}
    return fit.get('reason') if fit.get('model') == (home or {}).get('model') else None


def never_line(home):
    """' No other model can run here yet, and GPT-OSS 20B is too big for this Mac: …' when
    the model the Manager runs never loads here (never_home), plus that no smaller model that fits is
    downloaded or, when none in Darkbloom's list does, that (choose_home's 'fits'); else ''."""
    big = never_home(home)
    if not big:
        return ''
    line = ' No other model can run here yet, and %s' % too_big_text(home['model'], big)
    fits = (home.get('neverLoads') or {}).get('fits')
    if fits == 'download':
        line += ' A smaller model that fits isn’t downloaded yet.'
    elif fits == 'none':
        line += ' No model Darkbloom offers fits this Mac.'  # memory, min RAM or capabilities
    return line


def fit_status(home):
    """What a dark Mac's status line (the watchdog's, where a model that never loads keeps it)
    adds: never_line, else ''."""
    return never_line(home or {})


def fit_rows(rows, never, sizes=None):
    """The candidate rows the Manager ranks for home and for moves: each available model in
    `never` unavailable for model_fit's reason and flagged 'neverLoads', and each one in `sizes`
    ({model: weights GB}, model_fit.loads_here) with 'fitsGB' (copies; the rest as they are).
    Every lane already skips an unavailable row, so this is the one filter."""
    never, sizes = never or {}, sizes or {}
    out = []
    for r in rows or []:
        if r.get('available') and never.get(r.get('id')):
            r = {**r, 'available': False, 'reason': never[r['id']], 'neverLoads': True}
        elif r.get('id') in sizes:
            r = {**r, 'fitsGB': sizes[r['id']]}
        out.append(r)
    return out


def in_pool(selection, pool):
    """The plan's model pool includes this selection: a pair counts when both its models do."""
    models = members(selection)
    return bool(selection) and (selection in pool or len(models) == 2 and set(models) <= set(pool))


def pin(model, now, source='manual'):
    return {'model': model, 'source': source, 'at': now, 'failures': 0}


def pinned(home):
    return bool(home and home.get('source') in PIN_SOURCES)


# Beta 59 "Home model" (Andrew, Oct 10: "an option to choose your home model that is separate"):
# the home you chose in Control › Now. Not a pin: the Manager still moves for you (Change model,
# a trip on strong evidence) and comes back to it; Manager off keeps it; 59's pin → Manual move
# never touches it. Only choose_home treats it like a pin: evidence never replaces it.
CHOSEN_SOURCE = 'chosen'


def chosen_home(model, now):
    return {'model': model, 'source': CHOSEN_SOURCE, 'at': now, 'failures': 0}


def held_home(home):
    """The home stands as saved: your pin, or the home model you chose."""
    return bool(home and (pinned(home) or home.get('source') == CHOSEN_SOURCE))


def stale_choice(m):
    """A home you chose before you turned on following Recommended (`m` the manager's state):
    1.65's "Home model", or a pick that turning it on didn't let go of (1.65.1's switch kept it).
    Turning following on is the later word, so it no longer holds (Oct 29: a chosen home from
    Oct 27 kept Follow Recommended from ever moving). A model chosen after that still holds, and
    so does one kept when the upgrade turned following on (by 'upgrade', Andrew Oct 29): only
    your own turning it on lets go."""
    home = m.get('home') if isinstance(m.get('home'), dict) else {}
    rec = m.get('recommended') if isinstance(m.get('recommended'), dict) else {}
    return bool(
        home.get('source') == CHOSEN_SOURCE
        and rec.get('on')
        and rec.get('by') != 'upgrade'
        and finite(rec.get('at'))
        and finite(home.get('at'))
        and rec['at'] > home['at']
    )


def clock(at):
    return datetime.fromtimestamp(at).strftime('%I:%M %p').lstrip('0') if finite(at) else 'later'


def is_trial(excursion):
    """The excursion is a trial you started from the model picker (TRIAL_KIND)."""
    return isinstance(excursion, dict) and excursion.get('kind') == TRIAL_KIND


def trial_key(excursion):
    """The gentle retry's key for this trial (one retry per trial)."""
    return 'trial:%s' % (excursion or {}).get('startedAt')


def trial_until(excursion):
    """When a trial goes back home, or None (until you end it, or not a trial)."""
    if not is_trial(excursion):
        return None
    start, limit = excursion.get('startedAt'), excursion.get('maxMinutes')
    return start + limit * 60 if finite(start) and finite(limit) else None


def hours_text(hours):
    return '1 hour' if hours == 1 else '%g hours' % hours


def model_name(o, model):
    """The catalog's display name ("Qwen 3.8 27B"), else a short id; "a + b" for a pair."""
    if not isinstance(model, str) or not model:
        return 'the model'
    if len(members(model)) > 1:
        return ' + '.join(model_name(o, m) for m in members(model))
    rows = {
        x.get('id'): {'name': x.get('display_name') or x.get('name')}
        for x in (getattr(o, 'catalog', None) or [])
        if isinstance(x, dict)
    }
    return capacity_feed.label(model, rows)


def memory_figures(raw, model):
    """(free GB, needed GB) from Darkbloom's latest memory refusal of `model`, else None."""
    failure = (raw or {}).get('last_model_load_error') if isinstance(raw, dict) else None
    failure = failure if isinstance(failure, dict) else {}
    if failure.get('model') not in (members(model) or [model]):
        return None
    text = ' '.join(str(failure.get(k) or '') for k in ('message', 'reason', 'error'))
    found = MEMORY_FIGURES.search(text)
    if not found:
        return None
    try:
        return float(found.group(1)), float(found.group(2))
    except ValueError:
        return None


def memory_short(raw, model):
    """How many GB Darkbloom's latest load of `model` was short of memory, else None."""
    figures = memory_figures(raw, model)
    return round(figures[1] - figures[0], 2) if figures else None


def load_failure_text(o, raw, model, back_to, again=True, retried=None):
    """One sentence for a pick or trial that Darkbloom couldn't load: "Qwen 3.8 27B couldn't
    reload (needed 24.7 GB, 24.6 GB free), so BloomGauge went back to Gemma 4 26B." The figures
    come from Darkbloom's own memory refusal (daemon-state last_model_load_error) when it is
    about this model; `again`: it had loaded before (a reload). `retried`: the gentle retry
    (Optimizer.short_load_retry) loaded it again and that failed too ('sent'), or memory was
    still short when its minute was up ('short')."""
    failure = (raw or {}).get('last_model_load_error') if isinstance(raw, dict) else None
    failure = failure if isinstance(failure, dict) else {}
    why = ''
    if failure.get('model') in (members(model) or [model]):
        text = ' '.join(str(failure.get(k) or '') for k in ('message', 'reason', 'error'))
        found = MEMORY_FIGURES.search(text)
        if found:
            why = ' (needed %s GB, %s GB free)' % (found.group(2), found.group(1))
        elif 'memory' in text.lower():
            why = ' (not enough free memory)'
    going = back_to and back_to != model
    if retried == 'sent':
        back = '; BloomGauge retried once after a minute, then went back to %s.' % (
            model_name(o, back_to) if going else 'the model that was running'
        )
    elif retried == 'short':
        back = (
            '; after a minute there still wasn’t enough memory, so BloomGauge went back to %s.'
            % (model_name(o, back_to) if going else 'the model that was running')
        )
    else:
        back = ', so BloomGauge went back to %s.' % model_name(o, back_to) if going else '.'
    return '%s couldn’t %s%s%s' % (model_name(o, model), 'reload' if again else 'load', why, back)


def retry_wait_text(o, raw, model, due):
    """While the gentle retry's minute runs: "Qwen 3.8 27B couldn't reload (needed 24.7 GB,
    24.6 GB free). Trying once more at 10:43 AM." """
    return '%s Trying once more at %s.' % (
        load_failure_text(o, raw, model, None).rstrip('.') + '.',
        clock(due),
    )


def end_takeover(m, keep_home=False):
    """A takeover that did not send its start is over (`m` is state['manager'], the caller holds
    the lock): cancelled (Manual, a pause) or expired. Pressing On made its target the home
    (source 'current'; optimizer_control keeps the home it replaced in 'previousHome'): put that
    home back, or none if there was none, unless a pick or anything else has replaced it since
    (BK Main, Oct 13: "only a takeover whose start was sent keeps home = target"). `keep_home`:
    the target serves, or is what the launch settings name."""
    takeover = m.pop('takeover', None)
    if not isinstance(takeover, dict) or keep_home or 'previousHome' not in takeover:
        return
    home = m.get('home') or {}
    if home.get('source') == 'current' and home.get('model') == takeover.get('target'):
        previous = takeover['previousHome']
        if isinstance(previous, dict):
            m['home'] = previous
        else:
            m.pop('home', None)


def release(state):
    """Turning automatic control off releases a pin and any recovery in progress."""
    m = state.get('manager')
    if isinstance(m, dict):
        end_takeover(m)
        if pinned(m.get('home')):
            m.pop('home')
        finish_excursion(m, time.time(), 'automatic control was turned off', 'off')
        for key in (
            'resume',
            'takeover',
            'recovery',
            'watchdog',
            'retryAt',
            'homeRetry',
            'excursion',
            'arming',
            'restoreAt',
            'restoreBlocker',
            'deferred',
            'homeNotice',
            'homeNoticeLast',
        ):
            m.pop(key, None)
        followed = m.get('recommended')
        if isinstance(followed, dict):
            # Your choice to run Recommended stays; its target starts again from what serves when
            # the Manager is next on (recommend.follow), so turning it on moves nothing.
            m['recommended'] = {k: followed[k] for k in ('on', 'at', 'by') if k in followed}


def interrupted(state, pending, now):
    """The app closed mid-switch. Keep automatic control on; recover from what is serving."""
    m = state.setdefault('manager', {})
    # An interrupted restore is the watchdog's again; a demand move gets the recovery check.
    if pending.get('kind') == 'demand' and pending.get('model') and pending.get('previous'):
        m['recovery'] = {
            'failedTarget': pending['model'],
            'previous': pending['previous'],
            'at': now,
            'attempts': 0,
            'interrupted': True,
        }


def start_trial(m, model, trial, now):
    """Your trial's switch landed (caller holds the lock): the Manager holds `model` as an
    excursion of TRIAL_KIND from `trial['from']` until the time is up. Not a pin."""
    finish_excursion(m, now, 'you started a trial', 'manual')
    hours = trial.get('hours') if trial.get('hours') in TRIAL_HOURS else None
    m['excursion'] = {
        'target': model,
        'from': trial.get('from'),
        'startedAt': now,
        'leftAt': trial['at'] if finite(trial.get('at')) else now,
        'kind': TRIAL_KIND,
        'hours': hours,
        'maxMinutes': hours * 60 if hours else None,
        'predictedUsdPerHour': None,
        'reason': 'you started a trial',
        'evidence': trial.get('evidence') if isinstance(trial.get('evidence'), dict) else {},
    }
    if not (m.get('home') or {}).get('model') and trial.get('from'):
        m['home'] = {'model': trial['from'], 'source': 'current', 'at': now}
    if trial.get('ended'):  # End now while its switch still ran: straight back home
        end_excursion_in(m, 'you ended it', now, 'ended')
    for key in ('recovery', 'watchdog', 'retryAt', 'arming'):
        m.pop(key, None)


def resume_manual(state, request_id, model, status, why=None):
    """A manual pick made under the manager ends: it becomes the pin and automatic control
    resumes; a trial's pick starts the trial instead (start_trial), and one that failed is the
    trial's result (`why`: one sentence), with the home model kept."""
    m = state.get('manager') or {}
    resume = m.get('resume') or {}
    if not request_id or resume.get('id') != request_id:
        return False
    m.pop('resume')
    model = model or resume.get('model')
    trial = resume.get('trial') if isinstance(resume.get('trial'), dict) else None
    if trial is not None and model:
        now = time.time()
        if status == 'completed':
            start_trial(m, model, trial, now)
        elif status in ('recovered', 'failed', 'interrupted'):
            # It never became the serving model: no pin, the home model stays, nothing to book.
            # BloomGauge closing mid-switch is 'interrupted', not a failed load.
            hours = trial.get('hours') if trial.get('hours') in TRIAL_HOURS else None
            m['lastExcursion'] = {
                'target': model,
                'from': trial.get('from'),
                'kind': TRIAL_KIND,
                'hours': hours,
                'maxMinutes': hours * 60 if hours else None,
                'startedAt': now,
                'endedAt': now,
                'endCode': 'interrupted' if status == 'interrupted' else 'load-failed',
                'endReason': why or 'it couldn’t start, so BloomGauge kept the model it ran.',
            }
            for key in ('recovery', 'watchdog', 'retryAt'):
                m.pop(key, None)
    elif status in ('completed', 'recovered', 'failed', 'unchanged', 'interrupted') and model:
        m['home'] = pin(model, time.time())
        if status in ('recovered', 'failed'):
            m['home']['failures'] = 1
        for key in ('recovery', 'watchdog', 'retryAt'):
            m.pop(key, None)
        finish_excursion(m, time.time(), 'you picked a model', 'manual')
    state['manager'] = m
    bloom_events.hint('pick-done')
    state['mode'] = 'demand'
    return True


def darkbloom_updating(o, now=None):
    """The optimizer's status line while Darkbloom updates itself (Optimizer.darkbloom_updating:
    the restart budget's update hold, B19), else None."""
    check = getattr(o, 'darkbloom_updating', None)
    text = check(now) if callable(check) else None
    return text if isinstance(text, str) and text else None


def served(raw):
    """Requests this provider session served (the counters restart with the process)."""
    value = (raw.get('stats') if isinstance(raw.get('stats'), dict) else {}).get('requests_served')
    return value if finite(value) and value > 0 else 0


def provider_busy(raw):
    """The provider's own drain, load or switch, whoever started it. 'draining' never ends early."""
    lifecycle = raw.get('lifecycle') if isinstance(raw.get('lifecycle'), dict) else {}
    switch = raw.get('model_switch') if isinstance(raw.get('model_switch'), dict) else {}
    if lifecycle.get('outcome') == 'draining' or switch.get('outcome') == 'draining':
        return 'draining'
    capacity = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
    active = capacity.get('gpu_memory_active_gb')
    if (
        lifecycle.get('outcome') in BUSY
        or switch.get('outcome') in BUSY
        or raw.get('startup_preload_pending_models')
        # An idle unload leaves a few bytes allocated (Sep 29: 0.000005 GB): not a load.
        or (finite(active) and active >= LOADING_ACTIVE_GB and not raw.get('warm_models'))
    ):
        return 'loading'
    return None


def loaded(raw, now):
    """Local proof a model is loaded and accepted, independent of the public roster."""
    from optimizer import drained_idle

    selected = members(selection_key(raw.get('advertised_models')))
    written = raw.get('written_at')
    failure = raw.get('last_model_load_error') or {}
    warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
    return bool(
        selected
        and finite(written)
        and -5 < now - written < 15
        and not drained_idle(raw)
        and not admission_closed(raw)  # a drain that timed out keeps its model, serves nothing
        and (raw.get('trust') or {}).get('status') == 'online'
        and (raw.get('inference_active') is True or all(m in warm for m in selected))
    ), bool(
        selected
        and failure.get('model') in selected
        and finite(failure.get('at'))
        and failure['at'] >= (raw.get('started_at') or 0)
        and failure['model'] not in warm
    )


def closed(raw):
    """Darkbloom takes no work and nothing reopens it by itself: a drain or model switch that
    timed out or failed (provider_reporting.admission_closed), or a drain that finished with no
    start after it (optimizer.drained_idle)."""
    from optimizer import drained_idle

    raw = raw if isinstance(raw, dict) else {}
    return bool(admission_closed(raw) or drained_idle(raw))


def pick_record(origin, now, pick=None):
    """A pick's record (pick_origin, state['pickFrom']) while it can still be used: well formed,
    for `pick` when given, and under PICK_BACK_SECONDS old. Else None."""
    if not isinstance(origin, dict):
        return None
    picked, before = origin.get('pick'), origin.get('from')
    if (
        not picked
        or (pick is not None and picked != pick)
        or not before
        or before == picked
        or not 1 <= len(members(before)) <= 2
        or not finite(origin.get('at'))
        or not 0 <= now - origin['at'] < PICK_BACK_SECONDS
    ):
        return None
    return origin


def pick_origin(raw, models, request_id, now, seen=False, earlier=None):
    """What a Manual set of two models writes down when BloomGauge sends it
    (manual_selection.admit_set, state['pickFrom']): the model or pair Darkbloom was serving at
    that moment, so a pick that never loads can send the Mac back to it (ManagerControl.pick_back).
    Serving: loaded and accepted now, or (`seen`: the manager saw it ready in this provider
    session) resting after an idle unload with no load error. None, with nothing to go back to,
    when the pick changes nothing, the Mac was serving nothing (stopped, drained, a model that
    never loaded), or the pick is not a pair (a list of 3 or more is Darkbloom's own; a restart
    would replace it).

    `earlier`: the record of the pick before this one (pick_record). A pick made while that one
    has not loaded, or the same pair confirmed again, keeps its way back: the Mac has served
    nothing since, so what it served before the first pick is still the model to go back to."""
    raw = raw if isinstance(raw, dict) else {}
    picked = selection_key(models) if isinstance(models, list) else None
    if len(members(picked)) != 2:
        return None
    before = selection_key(raw.get('advertised_models'))
    ready, failed = loaded(raw, now)
    if before and not closed(raw) and (ready or (seen and not failed and state_fresh(raw, now))):
        # Serving now: this pick replaces it (nothing to go back to if it is the pick itself).
        if before == picked:
            return None
        return {'id': request_id, 'at': now, 'pick': picked, 'from': before}
    earlier = pick_record(earlier, now)
    if earlier and before == earlier['pick'] and earlier['from'] != picked:
        return {'id': request_id, 'at': now, 'pick': picked, 'from': earlier['from']}
    return None


def drain_timed_out(before, after, switch=False):
    """A `darkbloom start` that failed in Darkbloom's own drain, not in the start itself: the
    provider session that was running when the command went out (`before`, its session_key)
    still runs, and its daemon-state (`after`) says the CLI's drain timed out (lifecycle
    timedOut: admission closed, the old model still loaded). The target never started, so
    nothing was learned about it. Oct 15: one request outlasted the 600-s drain, and Gemma was
    held back an hour as if its load had failed (hold_target).

    `switch`: the command was `darkbloom switch` (1.64), which keeps the process: its drain ends
    in the daemon-state `model_switch` outcome timedOut (or a failed commit), also with
    admission closed and the old models hosted. A model_switch failure is no start's drain, so
    it counts only for a switch BloomGauge sent."""
    after = after if isinstance(after, dict) else {}
    lifecycle = after.get('lifecycle') if isinstance(after.get('lifecycle'), dict) else {}
    model_switch = after.get('model_switch') if isinstance(after.get('model_switch'), dict) else {}
    timed_out = str(lifecycle.get('outcome')).lower() in FAILED_LIFECYCLE or bool(
        switch and str(model_switch.get('outcome')).lower() in FAILED_SWITCH
    )
    return bool(before and timed_out and session_key(after) == before)


def moved_by_bloomgauge(failure, now):
    """A failed start (lastSwitchFailure) that was the Manager's or the Optimizer's move, not your
    own pick (switching_by). Review Oct 24: 1.64.0 recorded no 'by', so a start that failed
    within FAILED_START_OWN_SECONDS without one counts as the Manager's (a Mac stuck when 1.64.1
    installs still reopens: optimizer.restore_drained, watch)."""
    if not isinstance(failure, dict):
        return False
    if failure.get('live') is True:
        return True  # a live switch of yours that failed in its drain (Optimizer.switch)
    if 'by' in failure:
        return failure['by'] in ('manager', 'optimizer')
    at = failure.get('at')
    return bool(
        failure.get('stage') == 'start' and finite(at) and 0 <= now - at < FAILED_START_OWN_SECONDS
    )


def drain_timed_out_text(target, restoring=False, seconds=None, reopens=None):
    """What a start that failed in Darkbloom's drain says (drain_timed_out); `target` as the
    caller names models (an id is shown by its display name later, readable). One short sentence,
    for the switch card's row as well as the status line (switch_readout.brief). `seconds`: the
    wait that ran out (a live switch's is shorter than a start's). `reopens`: the model Darkbloom
    still serves, which BloomGauge reopens it on once the request it waited for ends (Manual
    after the failed move: optimizer.restore_drained, manual_selection.held_tick)."""
    from optimizer import DRAIN_SECONDS

    if reopens:
        return 'Couldn’t %s %s; Darkbloom reopens on %s when the current request ends.' % (
            'restore' if restoring else 'switch to',
            target,
            reopens,
        )
    return 'A request outlasted Darkbloom’s %d-minute wait, so %s %s never started.' % (
        (seconds or DRAIN_SECONDS) // 60,
        'restoring' if restoring else 'the switch to',
        target,
    )


def provider_request(state, request_id):
    """The action ('provider-stop', 'provider-start', ...) of a model-controls request."""
    for request in (state or {}).get('providerRequests') or []:
        if isinstance(request, dict) and request_id and request.get('id') == request_id:
            return request.get('action')
    return None


def drain_owner(state, raw, now, watching_since=None):
    """Who closed this provider session's admission, judged when BloomGauge sees it draining or
    closed (ManagerControl.note_drain): 'bloomgauge' (its own start, restore, switch or restart,
    or a start you asked for in BloomGauge), 'stop' (Stop in BloomGauge's model controls), or
    None: not BloomGauge (`darkbloom stop` or Darkbloom's Pause, a `darkbloom switch` or start
    in Terminal, Darkbloom itself) or unknown. Review A1: only BloomGauge's own drain is
    repaired; a stop whose drain timed out is never undone.

    `state`: the optimizer's saved state (its pending marker, `providerCommand`: BloomGauge's
    last `darkbloom start`/`stop`, and lastSwitchFailure). `watching_since`: when this app run
    began watching; a command sent before it (BloomGauge was closed while it drained) is
    believed for longer."""
    state = state if isinstance(state, dict) else {}
    raw = raw if isinstance(raw, dict) else {}
    pending = state.get('pending')
    if isinstance(pending, dict) and pending:
        stop = provider_request(state, pending.get('requestId')) == 'provider-stop'
        return 'stop' if stop else 'bloomgauge'
    started = raw.get('started_at')
    command = state.get('providerCommand')
    command = command if isinstance(command, dict) else {}
    at = command.get('at')
    # A command sent before this session started made the session; it didn't drain it.
    if finite(at) and not (finite(started) and at < started - 1):
        live = finite(watching_since) and watching_since <= at
        if 0 <= now - at <= (COMMAND_SLACK_SECONDS if live else DRAIN_OWN_SECONDS):
            return 'stop' if command.get('action') == 'stop' else 'bloomgauge'
    failure = state.get('lastSwitchFailure')
    failure = failure if isinstance(failure, dict) else {}
    failed = failure.get('at')
    if (
        failure.get('stage') == 'start'
        and failure.get('recovery') != 'restored'
        and finite(failed)
        and not (finite(started) and failed < started)
        # Seen while BloomGauge ran, its own drain had the pending marker set.
        and not (finite(watching_since) and watching_since <= failed)
        and 0 <= now - failed <= FAILED_START_OWN_SECONDS
    ):
        return 'bloomgauge'
    return None


def stuck_text(owner, raw):
    """What a closed admission BloomGauge leaves alone means, and what you can do."""
    from optimizer import drained_idle

    if owner == 'stop':
        return (
            'Your Stop didn’t finish: Darkbloom’s drain timed out, so it is still running but '
            'isn’t accepting work. BloomGauge leaves it that way. Use Stop Darkbloom in the '
            'model controls to try the stop again, or pick a model there to start it again.'
        )
    if drained_idle(raw):
        return (
            'Darkbloom finished draining and nothing started it again (not a BloomGauge command), '
            'so it serves nothing. BloomGauge leaves it that way: pick a model in the model '
            'controls, or use Start there, to start it again.'
        )
    return (
        'Darkbloom’s stop, drain or model switch timed out (not a BloomGauge command), so it is '
        'running but isn’t accepting work. BloomGauge leaves it that way: use Stop Darkbloom in '
        'the model controls to try the stop again, or pick a model there to start it again.'
    )


def config_path(home, options):
    """The provider.toml Darkbloom reads: `--config`, else ConfigManager.defaultConfigPath
    (`default_config_path`: 0.9.11 dropped the legacy locations)."""
    paths = [options[i + 1] for i, v in enumerate(options[:-1]) if v in ('--config', '-c')]
    if paths:
        return pathlib.Path(paths[0]).expanduser()
    return default_config_path(home)


def toml_models(home, options):
    """`[backend] enabled_models` from provider.toml as a list, on one line or several
    (TOMLKit wraps long arrays). None when absent or unreadable."""
    try:
        text = config_path(home, options).read_text()
    except (OSError, ValueError):
        return None
    section = ''
    lines = iter(text.splitlines())
    for line in lines:
        line = line.split('#', 1)[0].strip()
        if line.startswith('['):
            section = line.strip('[] ')
        elif section == 'backend' and line.split('=', 1)[0].strip() == 'enabled_models':
            value = line.split('=', 1)[1].strip() if '=' in line else ''
            if not value.startswith('['):
                return None
            while not value.endswith(']'):
                more = next(lines, None)
                if more is None:
                    return None
                value += ' ' + more.split('#', 1)[0].strip()
            return [m.strip().strip('"\'') for m in value[1:-1].split(',') if m.strip()]
    return None


def every_download(home, args):
    """Darkbloom serves every downloaded model by its own setting: provider.toml's `[backend]
    enabled_models = []`, or no such key and a launch agent (`args`: its ProgramArguments,
    with `start`) that names no --model. Darkbloom's launchd child follows the key when it is
    there (StartCommand.swift:58-61), and with no models named serves every downloaded one
    (advertisedModels, Darkbloom.swift:157-164).

    `darkbloom start --model` writes the names it is given into enabled_models, which turns
    "every downloaded model" into a fixed list: a model downloaded later is no longer served.
    So a restart that keeps the same models is a plain `darkbloom restart` here (the launch
    agent and provider.toml as they are), unless the person picked a model in BloomGauge
    (B52, Oct 3). False when the settings can't be read."""
    args = [a for a in args or [] if isinstance(a, str)]
    listed = toml_models(home, args)
    if listed is not None:
        return listed == []
    if 'start' not in args or '--model' in args:
        return False  # not the launch agent's own arguments, or it names its models
    try:
        text = config_path(home, args).read_text()
    except FileNotFoundError:
        return True  # no provider.toml: Darkbloom's defaults (no list)
    except (OSError, ValueError):
        return False
    section = ''
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if line.startswith('['):
            section = line.strip('[] ')
        elif section == 'backend' and line.split('=', 1)[0].strip() == 'enabled_models':
            return False  # the key is there but couldn't be read: not known to be empty
    return True


def toml_selection(home, options):
    """`[backend] enabled_models` from provider.toml. Darkbloom 0.9.10's launchd child
    follows it rather than the launch agent's --model arguments. None when absent."""
    models = toml_models(home, options)
    return None if models is None else selection_key(models)


LIST_MODELS = 3  # a list this long is Darkbloom's own, never a BloomGauge selection (1-2)
INVENTORY_SECONDS = 600  # the local model list's freshness, as the model controls use it


def downloaded_models(o, raw=None, now=None):
    """The ids of the models downloaded on this Mac, or None when that can't be read: the
    Optimizer's `darkbloom models list --json --all` (Optimizer.local, refreshed every 5 minutes
    by Optimizer.refresh), the same scan of the model folder Darkbloom serves from
    (loadRuntimeSnapshot, Darkbloom.swift:120-136). None when it was never read, its last
    refresh failed or it is 10 minutes old (the model controls' rule: manual_selection), or it
    is empty (Darkbloom's scan lists nothing when it can't read the folder:
    ModelScanner+Discovery.swift:63-73). With `raw` (daemon-state), the models Darkbloom
    advertises count too: it picked them from its own scan when it started, so a model
    downloaded since the list was read isn't missed."""
    if o is None:
        return None
    now = time.time() if now is None else now
    try:
        with o.lock:
            rows = list(getattr(o, 'local', None) or [])
            at, error = getattr(o, 'discovery_at', None), getattr(o, 'discovery_error', None)
    except Exception:
        return None
    if error or not finite(at) or not 0 <= now - at < INVENTORY_SECONDS:
        return None
    ids = {r['id'] for r in rows if isinstance(r, dict) and isinstance(r.get('id'), str)}
    ids.discard('')
    if not ids:
        return None
    advertised = raw.get('advertised_models') if isinstance(raw, dict) else None
    return ids | {m for m in advertised or [] if isinstance(m, str) and m}


def many_models(
    home, args, advertised=None, downloaded=None, for_commands=False, least=LIST_MODELS
):
    """How many models Darkbloom runs as a list of its own when that is LIST_MODELS (`least`)
    or more, else 0. The list: provider.toml's `[backend] enabled_models` when it has the key
    (Darkbloom 0.9.10's launchd child serves it), else the launch agent's --model picks (`args`:
    its ProgramArguments, or launch options; a --config there names the provider.toml), else
    `advertised` (daemon-state's advertised_models; None: not counted). BloomGauge's selections
    are one model or a pair (selection_key), so a list like this is the user's: nothing replaces
    it with `darkbloom start --model` unasked (MULTIMODEL-KEEP-EARNING.md, Oct 2).

    `downloaded`: the models downloaded on this Mac (downloaded_models), None when unknown.
    Darkbloom serves only downloaded models: it keeps the listed or --model ones its scan
    found, and an empty enabled_models means every downloaded one (advertisedModels,
    Darkbloom.swift:157-164). So a list counts only its downloaded models (what BloomGauge says
    and keeps warm), and an empty list counts every downloaded model. Unknown, the list counts
    as written (an empty one falls through to `advertised`).

    `for_commands`: the count for anything that could replace the list (a restore, Sign in, the
    Guardian's hold): the list as written or its downloaded models, whichever is more, so a
    list whose other models are still downloading (Darkbloom fetches them) is never shrunk to
    the ones it has (BK Main and BK Guardian, Oct 3)."""
    args = [a for a in args or [] if isinstance(a, str)]
    listed = toml_models(home, args)
    every = listed == [] and downloaded is not None
    if listed is None:
        listed = [args[i + 1] for i, v in enumerate(args[:-1]) if v == '--model']
    # The advertised list counts only when the settings name no model at all: settings that
    # name one or two (e.g. just after Autopilot is turned off, while Darkbloom still
    # advertises its whole list) are a single-model Mac, not a list (BK Guardian, Oct 2).
    if every:
        written = found = downloaded
    elif listed:
        written = listed
        found = listed if downloaded is None else [m for m in listed if m in downloaded]
    else:
        written = found = advertised or []
    count = len({m for m in found if isinstance(m, str) and m})
    if for_commands:
        count = max(count, len({m for m in written if isinstance(m, str) and m}))
    return count if count >= least else 0


def idle_unload_chosen(home, options):
    """The user chose Darkbloom's "free when idle" policy: `idle_timeout_mins` in provider.toml's
    [backend], or (only when the TOML doesn't set it, as Darkbloom's launchd child reads it:
    StartCommand.swift, idleTimeoutPinned) a `--idle-timeout` in the launch agent, other than
    0 ("always ready") and 60. Neither set, or exactly 60, is Darkbloom's default (unload after
    60 idle minutes; `darkbloom start`'s setup writes 60 into provider.toml), which Andrew
    decided (Sep 27) not to treat as a choice: the manager reloads the model. A setting that
    can't be read counts as chosen."""

    def chosen(value):
        try:
            return int(value.strip().strip('"\'')) not in (0, IDLE_DEFAULT_MINUTES)
        except (TypeError, ValueError):
            return True

    flags = [options[i + 1] for i, v in enumerate(options[:-1]) if v == '--idle-timeout']
    fallback = chosen(flags[-1]) if flags else False
    try:
        value = toml_idle(home, options)
    except FileNotFoundError:
        return fallback
    except (OSError, ValueError):
        return True
    return fallback if value is None else chosen(value)


def toml_value(home, options, section_name, name):
    """provider.toml's `[section_name] name` as written (stripped), or None when it isn't set.
    Raises FileNotFoundError without a provider.toml, OSError/ValueError when unreadable."""
    text = config_path(home, options).read_text()
    section = ''
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        if line.startswith('['):
            section = line.strip('[] ')
            continue
        key, _, value = line.partition('=')
        key = key.strip().replace('"', '').replace("'", '').replace(' ', '')
        if (section, key) == (section_name, name) or (
            not section and key == section_name + '.' + name
        ):
            return value.strip()
    return None


def toml_idle(home, options):
    """provider.toml's `[backend] idle_timeout_mins` as written, or None when it isn't set.
    Raises FileNotFoundError without a provider.toml, OSError/ValueError when unreadable."""
    return toml_value(home, options, 'backend', 'idle_timeout_mins')


# Darkbloom 0.10.11 added "me first" (LocalSettings.meFirstEnabled): a Mac started with
# `--local-endpoint` and no `[local] me_first` pauses Darkbloom work while its local API is in
# use, and for 2 minutes after. BloomGauge's own pre-warm is a local API request, so each
# switch paid for itself with 2+ minutes of no network jobs. `--no-me-first` (0.10.11+) saves
# `me_first = false`; an explicit `me_first = true` is the person's choice and stays.
ME_FIRST_VERSION = (0, 10, 11)


def wants_no_me_first(home, options):
    """True when `darkbloom start` with these options should add `--no-me-first`."""
    if '--local-endpoint' not in options or any(
        o in options for o in ('--me-first', '--no-me-first', '--local', '--network')
    ):
        return False
    version = provider_version(home)
    if version is None or version < ME_FIRST_VERSION:
        return False
    try:
        saved = toml_value(home, options, 'local', 'me_first')
    except (OSError, ValueError):
        return False  # unreadable: don't guess
    return saved is None


def start_options(home, options):
    """The launch agent's options to pass to `darkbloom start`, less a stale `--idle-timeout`,
    plus `--no-me-first` where wants_no_me_first says so.

    Launch agents written before Darkbloom 0.8.14 carry `--idle-timeout N`. Its launchd child
    uses that only while provider.toml doesn't set idle_timeout_mins (StartCommand.swift,
    idleTimeoutPinned), but `darkbloom start --idle-timeout N` writes N into provider.toml
    (setIdleUnloadMinutes) and the rebuilt launch agent drops the flag. So the flag is passed
    only while provider.toml has no value (Darkbloom then keeps it there); otherwise it would
    replace the user's `darkbloom idle` choice with the stale value."""
    extra = ['--no-me-first'] if wants_no_me_first(home, options) else []
    if '--idle-timeout' not in options:
        return list(options) + extra
    try:
        pinned = toml_idle(home, options) is not None
    except (OSError, ValueError):
        pinned = False
    if not pinned:
        return list(options) + extra
    kept, i = [], 0
    while i < len(options):
        if options[i] == '--idle-timeout' and i + 1 < len(options):
            i += 2
            continue
        kept.append(options[i])
        i += 1
    return kept + extra


def history_rates(earned, now, exclude=()):
    """Realized $/ready-hour per solo model over 14 days (>= 4 h). `exclude`: [model, start,
    end] windows (excursions) whose minutes do not count."""
    rates = {}
    for model, evidence in (earned or {}).items():
        if len(members(model)) != 1:
            continue
        skip = [(a, b) for m, a, b in exclude if m == model]
        minutes = [
            m
            for m in evidence.get('minutes', [])
            if m.get('at', 0) >= now - HOME_LOOKBACK
            and not any(a <= m.get('at', 0) < b for a, b in skip)
        ]
        seconds = sum(m['seconds'] for m in minutes)
        if seconds >= HOME_MIN_HOURS * 3600:
            rates[model] = {
                'usdPerHour': sum(m['usd'] for m in minutes) * 3600 / seconds,
                'hours': seconds / 3600,
            }
    return rates


def stint_days(ats):
    """Separate days behind these ready-minute times: each stint (minutes <= HOME_STINT_GAP_SECONDS
    apart) counts one day per full 24 h it spans, at least one."""
    count, first, last = 0, None, None
    for at in sorted(ats):
        if last is not None and at - last > HOME_STINT_GAP_SECONDS:
            count += max(1, int((last + 60 - first) // 86400))
            first = None
        first = at if first is None else first
        last = at
    if first is not None:
        count += max(1, int((last + 60 - first) // 86400))
    return count


def local_day(at, span):
    """(ordinal, start, end) of the local calendar day holding `at`; `span` is the last one."""
    if span and span[1] <= at < span[2]:
        return span
    day = datetime.fromtimestamp(at).date()
    start = datetime(day.year, day.month, day.day).timestamp()
    return day.toordinal(), start, datetime.fromordinal(day.toordinal() + 1).timestamp()


def home_rates(earned, now, exclude=()):
    """Home-choice evidence per solo model over HOME_WINDOW: realized $/ready-hour on each local
    calendar day with >= 1 ready hour, their plain mean ('usdPerHour'), the ready hours and days
    behind it, and 'low', a one-sided 90% Student-t lower bound of that mean once there are
    >= 3 such days that are also >= 3 separate days (stint_days) and >= 4 hours (else None).
    `exclude`: [model, start, end] windows (excursions) whose minutes do not count."""
    out = {}
    for model, evidence in (earned or {}).items():
        if len(members(model)) != 1:
            continue
        skip = [(a, b) for m, a, b in exclude if m == model]
        days, span = {}, None
        for x in evidence.get('minutes', []):
            at = x.get('at', 0)
            if at >= now - HOME_WINDOW and not any(a <= at < b for a, b in skip):
                span = local_day(at, span)
                day = days.setdefault(span[0], [0, 0, []])
                day[0] += x['seconds']
                day[1] += x['usd']
                day[2].append(at)
        full = [d for d in days.values() if d[0] >= HOME_DAY_SECONDS]
        if not full:
            continue
        rates = [usd * 3600 / s for s, usd, _ in full]
        mean = sum(rates) / len(rates)
        hours = sum(d[0] for d in full) / 3600
        low = None
        separate = len(rates) >= HOME_MIN_DAYS and (
            stint_days(at for d in full for at in d[2]) >= HOME_MIN_DAYS
        )
        if separate and hours >= HOME_MIN_HOURS:
            t = T90[len(rates) - 2] if len(rates) - 1 <= len(T90) else 1.282
            low = mean - t * statistics.stdev(rates) / math.sqrt(len(rates))
        out[model] = {'usdPerHour': mean, 'hours': hours, 'days': len(rates), 'low': low}
    return out


SAVED_HOME_KEYS = (
    'model', 'source', 'at', 'usdPerHour', 'hours', 'low', 'high', 'providers', 'cell',
    'basis', 'label', 'tier',
)  # fmt: skip


def cell_text(cell):
    """'M5 Pro|48' -> 'M5 Pro 48 GB'; 'M5 Pro|all' -> 'M5 Pro, any memory'."""
    name, _, memory = (cell or '').rpartition('|')
    if name and memory == 'all':
        return '%s, any memory' % name
    return '%s %s GB' % (name, memory) if name and memory else 'this chip and memory'


def load_chance(e):
    """The chance a model loads and serves here if this Mac switches to it: the estimate's
    'loadChance' (ManagerControl.network_evidence, network_view.load_chances), 1 when unknown."""
    share = e.get('loadChance') if isinstance(e, dict) else None
    return share if finite(share) and 0 <= share <= 1 else 1.0


def expected(e):
    """An estimate as a switch here can expect it (b53 load chance; BK Strategy Lab, Oct 3: 48 GB
    Macs see qwen3.6 and gpt-oss pay well while loaded, but load them ~38% of the time): Macs
    like yours earn usd_per_h while it's loaded, so $/h and its lower bound times load_chance."""
    share = load_chance(e)
    if share == 1.0:
        return e
    return {
        **e,
        **{k: e[k] * share for k in ('usd_per_h', 'low') if finite(e.get(k))},
        'loadChance': share,
    }


def with_load_chances(table, chances):
    """A network_home table with this Mac's load chance ({model: share}, NetworkView.load_chances)
    on each estimate of 'models' and 'neighbours' as 'loadChance'; the table as it was without
    any."""
    if not isinstance(table, dict) or not chances:
        return table
    out = dict(table)
    for part in ('models', 'neighbours'):
        rows = table.get(part)
        if isinstance(rows, dict):
            out[part] = {
                k: {**e, 'loadChance': chances[k]}
                if isinstance(e, dict) and k in chances
                else e
                for k, e in rows.items()
            }
    return out


def choose_home(
    m, current, allowed, now, network=None, never=None, fitting=None, estimates=None,
    obtainable=True, stuck=None, unpaid=frozenset(),
):
    """The model the Manager runs (removing the home model, step 4; Andrew, Oct 27: "it should
    just be recommended model or whatever the user wants"): your pick (a pin, or a model you
    chose on Run), else Recommended's target (recommend.follow), else where your trial or a rule
    trip began, else the model serving, else, with nothing serving and no target yet, the
    downloaded model that fits best (fitting_pick: Macs like yours, this class's starting
    estimates, the largest; `network`: its table or () -> it). `allowed`: the plan's available models (ManagerControl.home).
    never: ManagerControl.fit's {model: reason}, the models this Mac can never load (model_fit).
    None of them is chosen but your pick, which is yours and stays; the home then carries
    'neverLoads' {'model', 'reason'} (and 'fits': 'download' | 'none' when no model that fits is
    downloaded: `obtainable` says whether one could be). estimates: () -> {model: $/h}.
    stuck: the model Darkbloom advertises but has not loaded that can't load now
    (ManagerControl.cant_load_now: held back after a failed load, or short of free memory now).
    Like one that never loads, it gives way to the downloaded model that fits, and stays the home
    only when none does (a tester, Nov 12: the watchdog restored a held-back gemma-4-26b four times
    on a 64 GB Mac while a fitting Qwen 3.5 35B A3B sat downloaded). Your pick stays yours.
    unpaid: builds Darkbloom paid nothing for across its network in 7 days (unpaid_builds): never
    Recommended's target, a trip's way back or the model that fits, and the serving one gives way
    to the downloaded model that fits (home 'instead', 'insteadWhy' 'unpaid'; a tester, Nov 8-9:
    the Manager held gemma-4-26b 25 hours with no requests). Your pick stays yours."""
    saved = m.get('home') or {}
    usable = lambda k: (
        isinstance(k, str)
        and k
        and not hold_error(k)
        and not never_reason(k, never)
        and k != stuck
        and k not in (unpaid or ())
    )
    missing = False
    if held_home(saved) and saved.get('model'):
        home = dict(saved)
    else:
        home = recommend.home_of(m.get('recommended'))
        if home and not usable(home.get('model')):
            home = None  # a target this Mac can never load gives way (to a model that fits)
        trip = m.get('excursion') if isinstance(m.get('excursion'), dict) else {}
        if not home and usable(trip.get('from')) and trip.get('target') == current:
            home = {'model': trip['from'], 'source': 'current', 'at': now}
        if not home and usable(current):
            home = {'model': current, 'source': 'current', 'at': now}
        if not home:
            pool = {
                k: w
                for k, w in (fitting or {}).items()
                if k in allowed and len(members(k)) == 1 and usable(k) and not blocked(m, k, now)
            }
            if pool:
                table = network() if callable(network) else network
                best, basis = fitting_pick(pool, table, estimates, now)
                home = {'model': best, 'source': 'fit', 'at': now, 'basis': basis}
                if stuck and current == stuck:
                    home['instead'] = stuck  # keep_fit: Recommended starts again from it
                elif current in (unpaid or ()):
                    if basis == 'network' or UNPAID_MOVE_ON_ROUGH:
                        home.update(instead=current, insteadWhy='unpaid')
                    else:
                        home = {'model': current, 'source': 'current', 'at': now}
            elif current and not hold_error(current):  # e.g. a pair with Gemma: never held
                # Missing only when no model that fits is downloaded (not when those are blocked).
                downloaded = {
                    k for k in (fitting or {}) if k in allowed and not never_reason(k, never)
                }
                home, missing = {'model': current, 'source': 'current', 'at': now}, not downloaded
    if home:
        reason = never_reason(home.get('model'), never)
        if reason:
            home['neverLoads'] = {'model': home['model'], 'reason': reason}
            if missing:
                home['neverLoads']['fits'] = 'download' if obtainable else 'none'
    return home


# A downloaded model that fits, when nothing serves and Recommended names no target yet
# (choose_home; BK Main, Oct 3: "never offer models a Mac can't load"): why it was chosen.
FIT_BASIS = {
    'network': '%s fits this Mac and pays best of your downloaded models on Macs like yours.',
    'estimate': '%s fits this Mac and has the best starting estimate of your downloaded models.',
    'size': '%s is the largest of your downloaded models that fits this Mac.',
}


# Failed loads in a row (blockCounts) after which a held-back model that isn't loaded gives way to
# one that fits (cant_load_now): the in-place load and the watchdog's restart on it.
STUCK_FAILURES = 2

# Why the model Darkbloom advertised gave way to one that fits (choose_home `stuck`, keep_home).
INSTEAD_WHY = {
    'failed': 'didn’t load here (its last load failed), so BloomGauge holds it back for now.',
    'memory': 'needs more free memory than this Mac has now.',
    'unpaid': 'earned nothing anywhere on the Darkbloom network in the last 7 days.',
}

# An unpaid build (unpaid_builds) gives way even when the model that fits is ranked only by this
# class's starting estimates or its size, not by Macs like yours' real pay: the move rests on
# Darkbloom's own paid figures ($0 network-wide for 7 days), so anything that pays beats it.
# False: it stays unless a downloaded model that fits has Macs like yours' real pay.
UNPAID_MOVE_ON_ROUGH = True


def darkbloom_waiting(raw, model):
    """Darkbloom 0.10.12+ waits for memory to load `model`: daemon-state's
    `selected_model_recovery` lists it with a `blocker` ("needs 37.7 GB; 30.1 GB usable") and it
    is not loading now (SelectedModelRecovery.swift). It retries by itself when memory frees.
    Older providers write no such list: False."""
    rows = raw.get('selected_model_recovery') if isinstance(raw, dict) else None
    for row in rows if isinstance(rows, list) else ():
        if (
            isinstance(row, dict)
            and row.get('model') == model
            and isinstance(row.get('blocker'), str)
            and row['blocker'].strip()
            and row.get('loading') is not True
        ):
            return True
    return False


def fit_sentence(subject, basis):
    """Why a last-resort home was chosen, in one plain sentence about `subject` (no $)."""
    return FIT_BASIS.get(basis, '%s is a downloaded model that fits this Mac.') % subject


def fitting_pick(fitting, network, estimates, now):
    """(model, basis): the best of `fitting` ({model: weights GB}). By Macs like yours first (this
    cell's fresh dedicated figures for any of them: the best lower bound, then $/h), else this
    class's starting estimates (`estimates`: () -> {model: $/h}, darkbloom_setup.typical_figures,
    as setup's default pick ranks), else the largest that fits (Darkbloom's default reserve).
    Macs like yours' figures count times their load chance here (expected)."""
    table = network if isinstance(network, dict) else {}
    updated = table.get('updatedAt')
    models = table.get('models') if isinstance(table.get('models'), dict) else {}
    fresh = finite(updated) and -300 <= now - updated <= NETWORK_HOME_FRESH_SECONDS
    rated = {
        k: expected(e)
        for k, e in (models.items() if fresh else ())
        if k in fitting
        and isinstance(e, dict)
        and e.get('source') == 'cell'
        and finite(e.get('usd_per_h'))
    }
    if rated:
        low = lambda k: rated[k]['low'] if finite(rated[k].get('low')) else -math.inf
        return max(rated, key=lambda k: (low(k), rated[k]['usd_per_h'], fitting[k], k)), 'network'
    try:
        figures = estimates() if callable(estimates) else {}
    except Exception:
        log.exception('Starting estimates for the last-resort home failed')
        figures = {}
    figures = {k: v for k, v in (figures or {}).items() if k in fitting and finite(v)}
    if figures:
        return max(figures, key=lambda k: (figures[k], fitting[k], k)), 'estimate'
    return max(fitting, key=lambda k: (fitting[k], k)), 'size'


def admission(row, rules):
    """Why this model cannot be loaded now, or None. Mirrors the legacy memory check."""
    if not row:
        return 'it is not in this Mac’s model list.'
    if not row.get('available'):
        return (row.get('reason') or 'it is not available').rstrip('.') + '.'
    budget = row.get('loadBudget')
    if not budget:
        return 'waiting for memory readings.'
    # reclaimableGB: the one file-cache credit (cache_recovery.file_cache_credit, B38), already 0
    # when it can't be counted for this move (Optimizer.demand_decision).
    credit = budget.get('reclaimableGB') if finite(budget.get('reclaimableGB')) else 0
    extra = fit_proof.headroom(budget, rules['memoryHeadroomGB'])  # none on a proven fit
    if budget['afterUnloadGB'] + max(0, credit) < budget['requiredGB'] + extra:
        return (cache_note(budget) or '') + (
            'waiting for enough free memory (%.1f GB needed, %.1f GB available after unloading).'
            % (
                budget['requiredGB'] + extra,
                budget['afterUnloadGB'] + max(0, credit),
            )
        )
    return None


def cache_note(budget):
    """Why clearing macOS's file cache can't make room for a move now (B38), as the start of a
    sentence, or None: a cleanup for it didn't free enough (no credit until an hour later), or it
    would fit only after clearing but Darkbloom's memory pressure would be too high then or its
    own memory figures disagree with the estimate (Optimizer.demand_decision)."""
    budget = budget or {}
    until = budget.get('cacheShortfallUntil')
    if finite(until):
        return 'clearing macOS’s file cache at %s didn’t free enough memory for it (next try after %s); ' % (
            clock(budget.get('cacheShortfallAt') or until),
            clock(until),
        )
    withheld = budget.get('cacheCreditWithheld')
    if withheld == 'pressure':
        return (
            'it fits only after clearing macOS’s file cache, and memory pressure would then be '
            'too high for Darkbloom’s base reward; '
        )
    if withheld == 'disputed':
        return (
            'it fits only after clearing macOS’s file cache, and Darkbloom’s memory figures don’t '
            'agree with BloomGauge’s estimate yet; '
        )
    return None


def clearing_note(row, rules):
    """' It fits after clearing macOS’s file cache …' when a move fits only because of the
    file-cache credit (the switch clears it first, then measures again), else ''."""
    from cache_recovery import needs_clearing

    budget = (row or {}).get('loadBudget') or {}
    if budget.get('fitsAfterClearing') and needs_clearing(
        budget, budget.get('reclaimableGB'), rules['memoryHeadroomGB']
    ):
        return ' It fits after clearing macOS’s file cache, which BloomGauge does first.'
    return ''


def blocked(m, model, now):
    until = (m.get('blocked') or {}).get(model)
    return until if finite(until) and until > now else None


def end_excursion(state, reason, now, code=None):
    """Ask the manager to bring an active excursion home; the return is a normal move."""
    return end_excursion_in(state.get('manager') or {}, reason, now, code)


def end_excursion_in(m, reason, now, code=None):
    """end_excursion on the manager's own state dict."""
    excursion = (m or {}).get('excursion')
    if excursion and not excursion.get('endReason'):
        excursion.update(endReason=reason, endingAt=now)
        if code:
            excursion['endCode'] = code
    return excursion


def finish_excursion(m, now, reason, code=None):
    """The excursion is over (caller holds the lock): keep a summary, queue it for the
    ledger and hold the model after an early exit or a faded/failed run."""
    excursion = m.pop('excursion', None)
    if excursion:
        record = {
            **{k: v for k, v in excursion.items() if k != 'evidence'},
            'endedAt': now,
            'endReason': excursion.get('endReason') or reason,
            'endCode': excursion.get('endCode') or code or 'returned',
        }
        m['lastExcursion'] = record
        if explore.is_explore(excursion):
            bloom_events.emit(
                'explore.end',
                model=excursion.get('target'),
                previous=excursion.get('from'),
                result=(record.get('endCode') or '').replace('explore-', '') or None,
                minutes=round((now - excursion.get('startedAt', now)) / 60),
            )
        excursions.finished(m, excursion, record, now)
        switch_rules.finished(m, excursion, record, now)  # a rule's re-arm hold (beta 52)


def excursion_end(state, excursion, now, context):
    """(code, reason) when an active excursion should end, else None."""
    if excursion.get('endReason'):
        return excursion.get('endCode') or 'requested', excursion['endReason']
    if is_trial(excursion):
        # Your trial: only its time (or End now, a failed load, Off, a pick) ends it; never
        # the evidence lanes' exits, nor the 24-hour cap when you chose "until I stop".
        until = trial_until(excursion)
        if until is not None and now >= until:
            hours = excursion['maxMinutes'] / 60
            return 'time-up', 'its %s %s up' % (hours_text(hours), 'is' if hours == 1 else 'are')
        return None
    if explore.is_explore(excursion):
        # The Manager's own trial of an unproven model (explore.py): only its own clock ends it.
        return explore.end_check(
            excursion, (context or {}).get('exploreJobs'), (context or {}).get('recommended'), now
        )
    limit = excursion.get('maxMinutes')
    limit = limit if finite(limit) else EXCURSION_MAX_MINUTES
    if now - excursion.get('startedAt', now) >= limit * 60:
        return 'max-duration', 'it reached its %s safety limit' % (
            '%d-minute' % limit if limit % 60 else '%d-hour' % (limit // 60)
        )
    end = drought_end(excursion, context)
    if not end:  # your switch rule's trip: back below its point, or the rule turned off
        end = switch_rules.end_check(state, excursion, now, context)
    if not end and excursion.get('kind') != switch_rules.KIND:
        # A trip of a lane removed with the home model (the evidence or starved-home lane, saved
        # by an older build): it comes back now.
        end = {'code': 'retired', 'reason': 'that kind of trip was removed in 1.66'}
    if isinstance(end, dict) and end.get('reason'):
        return end.get('code') or 'other', end['reason']
    if isinstance(end, str) and end:
        return 'other', end
    return None


def drought_end(excursion, context):
    """{'code': 'class-drought', 'reason'} when the stall ladder finds a class drought on the
    excursion's model (stall_control.StallControl.drought, b53: Macs like this one loaded on it
    get no work either while its demand is high), else None. Your trial never ends this way."""
    d = (context or {}).get('drought')
    target = excursion.get('target')
    if not isinstance(d, dict) or not d.get('model') or not target:
        return None
    if not set(members(d['model']) or [d['model']]) & set(members(target) or [target]):
        return None
    return {
        'code': 'class-drought',
        'reason': 'Macs like this one get no work on it either while its load is high',
    }


def trial_reason(trial, end, why, current, home, now):
    """What the Manager says during your trial (decide): trying it and until when; ending it
    and why; or why home must wait."""
    until = trial_until(trial)
    if not end:
        return (
            'Trying %s, as you asked. Back to %s at %s.' % (current, home, clock(until))
            if until is not None
            else 'Trying %s until you end it. %s is the Manager’s model.' % (current, home)
        )
    code, text = end
    over = (
        text if code == 'load-failed' else 'The trial of %s is over: %s.' % (current, text)
    ).rstrip('.') + '.'
    if why:
        return '%s %s must wait: %s' % (over, home, why)
    return over if code == 'load-failed' else '%s Returning to %s.' % (over, home)


def proposal_error(proposal, context, now):
    home = context['home']['model']
    target = proposal.get('target') if isinstance(proposal, dict) else None
    if not isinstance(target, str) or len(members(target)) != 1 or target == home:
        return 'invalid'
    if not isinstance(proposal.get('reason'), str) or not finite(
        proposal.get('predictedUsdPerHour')
    ):
        return 'invalid'
    if context['blocked'].get(target):
        return 'blocked'
    return admission(context['rows'].get(target), context['rules'])


def wave_hold(context, home, current):
    """wave_check's row for home when the Manager should not go back to it yet, else None: home is
    in a small-request wave on this Mac's class (context['waves'], network_view.waves for the
    class: ManagerControl.decide; Standard's payNow carried them until 1.66), the Mac serves another
    model that is in none, and home is not your pin. Oct 24 04:19Z: a restart left the Mac on
    another model and the Manager moved it back to Gemma at 14 tokens out a request against a
    usual 112; the pay rule then had to wait out the minimum run to leave again."""
    if pinned(home) or not isinstance(current, str) or not current:
        return None
    waves = context.get('waves')
    name = (home or {}).get('model')
    if not wave_check.on(waves, name) or wave_check.on(waves, current) or current == name:
        return None
    return wave_check.entry(waves, name)


def decide(decision, state, context, now):
    """Pure: the manager's target, kind and reason over demand_optimizer.view's display.
    Never mutates its inputs. The target is the model the Manager runs (choose_home, then
    ManagerControl.follow): Recommended's target, moved to with kind 'recommend' (every voluntary
    check, never the fast lane), or your pick, held and restored with kind 'home'. A trip leaves
    only on your own switch rules (Custom) or your trial, and comes back to it."""
    m = state.get('manager') or {}
    rules, home, current = context['rules'], context['home'], context['current']
    excursion = m.get('excursion') if (m.get('excursion') or {}).get('target') == current else None
    target = kind = proposal = end = None
    evaluation = excursions.evaluate(state, context, now)  # display only (standing, evidence)
    # Your switch rules (beta 52; Standard retired with the home model: Custom only).
    ruling = switch_rules.evaluate(state, context, evaluation, now)
    action = 'hold'
    trial = excursion if is_trial(excursion) else None
    if trial and not home and trial.get('from'):
        home = {'model': trial['from'], 'source': 'current'}  # your trial goes back where it began
    name = (home or {}).get('model')
    # Recommended names single models and exact pairs with their own proven pay (pair_rows); a
    # serving pair it started from without that is only the model it ran.
    follow = (home or {}).get('source') == recommend.SOURCE and (
        len(members(name)) == 1 or ((context.get('rows') or {}).get(name) or {}).get('pair') is True
    )
    held = held_home(home)
    # What the Manager calls the model it runs, in its sentences.
    called = (
        'your pick'
        if held
        else 'the recommended model'
        if follow
        else 'the model that fits'
        if (home or {}).get('insteadWhy') == 'unpaid'
        else 'the model it ran'
    )
    if decision.get('controlError'):
        reason = decision['controlError']
    elif not home:
        reason = (
            'No model to run yet: none is serving, and no downloaded model is known to fit this '
            'Mac. Holding the current model.'
        )
    elif excursion:
        end = excursion_end(state, excursion, now, context)
        why = end and (
            admission(context['rows'].get(name), rules)
            or retry_hold(m, name, now)
            or move_hold(m, now)
        )
        if explore.is_explore(excursion) and end and end[0] == 'explore-kept':
            action = 'end-excursion'  # no move: Recommended keeps it (remember() saves that)
            reason = 'Keeping %s after its trial hour: %s.' % (current, end[1])
        elif explore.is_explore(excursion) and not end:
            action = 'excursion'
            reason = 'Trying %s for an hour: %s. Back to %s at %s unless it keeps the lead.' % (
                current,
                excursion.get('reason') or 'no Mac like yours has real pay for it',
                name,
                clock(excursion.get('startedAt', now) + explore.TRIAL_MINUTES * 60),
            )
        elif trial:
            reason = trial_reason(trial, end, why, current, name, now)
            if end and not why:
                target, kind, action = name, 'home', 'end-excursion'
                reason += clearing_note(context['rows'].get(name), rules)
            elif not end:
                action = 'excursion'
        elif end and not why:
            target, kind, action = name, 'home', 'end-excursion'
            reason = 'Ending the excursion to %s (%s). Returning to %s %s.' % (
                current,
                end[1],
                called,
                name,
            ) + clearing_note(context['rows'].get(name), rules)
        elif end:
            reason = 'The excursion to %s is over (%s), but %s %s must wait: %s' % (
                current,
                end[1],
                called,
                name,
                why,
            )
        else:
            action = 'excursion'
            reason = 'Excursion to %s: %s' % (
                current,
                excursion.get('reason') or 'your switch rule.',
            ) + switch_rules.stay_note(excursion, context, now)
    elif current != name:
        failed = home.get('failedAt')
        why = admission(context['rows'].get(name), rules) or retry_hold(m, name, now)
        fallback = m.get('pairFallback') or {}
        if fallback.get('pair') == name and fallback.get('solo') == current:
            reason = (
                '%s doesn’t fit in memory right now, so %s serves alone. BloomGauge goes back '
                'to the pair once there is room (checking from %s).'
                % (name, current, clock(fallback.get('retryAt') or now))
            )
        elif failed:
            reason = (
                'Your pick %s could not be restored, so %s keeps serving. Pick it again to retry.'
                % (name, current or 'the current model')
            )
        elif finite(m.get('retryAt')) and m['retryAt'] > now:
            reason = 'The last move could not start. Moving to %s %s after %s.' % (
                called,
                name,
                clock(m['retryAt']),
            )
        elif why:
            reason = 'Waiting to move to %s %s: %s' % (called, name, why)
        elif wave_hold(context, home, current):
            w = wave_hold(context, home, current)
            reason = (
                'Holding %s: %s %s is in a near-zero pay wave on Macs like yours (%d '
                'tokens out a request against a usual %d). Moving once that pay wave ends.'
                % (
                    current,
                    called,
                    name,
                    round(w.get('completion') or 0),
                    round(w.get('usual') or 0),
                )
            )
        elif home.get('insteadWhy') == 'unpaid' and current == home.get('instead'):
            # It serves but earns nothing anywhere: a voluntary move with every check (minimum
            # run, confirmation, restart budget, battery and heat), never the restores' fast lane.
            target, kind, action = name, recommend.KIND, 'move'
            reason = 'Moving to %s: %s %s' % (
                name,
                current,
                INSTEAD_WHY['unpaid'],
            ) + clearing_note(context['rows'].get(name), rules)
        elif held or home.get('source') == 'fit':
            # Your pick, or a model that fits with nothing serving: the fast lane, as restores.
            target, kind, action = name, 'home', 'return-home'
            reason = (
                'Returning to your pick %s.' % name
                if held
                else 'Moving to %s: %s' % (name, fit_sentence('it', home.get('basis')))
            ) + clearing_note(context['rows'].get(name), rules)
        else:
            target, kind, action = name, recommend.KIND, 'move'
            reason = 'Moving to %s %s%s.' % (called, name, follow_pay(home)) + clearing_note(
                context['rows'].get(name), rules
            )
    elif held:
        reason = 'Holding your pick %s. BloomGauge will not switch away from it' % name
        big = never_home(home)
        reason += ', though %s' % too_big_text(name, big) if big else '.'
    else:
        reason = (
            'Running the recommended model %s%s.' % (name, follow_pay(home)) + lead_note(context, now)
            if follow
            else 'Running %s until a model is recommended.' % name
        )
        if not home.get('notice') and never_line(home):
            reason += never_line(home)
        if (
            switch_rules.settings_of(state).get('mode') == 'custom'
            and not (finite(m.get('retryAt')) and m['retryAt'] > now)
        ):
            # Your own switch rules still leave from it and come back (decision 2, Oct 27).
            proposal = switch_rules.propose(state, context, ruling, now)
            if proposal is not None and not proposal_error(proposal, context, now):
                target, kind, action = proposal['target'], 'excursion', 'excursion'
                reason = 'Excursion to %s: %s' % (target, proposal['reason']) + clearing_note(
                    context['rows'].get(target), rules
                )
            else:
                proposal = None
                reason += switch_rules.note(ruling, context)
        if (
            proposal is None
            and follow
            and not (finite(m.get('retryAt')) and m['retryAt'] > now)
            and not m.get('recovery')
        ):
            # Capped exploration (explore.py, Oct 30): now and then, a model nobody like this Mac
            # has real pay for, for an hour.
            proposal = explore.propose(
                m,
                context.get('recommended'),
                current,
                (home or {}).get('usdPerHour'),
                now,
                context.get('exploreAssignment'),
            )
            if proposal is not None and not proposal_error(proposal, context, now):
                target, kind, action = proposal['target'], 'excursion', 'excursion'
                reason = 'Trying %s for an hour: %s.' % (target, proposal['reason']) + (
                    clearing_note(context['rows'].get(target), rules)
                )
            else:
                proposal = None
    for selection in {name, current} - {None}:
        if len(members(selection)) == 2:  # a held pair reads "a + b", not its internal key
            reason = reason.replace(selection, selection_label(selection))
    reason = readable(reason)  # and a pair Recommended names (lead_note): "a + b" too
    # Display names, never raw ids (beta 56 glossary): "Holding home model Gemma 4 26B".
    named = {name, current, target, *context.get('rows', {})} - {None}
    catalog = [*(context.get('catalog') or ()), *context.get('rows', {}).values()]
    reason = display_names(reason, named, catalog)
    if end:  # the trip's end reason is saved and shown too (excursionEnd, endReason)
        end = (end[0], display_names(end[1], named, catalog), *end[2:])
    result = dict(decision)
    following = context.get('following') or {}
    if following.get('state') is not None:
        result['followState'] = copy.deepcopy(following['state'])  # remember() keeps it
    result.update(
        target=target,
        kind=kind,
        reason=reason,
        sourceAt=now if target else None,
        manager=view(
            state,
            context,
            now,
            action,
            reason,
            proposal,
            evaluation=evaluation,
            end=end,
            ruling=ruling,
        ),
    )
    return result


def _event_word(text):
    """An evidence word as an event code: 'no home' -> 'no-home', 'under 1.5× home' ->
    'under-1.5x-home'. bloom_events turns anything off its list into 'other'."""
    if not isinstance(text, str):
        return None
    return '-'.join(text.lower().replace('×', 'x').split())


_last_decision = None  # (action, current, target, gate) last written by note_decision


def _event_model(key):
    """A model or pair key as bloom_events can write it: a pair ('@combo:[...]') as its two
    names after any repo prefix, joined by + ('gemma-4-26b+Qwen3.5-9B'). bloom_events drops a
    result it can't write (over 64 characters)."""
    if not isinstance(key, str):
        return None
    parts = members(key)
    if len(parts) < 2:
        return key
    return '+'.join(str(p).rsplit('/', 1)[-1] for p in parts)


def note_hold(model, kind, minutes, count):
    """A failed load held `model` back (manager.hold; Andrew, Nov 2: track what the Manager
    does): what was held (kind), for how many minutes, the failures in a row. Log only."""
    try:
        bloom_events.emit(
            'manager.hold', model=_event_model(model), kind=kind, minutes=minutes, count=count
        )
    except Exception:
        log.debug('Hold event failed; it only logs', exc_info=True)


def note_decision(current, result, recommended=None):
    """Write the decision to the event log when it changes (manager.decide), with each model it
    weighed (manager.weigh). Log-only: never raises, never changes the decision. A move to
    Recommended's model logs Recommended's own gain over what serves (`gainPercent`, None when
    the serving model's figure is 0); the evidence rows priced only the retired evidence lane, so
    every Recommended move logged gain=0 (Oct 30)."""
    try:
        view = result.get('manager') or {}
        evidence = view.get('evidence') or {}
        rows = [r for r in evidence.get('rows') or () if isinstance(r, dict)][:10]
        pay = {r.get('model'): r.get('usdPerHour') for r in rows}
        target = result.get('target')
        # Home's predicted $/h: the evidence's own figure, else the row marked home.
        home = evidence.get('homeUsdPerHour')
        if not finite(home):
            home = next((r.get('usdPerHour') for r in rows if r.get('why') == 'home'), None)
        gain = None
        found = recommended if isinstance(recommended, dict) else {}
        if target and target != current and target == found.get('model'):
            gain = found.get('gainPercent') if finite(found.get('gainPercent')) else None
        elif target and target != current and finite(pay.get(target)) and finite(home) and home > 0:
            gain = max(0.0, (pay[target] / home - 1) * 100)
        global _last_decision
        key = (view.get('action'), current, target, evidence.get('gate'))
        if key == _last_decision:
            return  # gain and pay move every tick; only a new decision is written
        _last_decision = key
        bloom_events.emit(
            'manager.decide',
            action=view.get('action'),
            **{'from': _event_model(current)},
            to=_event_model(target),
            gate=_event_word(evidence.get('gate')),
            gain=gain,
            weighed=len(rows),
            quiet=found.get('quiet') if isinstance(found.get('quiet'), bool) else None,
        )
        for r in rows:
            usd, ratio = r.get('usdPerHour'), r.get('ratio')
            bloom_events.emit(
                'manager.weigh',
                model=_event_model(r.get('model')),
                pay=usd * 10000 if finite(usd) and usd >= 0 else None,  # hundredths of a cent an hour
                ratio=ratio * 100 if finite(ratio) and ratio >= 0 else None,
                why=_event_word(r.get('why')),
            )
    except Exception:
        log.debug('Decision event failed; it only logs', exc_info=True)
def follow_pay(home):
    """" (about $0.020/h here: your recent pay)" for the Manager's sentences while it follows
    Recommended, or "" without an estimate."""
    usd = (home or {}).get('usdPerHour')
    if not finite(usd):
        return ''
    label = (home or {}).get('label')
    return ' (about $%.3f/h here%s)' % (usd, ': ' + label.lower() if label else '')


def lead_note(context, now):
    """The sentence after "Running the recommended model X." while another model leads: when the
    Manager moves to it, or why it doesn't yet; "" without one."""
    state = (context.get('following') or {}).get('state') or {}
    lead = recommend.follow_view(state, now).get('lead')
    if not lead or not lead.get('model'):
        return ''
    model = lead['model']
    if lead.get('waiting') == 'limit':
        return ' %s is now recommended, but the Manager already moved twice this hour.' % model
    if lead.get('waiting') == 'back':
        return ' %s is now recommended, but the Manager left it under 30 minutes ago.' % model
    return (
        ' %s is now recommended. If it stays ahead until %s, the Manager moves to it after its '
        'usual checks.' % (model, clock(lead.get('until')))
    )


def excursion_view(excursion, context):
    """The saved excursion plus its running realized $/h (the early-exit measure: wall clock
    since the start + 10 min, credits of the last 2 min excluded; null until 10 min count)."""
    if not isinstance(excursion, dict):
        return None
    out = copy.deepcopy(excursion)
    active = (context.get('excursions') or {}).get('active') if isinstance(context, dict) else None
    active = active if isinstance(active, dict) and active.get('model') == out.get('target') else {}
    realized = active.get('realizedUsdPerHour')
    out['realizedUsdPerHour'] = round(realized, 5) if finite(realized) else None
    if is_trial(out):
        # Your trial: when it goes back, and what home would likely have paid meanwhile.
        home = (active.get('home') or {}).get('usdPerHour')
        out['until'] = trial_until(out)
        out['homeUsdPerHour'] = round(home, 5) if finite(home) else None
    if out.get('kind') == switch_rules.KIND:  # your switch rule's trip: the rule it went on
        out['rule'] = copy.deepcopy((out.get('evidence') or {}).get('rule'))
    return out


def control_summary(state, decision, watchdog, now):
    """Compact manager status for the 3-second control poll (optimizer_control.projection).

    decision  the latest background decision (optimizer.last_demand_decision) or None; its
              action, reason and realized pay are used while fresh (<= 60 s) and about the
              serving model. While no model is ready the watchdog's reason wins.
    """
    m = state.get('manager') or {}
    home = m.get('home') or {}
    if not held_home(home):
        home = recommend.home_of(m.get('recommended')) or home  # the card's home: the target
    view = (decision or {}).get('manager') or {}
    at = (decision or {}).get('at')
    fresh = bool(view) and finite(at) and -5 <= now - at <= 60
    dark = watchdog or {}
    out = {
        'at': at if fresh else None,
        'active': active(state),
        'home': home.get('model'),
        'homeSource': home.get('source'),
        'homeNotice': None,  # retired with the home model; kept one release for older pages
        'pinned': pinned(home),
        # A pick made under the manager, switching now: it becomes the pin and the manager
        # resumes when the switch ends (resume_manual). Meanwhile the mode reads 'observe'.
        'pick': (m.get('resume') or {}).get('model')
        if enabled(state.get('demandPolicy'))
        else None,
        # The pick is a trial ("Try X for 2 h"): its hours (0 until you end it), else absent.
        **(
            {'pickTrialHours': (m['resume']['trial'].get('hours') or 0)}
            if enabled(state.get('demandPolicy'))
            and isinstance((m.get('resume') or {}).get('trial'), dict)
            else {}
        ),
        'action': view.get('action') if fresh else None,
        'reason': view.get('reason') if fresh else None,
        'watchdog': {'darkSince': dark.get('darkSince'), 'reason': dark.get('reason')}
        if finite(dark.get('darkSince'))
        else None,
        'recovery': {
            k: m['recovery'].get(k) for k in ('failedTarget', 'previous', 'at', 'attempts')
        }
        if isinstance(m.get('recovery'), dict)
        else None,
        # Taking over from a selection it couldn't hold (takeover_target): the Mode button's
        # sub-line ("Switching to Gemma 4 26B alone…") until the target serves. Absent otherwise.
        **(
            {'takeover': {k: m['takeover'].get(k) for k in ('target', 'detail', 'at')}}
            if isinstance(m.get('takeover'), dict) and active(state)
            else {}
        ),
        'excursion': None,
        'arming': None,
    }
    if out['watchdog']:
        out['action'], out['reason'] = 'recover', out['watchdog']['reason'] or out['reason']
    excursion = m.get('excursion')
    if isinstance(excursion, dict) and excursion.get('target'):
        shown = view.get('excursion') if fresh else None
        same = isinstance(shown, dict) and shown.get('target') == excursion['target']
        out['excursion'] = {
            'target': excursion['target'],
            'startedAt': excursion.get('startedAt'),
            'predictedUsdPerHour': excursion.get('predictedUsdPerHour'),
            'realizedUsdPerHour': shown.get('realizedUsdPerHour') if same else None,
            'endReason': excursion.get('endReason'),
        }
        if excursion.get('kind'):  # 'spike', 'starved-home' (that lane's), 'rule' or your trial
            out['excursion']['kind'] = excursion['kind']
        if excursion.get('kind') == switch_rules.KIND:  # "Your rule: Qwen 3.8 at 1.4, back below 1"
            evidence = excursion.get('evidence') or {}
            out['excursion'].update(
                {'from': excursion.get('from'),
                 'rule': copy.deepcopy(evidence.get('rule')),
                 # 'pay' (Standard: pay now) or 'load' (a load point), and for 'pay' the two rates
                 # the decision compared; the notice names them (predictedUsdPerHour is home's).
                 'test': evidence.get('test'),
                 'payUsdPerHour': evidence.get('payUsdPerHour'),
                 'homePayUsdPerHour': evidence.get('homePayUsdPerHour')}
            )  # fmt: skip
        if is_trial(excursion):  # the banner: back home at `until` (None: until you end it)
            out['excursion'].update(
                {'from': excursion.get('from'), 'maxMinutes': excursion.get('maxMinutes'),
                 'until': trial_until(excursion)}  # fmt: skip
            )
    arming = view.get('arming') if fresh else None
    if isinstance(arming, dict) and arming.get('model'):
        out['arming'] = {
            k: arming.get(k)
            for k in ('model', 'checks', 'needed', 'checkSeconds', 'neededSeconds', 'since')
        }
    rules = switch_rules.summary(state)
    if rules is not None:  # who decides (Switch rules, beta 52); absent without saved rules
        out['rules'] = rules
    # Settings → Let the Manager try new models (explore.py): on/off, the next trial, the trial now.
    out['explore'] = explore.view(m, m.get('excursion'), now)
    return out


def change_busy(state, then):
    """The refusal while a model change runs (a pick under the manager, a running or queued
    switch), else None. `then`: what to do after it ("release the pin")."""
    m = state.get('manager') or {}
    if m.get('resume') or state.get('requestedModel') or state.get('pending'):
        return Busy('Wait for the current model change to finish, then %s.' % then)
    return None


def unpin(state, now):
    """Let go of your pick under the manager (caller holds the lock): a pin or a model you chose
    on Run. The Manager runs Recommended again, starting from what serves (recommend.follow), so
    nothing moves at once. Returns the released model."""
    if not active(state):
        raise ValueError('Turn the manager on before releasing a pinned model.')
    m = state.setdefault('manager', {})
    home = m.get('home') or {}
    if not held_home(home):
        raise ValueError('No model is your pick; the Manager already runs Recommended.')
    busy = change_busy(state, 'release the pin')
    if busy:
        raise busy
    m.pop('home')
    for key in ('homeRetry', 'retryAt'):
        m.pop(key, None)
    m['lastAction'] = {'action': 'unpin', 'model': home.get('model'), 'at': now, 'success': True}
    state.pop('demandProposal', None)
    return home.get('model')


def typical_load(state, model, now, samples=3):
    """The median seconds this Mac took to get `model` ready after its start command (load_timed),
    over the last 30 days, once there are `samples`; else None. Shown as "ready in about N min"."""
    loads = (state.get('manager') or {}).get('loadSeconds')
    rows = loads.get(model) if isinstance(loads, dict) else None
    values = [
        r[1]
        for r in rows or []
        if isinstance(r, list)
        and len(r) == 2
        and finite(r[0])
        and 0 <= now - r[0] < HOME_WINDOW
        and finite(r[1])
        and r[1] > 0
    ]
    return statistics.median(values) if len(values) >= samples else None


def retry_hold(m, model, now):
    """Why the home model waits after a failed load, else None. It names both times: when the
    load failed and when the hold ends (the failure plus HOME_RETRY_SECONDS, doubling). Oct 15 a
    failure at 6:03 PM read "retrying after a failed load at 7:03 PM", the end of the hold, and
    looked an hour off. A hold saved before 'at' was kept names only its end."""
    hold = m.get('homeRetry') or {}
    if hold.get('model') == model and finite(hold.get('until')) and hold['until'] > now:
        if finite(hold.get('at')):
            return 'its load failed at %s, so BloomGauge tries again at %s.' % (
                clock(hold['at']),
                clock(hold['until']),
            )
        return 'its last load failed, so BloomGauge tries again at %s.' % clock(hold['until'])
    return None


def move_hold(m, now):
    """Why the way home waits after the last move could not start (nothing was sent:
    switch_deferred, switch_failed), else None. 1.64: a trial or excursion that ended while
    Darkbloom's update lock was held retried every tick, as no other move does."""
    if finite(m.get('retryAt')) and m['retryAt'] > now:
        return 'the last move could not start, so BloomGauge tries again at %s.' % clock(
            m['retryAt']
        )
    return None


def back_off(wd, now, live):
    """Two restores failed: the watchdog waits 30 min, then 1 h, then 2 h at most before the next
    pair. `since` and `freeGB` let a state change end the wait early (ManagerControl.changed)."""
    backoff = min(wd.get('backoff') or WATCHDOG_BACKOFF_SECONDS, WATCHDOG_BACKOFF_MAX)
    free = ((live or {}).get('hardware') or {}).get('memoryAvailableGB')
    wd.pop('early', None)  # each back-off step allows one early retry
    wd.update(
        attempts=0,
        nextAt=now + backoff,
        backoff=min(2 * backoff, WATCHDOG_BACKOFF_MAX),
        since=now,
        freeGB=free if finite(free) else None,
    )
    return wd


def view(
    state,
    context,
    now,
    action=None,
    reason=None,
    proposal=None,
    evaluation=None,
    end=None,
    ruling=None,
):
    """What the UI and the decision journal read: plain facts, no commands.

    Excursion fields (all optional and null without network evidence data):
      evidence      {cell, updatedAt, home, homeUsdPerHour, homeBasis ('72h' | '14d' |
                    'saved'), gate, environment, windowMinutes, checks, checkSeconds, bar,
                    minPeers, rows: [{model, usdPerHour, ratio, latestRatio, providers,
                    source ('cell' | 'chip' | 'none'), dedicated, checks, needed, ahead,
                    streak, joining, building, eligible, why, calibration, gainUsdPerHour?,
                    needUsdPerHour?, costUsd?, pFail?}], calibration: {status, rho,
                    rhoHours, at}} with at most 10 rows, home first. The one rule (Oct 6,
                    excursions.py): ratio is the model's public pay over home's, averaged
                    over the window's ten-minute checks; $/h figures are predictions for this
                    Mac (own home $/h x that ratio after this Mac joins x the model's pay
                    calibration, pay_calibration.py: R3, 1 for home). `why` is null for an
                    eligible model, else one of: home, not available, not selected, pair,
                    gemma pair, memory, blocked, cooling down, OpenRouter marks it degraded,
                    no evidence, no home rate, under 1.5× home, gain too small, not enough
                    checks yet, not ahead at every check, paid less before, or the gate.
                    `gate` (why no model may be proposed now) is null or one of: off, paused,
                    no home, pinned, away, daily limit, dwell, environment.
      excursion     the saved excursion plus realizedUsdPerHour (running, as judged by
                    the early exit; null for the first 10 minutes).
      excursionEnd  {code, reason} when this decision ends the active excursion.
    arming, ledger, starved, homeNotice: always null (the evidence and starved-home lanes and
                    the home model's notices were removed with the home model; the keys stay one
                    release for older pages).
    recommended     recommend.pick: the model expected pay names for this Mac now, its estimate,
                    home's beside it and the top RANKED models, or null.
    following       whether the Manager runs Recommended (recommend.follow_view): {on, target,
                    since, lead: {model, since, until, waiting ('limit' | 'back' | null)} or
                    null, moves (this hour)}. While on, `home` is the target (source
                    'recommended') unless your pick holds.
    rules           your switch rules (switch_rules.view), only when some are saved: {mode,
                    revision, home, savedHome, paused, gate, homePressure, thresholds, rows:
                    [{model, allowed, switchAt, backBelow, holdMinutes, pressure, latestAt,
                    windows, passing, needed, armed, building, eligible, why, until, budget,
                    payUsdPerHour}], trip, watch}. watch (Standard only): the model the Manager is weighing a
                    switch to and its clock (switch_rules.watch_view), or null. An excursion it
                    starts carries kind 'rule'.
    """
    m = state.get('manager') or {}
    home = copy.deepcopy(context.get('home'))
    rules = (
        {'rules': switch_rules.view(ruling, m.get('excursion'), context, now)} if ruling else {}
    )
    return {
        'strategy': 'manager',
        'active': active(state),
        'action': action,
        'reason': reason,
        'home': home,
        'homeNotice': None,  # retired with the home model; kept one release for older pages
        'pinned': pinned(home),
        'proposal': copy.deepcopy(proposal),
        'excursion': excursion_view(m.get('excursion'), context),
        # Capped exploration (explore.view): on/off, when the next trial may start, the trial now.
        'explore': explore.view(m, m.get('excursion'), now),
        'lastExcursion': copy.deepcopy(m.get('lastExcursion')),
        'recovery': copy.deepcopy(m.get('recovery')),
        'watchdog': copy.deepcopy(context.get('watchdog')),
        'retryAt': m.get('retryAt') if finite(m.get('retryAt')) and m['retryAt'] > now else None,
        'blocked': [
            {'model': k, 'until': v} for k, v in sorted(context.get('blocked', {}).items())
        ],
        'lastGood': copy.deepcopy(m.get('lastGood')),
        'lastAction': copy.deepcopy(m.get('lastAction')),
        'evidence': excursions.evidence_view(context, evaluation),
        'arming': None,
        'ledger': None,
        'excursionEnd': {'code': end[0], 'reason': end[1]} if end else None,
        'starved': None,
        # 1.63: every model in a few words, both lanes' verdicts and this Mac's own pay.
        'standing': standing_view(context, evaluation, ruling, m.get('excursion'), now),
        # What recommend.pick names now, and whether the Manager runs it (recommend.follow_view;
        # {'on': False} while it doesn't).
        'recommended': copy.deepcopy(context.get('recommended')),
        'following': recommend.follow_view(
            (context.get('following') or {}).get('state') or {'on': True}, now
        ),
        **rules,
    }


def standing_view(context, evaluation, ruling, excursion, now):
    """model_standing.build for the Manager's view; a failure leaves the table out (an older view
    has none) instead of failing the whole view the page and the journal read."""
    try:
        return model_standing.build(
            context, evaluation, ruling, excursion, (context.get('excursions') or {}).get('own'), now
        )
    except Exception:
        log.exception('The model standing failed; the Manager view goes without it')
        return None


class ManagerControl:
    """Background half of the manager: recovery, watchdog and bookkeeping. Caller holds no lock."""

    def __init__(self, optimizer):
        self.o = optimizer
        self.dark_since = None
        self.dark_text = None
        self.said_text = None  # the last watchdog line (say), kept after dark_text clears
        self.offline_since = None
        self.last_command = None  # BloomGauge's own last `darkbloom start` (this app run)
        self.warm_session = None  # the provider session a selection was last seen ready in
        # A drain or closed admission in the current provider session and who closed it
        # (drain_owner): {'session', 'since', 'closedAt', 'owner', 'decided', 'told'}
        # (note_drain, drain_entry).
        self.drain = None
        self.reenabled = False  # reenable acted in this outage (running_again resets it)
        self.agent_off = None  # (session, first, last): the switch read off while serving (relaunchable)
        self.watching_since = time.time()
        self.tick_at = None
        self.observed_since = time.time()  # launch; a wake resets it
        self.on_at = None  # when you last turned the Manager on in this run (user_started)
        self.load_cache = (0, LOAD_SECONDS)
        self.network_cache = (None, None)
        self.stand_in_cache = (None, None)
        self.excursions = excursions.ExcursionData(optimizer)
        self.rules = switch_rules.RuleData(optimizer)  # your switch rules (beta 52)
        # Recommended (step 1 of replacing the home model): shown and logged, never acted on.
        self.recommender = recommend.Recommender()
        self.device_hold = None  # the new device key waiting for the roster (device_changed)
        # Outside demand mode the Guardian (Optimizer.guardian, private builds) runs this
        # keep-warm and restore for the owner's own choice: {'scope', 'owner', 'selection'}
        # during its tick, else None. Restores then target that selection and nothing else.
        self.scope = None

    def device_changed(self, now, settings, account, device):
        """Same account, new device (the sha256 of Darkbloom's Secure Enclave key): Darkbloom
        re-mints the key when it can't sign with it, and uses a new one on every start when the
        keychain key is unavailable. Nothing is sent until the provider roster lists this key
        for the account, then the Mac is adopted and automatic control continues; it never
        pauses. A different account still turns automatic control off (Optimizer._tick)."""
        o = self.o
        hold = (
            'Darkbloom is using a new device key on this Mac (it makes one when it can’t use the '
            'old one, for example after an update). Automatic control stays on: nothing is '
            'switched until the provider roster matches this Mac to your account again, then it '
            'continues on its own.'
        )
        first = False
        with o.lock:
            verified = bool(
                o.device_identity_ok
                and o.identity_device == device
                and 0 <= now - o.identity_at < 180
            )
            if verified:
                o.state['device'] = device
                self.device_hold = None
                self.dark_since = None
                o.save()
            else:
                first = (self.device_hold or {}).get('device') != device
                if first:
                    self.device_hold = {'device': device, 'since': now}
                    o.next_identity = 0  # re-verify at the next refresh
                o.status = 'waiting'
                o.detail = hold
        if verified:
            log_event(
                o,
                account,
                device,
                now,
                'manager-notice',
                settings.get('expectedModel'),
                'Darkbloom changed this Mac’s device key and the provider roster matched it '
                'to your account again. Automatic control continues'
                + (
                    ', with this Mac’s history carried over.'
                    if (getattr(o, 'key_history', None) or {}).get('device') == device
                    else '.'
                ),
            )
        elif first:
            log_event(
                o,
                account, device, now, 'manager-notice', settings.get('expectedModel'), hold
            )

    def clock_tick(self, now):
        """Every control tick, any mode: a long gap means the Mac slept."""
        if self.tick_at is not None and not 0 <= now - self.tick_at <= WAKE_GAP_SECONDS:
            self.observed_since = now
            self.dark_since = None
        self.tick_at = now

    def active(self, state=None):
        return active(self.o.state if state is None else state)

    # ---- whose drain (Review A1) ----

    def note_drain(self, raw, now, state):
        """Optimizer.observe, with the optimizer's lock held (every reading, a command in
        flight included): remember who closed this provider session's admission, judged when
        BloomGauge first sees it draining or closed (drain_owner) and again after each newer
        BloomGauge command, and when it first saw it closed. Forgotten once the provider takes
        work again."""
        raw = raw if isinstance(raw, dict) else {}
        state = state if isinstance(state, dict) else {}
        if not state_fresh(raw, now):
            return  # a stopped provider's last file says nothing new
        shut = closed(raw)
        if not (shut or provider_busy(raw) == 'draining'):
            self.drain = None
            return
        key = session_key(raw)
        rec = self.drain if (self.drain or {}).get('session') == key else None
        command = (state.get('providerCommand') or {}).get('at')
        newer = bool(state.get('pending')) or bool(
            rec and finite(command) and command > rec.get('decided', 0)
        )
        owner = rec.get('owner') if rec and not newer else None
        if not rec or newer:
            owner = drain_owner(state, raw, now, self.watching_since)
            if rec and rec.get('owner') == 'you' and owner is None:
                owner = 'you'
        self.drain = self.drain_entry(key, rec, now, owner, shut, decided=not rec or newer)

    @staticmethod
    def drain_entry(key, rec, now, owner, shut, decided=True):
        """A drain record, keeping when it was first seen (and seen closed) and whether you
        were told."""
        rec = rec or {}
        return {
            'session': key,
            'since': rec.get('since', now),
            'closedAt': rec.get('closedAt') if rec.get('closedAt') else (now if shut else None),
            'owner': owner,
            'decided': now if decided else rec.get('decided', now),
            'told': bool(rec.get('told')),
        }

    def user_started(self, now):
        """You turned automatic control on (On). When Darkbloom's admission was closed that is
        yours to have repaired, whoever closed it; and when no model is ready, `watch` takes the
        moment as the go-ahead for the first restore (G2). Caller holds the optimizer's lock."""
        self.on_at = now
        raw = self.o.raw if isinstance(getattr(self.o, 'raw', None), dict) else {}
        if not closed(raw):
            return
        key = session_key(raw)
        rec = self.drain if (self.drain or {}).get('session') == key else None
        self.drain = self.drain_entry(key, rec, now, 'you', True)

    def drain_record(self, raw, now=None):
        """This provider session's drain record (note_drain), judged now when BloomGauge hasn't
        seen it yet (a reading it never observed); None while its admission is open."""
        raw = raw if isinstance(raw, dict) else {}
        key = session_key(raw)
        rec = self.drain
        if rec and rec.get('session') == key:
            return rec
        if not closed(raw):
            return None
        now = time.time() if now is None else now
        owner = drain_owner(getattr(self.o, 'state', None), raw, now, self.watching_since)
        self.drain = rec = self.drain_entry(key, None, now, owner, True)
        return rec

    def repairable(self, raw):
        """BloomGauge may restart this provider: its admission isn't closed, or its own command
        (or your On) closed it. A stop by anyone else, even one whose drain timed out, stays."""
        if not closed(raw):
            return True
        return (self.drain_record(raw) or {}).get('owner') in ('bloomgauge', 'you')

    def stuck_owner(self, raw):
        """Who closed the admission BloomGauge leaves alone ('stop' or None), or False when
        there is none (not closed, or BloomGauge's own to repair)."""
        if self.repairable(raw):
            return False
        return (self.drain_record(raw) or {}).get('owner')

    def stop_finishing(self, raw, now):
        """Your Stop's drain finished ('drained', not timed out) less than STUCK_GRACE_SECONDS
        ago: Darkbloom's last daemon-state reads as running and closed for up to 15 s after the
        process exited, so it is no Stop that didn't finish. Only a drain Darkbloom says timed
        out, or a process still running like that after the grace, is one."""
        if self.stuck_owner(raw) != 'stop' or admission_failed(raw):
            return False
        rec = self.drain_record(raw, now) or {}
        seen = [t for t in (rec.get('closedAt'), rec.get('decided')) if finite(t)]
        return 0 <= now - (max(seen) if seen else now) < STUCK_GRACE_SECONDS

    def stuck(self, now, live, raw, current=None):
        """A closed admission that isn't BloomGauge's to repair: say so, and tell you once (a
        notice, pushed like the manager's own) instead of restarting it (Review A1). For its
        first STUCK_GRACE_SECONDS it only waits: Darkbloom's own background drains (a
        self-update) replace the process right after they finish, and your Stop's last
        daemon-state reads as closed after it ended (stop_finishing)."""
        owner = self.stuck_owner(raw)
        self.dark_since = self.offline_since = None
        rec = self.drain_record(raw, now) or {}
        shut = rec.get('closedAt')
        if self.stop_finishing(raw, now):
            self.say('Darkbloom is finishing your Stop. BloomGauge leaves it stopped.')
            return True
        if owner != 'stop' and finite(shut) and 0 <= now - shut < STUCK_GRACE_SECONDS:
            self.say(
                'Darkbloom isn’t accepting work right now (a drain or model switch it didn’t '
                'reopen); BloomGauge waits to see whether it starts again.'
            )
            return True
        text = stuck_text(owner or None, raw)
        self.say(text)
        if rec and not rec.get('told'):
            self.drain = {**rec, 'told': True}
            account, device = (live or {}).get('account') or '', (live or {}).get('device') or ''
            if account:
                model = current or selection_key(raw.get('advertised_models'))
                log_event(self.o, account, device, now, 'manager-notice', model, text)
        return True

    def guarding(self, state, scope):
        """A restore may run: under the manager, or for the Guardian's `scope` (its name) while
        that scope still holds (Optimizer.guardian.applies)."""
        guardian = getattr(self.o, 'guardian', None)
        return self.active(state) or bool(scope and guardian and guardian.applies(state, scope))

    # ---- decisions (pure; GET previews call this too) ----

    def pair_rows(self, settings, live, raw, rows, current, rules, now):
        """Rows for the exact pairs Recommended may weigh beside single models (PR #10, ported
        from the old home choice to Recommended): [{'id', 'available', 'downloaded', 'pair',
        'loadBudget'}], each admitted now. A pair qualifies only on its own record, never on its
        members' (two solo figures added are not what a pair earns: they share requests and
        memory bandwidth): this Mac's evidence for that exact pair key passes pair_proven; both
        members are rows Recommended could name alone (available, downloaded, not retired, in
        the plan's models when it names any); hold_error allows it; neither the pair nor either
        model is held back after a failed load or a build Darkbloom paid nothing for (a pair
        holding one fails or earns the same way); the provider settings can hold two models
        (combo_config_error); and the restore's own memory check passes now (selection_budget,
        the file-cache credit as demand_decision counts it, Optimizer.credit_budget, then
        admission with your memory headroom). `rows`: fit()'s. Any failure leaves pairs out: nothing changes.
        The evidence is read for fit()'s models, so its one-minute cache serves both."""
        o = self.o
        m = settings.get('manager') or {}
        selected = set(settings.get('models') or ())
        solo = {
            r['id']
            for r in rows or ()
            if isinstance(r, dict)
            and isinstance(r.get('id'), str)
            and len(members(r['id'])) == 1
            and r.get('available')
            and r.get('downloaded')
            and not r.get('retired')
            and (not selected or r['id'] in selected)
        }
        if len(solo) < 2:
            return []
        account, device = live.get('account', ''), live.get('device', '')
        try:
            models = sorted({r['id'] for r in rows} | ({current} if current else set()))
            earned, _ = o.demand_auto.evidence(account, device, models, now)
        except Exception:
            log.exception('Pair evidence unavailable; Recommended weighs single models only')
            return []
        try:
            unpaid = set(unpaid_builds.of(o, now) or ())
        except Exception:
            log.exception('Unpaid builds unavailable; pairs are left out')
            return []
        keys = sorted(
            k
            for k, e in (earned or {}).items()
            if len(members(k)) == 2
            and set(members(k)) <= solo
            and not hold_error(k)
            and not any(blocked(m, x, now) or x in unpaid for x in (k, *members(k)))
            and pair_proven(e)
        )
        if not keys:
            return []
        try:
            if o.combo_config_error():
                return []
            if raw is None:
                with o.lock:
                    raw = copy.deepcopy(getattr(o, 'raw', None) or {})
        except Exception:
            log.exception('Could not read the provider settings for pairs')
            return []
        headroom = (rules or {}).get('memoryHeadroomGB')
        headroom = headroom if finite(headroom) and headroom >= 0 else 1
        rules = {**(rules or {}), 'memoryHeadroomGB': headroom}
        disputed = []  # G10, asked once for all pairs (Optimizer.credit_budget)
        out = []
        for key in keys:
            try:
                budget = o.selection_budget(key, live, raw)
                if not budget:
                    continue
                row = {
                    'id': key,
                    'available': True,
                    'downloaded': True,
                    'pair': True,
                    'loadBudget': copy.deepcopy(budget),
                }
                o.credit_budget(key, row['loadBudget'], live, raw, rows, rules, now, disputed)
                if admission(row, rules) is None:
                    out.append(row)
            except Exception:
                log.exception('Could not check %s for Recommended', key)
        return out

    def fit(self, settings, live, raw, rows, current, now):
        """(rows, never): the Manager's candidates with each model this Mac can never load
        unavailable in model_fit's words (fit_rows), and never = {model: reason}
        (model_fit.never_here over model_fit.fit_inputs) for the candidates, the serving model,
        the saved home and your trial's start. Never a model resident here now or served or
        earned here (this Mac's own ready minutes, DemandOptimizer.evidence, and its served-here
        records), nor one whose size or this Mac's memory is unknown. Advertised isn't proof: 24
        GB Macs advertise gpt-oss-20b and never load it. A failed check leaves nothing out.
        `raw`: daemon-state (None: the optimizer's last reading)."""
        o = self.o
        never = {}
        try:
            if raw is None:
                with o.lock:
                    raw = copy.deepcopy(getattr(o, 'raw', None) or {})
            account, device = live.get('account', ''), live.get('device', '')
            m = settings.get('manager') or {}
            trip = m.get('excursion') if isinstance(m.get('excursion'), dict) else {}
            models = sorted({r['id'] for r in rows} | ({current} if current else set()))
            earned, _ = o.demand_auto.evidence(account, device, models, now)  # home()'s, cached
            extra = ((m.get('home') or {}).get('model'), trip.get('from'))
            names = sorted({n for x in [*models, *extra] for n in members(x)})
            fit = model_fit.fit_inputs(o, live, raw, rows, names, now, earned=earned)
            by_id = {r['id']: r for r in rows}
            for name in names:
                reason = model_fit.never_here(name, by_id.get(name), fit)
                if reason:
                    never[name] = reason
            # What the last-resort home may pick from (choose_home's `fitting`, the downloaded
            # ones) or say to download: by model_fit's memory rule, the catalog's min_ram_gb and
            # the capabilities Darkbloom reports here, never by chip name.
            with o.lock:
                catalog = list(getattr(o, 'catalog', None) or [])
            spec = {c.get('id'): c for c in catalog if isinstance(c, dict)}
            caps = raw.get('runtime_capabilities') if isinstance(raw, dict) else None
            caps = set(caps) if isinstance(caps, list) else set()
            total = fit.get('memoryGB')
            sizes = {}
            for r in rows:
                c = spec.get(r['id']) or {}
                need = c.get('required_provider_capabilities') or []
                need = set(need) if isinstance(need, list) else {None}
                if (
                    r['id'] in never
                    or r.get('retired')
                    or (finite(c.get('min_ram_gb')) and finite(total) and c['min_ram_gb'] > total)
                    or not (r.get('available') or need <= caps)
                ):
                    continue
                weights = model_fit.loads_here(r['id'], r, fit)
                if weights is not None:
                    sizes[r['id']] = weights
        except Exception:
            log.exception('The fit check for the home model failed; nothing is left out')
            never, sizes = {}, {}
        return fit_rows(rows, never, sizes), never

    def home(self, settings, live, current, now, rows=None, raw=None, never=None):
        """choose_home for this Mac now. `rows` and `never` come from fit() (decide passes them);
        without `never` they are worked out here, from `raw` (else the optimizer's last
        daemon-state reading)."""
        o = self.o
        rows = o.candidates({}, {}, live, settings) if rows is None else rows
        if never is None:
            rows, never = self.fit(settings, live, raw, rows, current, now)
        selected = set(settings.get('models') or [])
        allowed = {
            r['id']
            for r in rows
            if r.get('available') and (not selected or r['id'] in selected)
        }
        # Downloaded, allowed models known to fit: what may run when nothing serves yet.
        fitting = {
            r['id']: r['fitsGB']
            for r in rows
            if r.get('available')
            and r.get('downloaded')
            and finite(r.get('fitsGB'))
            and r['id'] in allowed
        }
        stuck = self.cant_load_now(settings, live, raw, current, now)
        if stuck:
            # Only a model that fits free memory now, without a file-cache cleanup, takes over
            # from one that doesn't (a cleanup that frees too little must not repeat per model).
            # Darkbloom's own free figure from its refusal of `stuck` has the last word: memory
            # BloomGauge counts as free but Darkbloom doesn't would refuse the next model too.
            seen = raw
            if seen is None:
                with self.o.lock:
                    seen = copy.deepcopy(getattr(self.o, 'raw', None) or {})
            figures = memory_figures(seen, stuck)
            fitting = {
                k: v
                for k, v in fitting.items()
                if not self.short_now(
                    k, live, raw, now, credit=False, free=figures[0] if figures else None
                )
            }
        home = choose_home(
            settings.get('manager') or {},
            current,
            allowed,
            now,
            network=(lambda: self.network_evidence(set(fitting), now)) if fitting else None,
            never=never,
            fitting=fitting,
            estimates=lambda: self.starting_estimates(now),
            obtainable=any(finite(r.get('fitsGB')) and not r.get('downloaded') for r in rows),
            stuck=stuck,
            unpaid=unpaid_builds.of(self.o, now),
        )
        if home and home.get('instead') and not home.get('insteadWhy'):
            m = settings.get('manager') or {}
            home['insteadWhy'] = 'failed' if blocked(m, home['instead'], now) else 'memory'
        return home

    def cant_load_now(self, settings, live, raw, current, now):
        """`current` when it is one model Darkbloom advertises but has not loaded that can't load
        now: Darkbloom itself waits for memory to load it (darkbloom_waiting, 0.10.12+), or the
        Manager held it back after STUCK_FAILURES failed loads in a row (hold_target; the first
        failure keeps the watchdog's own next step, a restart on it, which often fixes a reload). Else None, and always None under your
        pick (it stays yours) or without a readable warm list. BloomGauge's own memory estimate
        alone never decides it: the restore's cleanup and waits handle that as before. `raw`:
        daemon-state (None: the optimizer's last reading)."""
        try:
            m = settings.get('manager') or {}
            if not isinstance(current, str) or len(members(current)) != 1:
                return None
            if held_home(m.get('home')):
                return None
            if raw is None:
                with self.o.lock:
                    raw = copy.deepcopy(getattr(self.o, 'raw', None) or {})
            warm = raw.get('warm_models') if isinstance(raw, dict) else None
            if not isinstance(warm, list) or current in warm:
                return None
            failures = (m.get('blockCounts') or {}).get(current, 0)
            if darkbloom_waiting(raw, current) or (
                blocked(m, current, now) and failures >= STUCK_FAILURES
            ):
                return current
        except Exception:
            log.exception('The load check for the serving model failed; it stays the home')
        return None

    def short_now(self, model, live, raw, now, credit=True, free=None):
        """`model`, cold, needs more free memory than this Mac has now, by the restore's own check
        (dispatch: Optimizer.selection_budget plus, with `credit`, the file-cache credit), or
        more than `free` GB (Darkbloom's own free figure from a memory refusal). False when it
        can't be told."""
        o = self.o
        try:
            budget = o.selection_budget(model, live, raw if isinstance(raw, dict) else {})
            if not budget:
                return False
            if finite(free) and budget['requiredGB'] > free:
                return True
            extra = o.purge_credit(model, live, now) if credit else 0
            return budget['afterUnloadGB'] + (extra or 0) < budget['requiredGB']
        except Exception:
            log.debug('Memory check for %s unavailable', model, exc_info=True)
            return False

    def starting_estimates(self, now):
        """{model: $/h}: this Mac's class's starting estimates on a typical day
        (darkbloom_setup.typical_figures, the setup default pick's own ranking), for the
        last-resort home only; cached ten minutes. {} without a class (Optimizer.hardware_class,
        from the collector) or data."""
        hardware = getattr(self.o, 'hardware_class', None)
        cached = getattr(self, 'estimate_cache', (None, None, None))  # (class, at, value)
        try:
            cls = hardware() if callable(hardware) else None
            if cached[0] == cls and finite(cached[1]) and 0 <= now - cached[1] < 600:
                return dict(cached[2])
            value = {}
            if cls:
                from darkbloom_setup import typical_figures

                figures = typical_figures(getattr(self.o, 'h', None), cls, now)
                value = {
                    k: v['usdPerHour'] for k, v in figures.items() if finite(v.get('usdPerHour'))
                }
        except Exception:
            log.exception('Starting estimates for the home model failed')
            return {}
        self.estimate_cache = (cls, now, value)
        return dict(value)

    def network_evidence(self, models, now):
        """Macs like this one, for network_home: NetworkEvidence.dedicated_table over
        NETWORK_HOME_HOURS (list prices, as the excursions compare models), cached for a
        minute. None without network evidence."""
        ne = getattr(self.o, 'network_evidence', None)
        if ne is None:
            return None
        key = (tuple(sorted(m for m in models if len(members(m)) == 1)), int(now // 60))
        if self.network_cache[0] == key:
            return copy.deepcopy(self.network_cache[1])
        try:
            value = ne.dedicated_table(
                list(key[0]), hours=NETWORK_HOME_HOURS, now=now, basis=excursions.BASIS
            )
            value = with_load_chances(value, self.load_chances(key[0], now))
        except Exception:
            log.exception('Network evidence for the home model failed')
            value = None
        self.network_cache = (key, value)
        return copy.deepcopy(value)

    def load_chances(self, models, now):
        """{model: share}: the chance each of `models` loads on this Mac's class if it switches
        to it alone (network_view.load_chances, from the site's hourly file); {} without the file,
        this Mac's class or a day of the site's per-model counts."""
        nv = getattr(self.o, 'network_view', None)
        ne = getattr(self.o, 'network_evidence', None)
        if nv is None or ne is None or not hasattr(nv, 'load_chances'):
            return {}
        try:
            chances = nv.load_chances(ne.own_cell(), models, now)
        except Exception:
            log.exception('Load chances for the home model failed')
            return {}
        if not isinstance(chances, dict):
            return {}
        return {
            k: v for k, v in chances.items() if k in models and finite(v) and 0 <= v <= 1
        }

    def waves(self, evidence, now):
        """network_view.waves for this Mac's class: the excursion evidence's class, else
        network_evidence's own_cell (the evidence is only read when there is a model to run).
        None without the view, a class or an answer."""
        view = getattr(self.o, 'network_view', None)
        if view is None:
            return None
        cell = (evidence or {}).get('cell')
        if not cell:
            ne = getattr(self.o, 'network_evidence', None)
            try:
                cell = ne.own_cell() if ne is not None else None
            except Exception:
                log.exception('This Mac\'s class unavailable for small-request waves')
                cell = None
        if not cell:
            return None
        try:
            return view.waves(cell, now)
        except Exception:
            log.exception('Small-request waves unavailable; moves go ahead as before')
            return None

    def decide(self, decision, settings, live, raw, rows, now):
        account, device = live.get('account', ''), live.get('device', '')
        current = decision.get('currentModel')
        m = settings.get('manager') or {}
        # One fit rule for home and every lane's move: a model this Mac can never load is an
        # unavailable row from here on (model_fit; fit_rows).
        rows, never = self.fit(settings, live, raw, rows, current, now)
        home = self.home(settings, live, current, now, rows, raw, never)
        # Exact pairs with their own proven pay that fit now (pair_rows): Recommended weighs them
        # beside single models, and a move to one is admitted against its row. Home, trips and
        # switch rules keep reading the single-model rows.
        pairs = self.pair_rows(settings, live, raw, rows, current, decision.get('policy'), now)
        ranked = [*rows, *pairs]
        context = {
            'current': current,
            'home': home,
            'rows': {r['id']: r for r in ranked},
            'rules': decision.get('policy') or {},
            'blocked': {
                k: v for k, v in (m.get('blocked') or {}).items() if finite(v) and v > now
            },
            'account': account,
            'device': device,
            'watchdog': self.watchdog_view(settings, raw, now),
            'catalog': list(getattr(self.o, 'catalog', None) or []),
            'unpaid': unpaid_builds.of(self.o, now),
        }
        if home:
            try:
                context['excursions'] = self.excursions.context(
                    settings, live, raw, rows, home, current, now
                )
            except Exception:
                log.exception('Excursion evidence failed; holding home')
            stall = getattr(self.o, 'stall', None)
            try:  # b53: the stall ladder's class drought, which ends a trip on that model
                found = stall.drought(now) if callable(getattr(stall, 'drought', None)) else None
                if found:
                    context['drought'] = found
            except Exception:
                log.exception('Class drought reading failed')
            try:  # your switch rules' readings (None, and nothing read, without saved rules)
                ruled = self.rules.context(
                    settings, live, raw, rows, home, current, now, context.get('excursions')
                )
                if ruled is not None:
                    context['switchRules'] = ruled
            except Exception:
                log.exception('Switch rule readings failed; no switch-rule trip')
        # The class's small-request waves (wave_hold, and Recommended's check), read with or
        # without a model to run: a Mac with nothing running still must not be sent into one.
        waves = self.waves(context.get('excursions'), now)
        if waves is not None:
            context['waves'] = waves
        found = None
        try:  # what the Manager runs (follow), unless your pick holds
            found = self.recommender.look(
                self.o,
                account,
                device,
                ranked,
                current,
                (home or {}).get('model'),
                settings.get('models') or (),
                context.get('excursions'),
                now,
                waves=context.get('waves'),
                held=held_home(home),
                blocked=context.get('blocked'),
                unpaid=context['unpaid'],
            )
            if found:
                context['recommended'] = found
        except Exception:
            log.exception('Recommended failed; the Manager card goes without it')
        context['home'] = self.follow(m, home, found, ranked, current, context, settings, now)
        trip = m.get('excursion') or {}
        if explore.is_explore(trip) and trip.get('target') == current:
            context['exploreJobs'] = self.jobs_since(account, device, current, trip.get('startedAt'))
        result = decide(decision, settings, context, now)
        note_decision(current, result, context.get('recommended'))
        check = getattr(self.o, 'ceiling_check', None)  # log-only: would the Kept busy ceiling bind?
        if check is not None and context.get('switchRules'):
            try:
                check.observe(result, now)
            except Exception:
                log.exception('Ceiling check failed; it only logs')
        return result

    def jobs_since(self, account, device, model, start):
        """Jobs this Mac served on `model` since `start` (opt_ready_minutes, the table every sample
        is written to; the older opt_minutes has had no writer since it came), or None when it
        can't be read (an exploration trial then never ends early for want of work)."""
        h = getattr(self.o, 'h', None)
        if h is None or not finite(start) or not model:
            return None
        try:
            with h.lock:
                row = h.db.execute(
                    'SELECT COALESCE(SUM(jobs),0) FROM opt_ready_minutes WHERE account=? AND device=? '
                    'AND model=? AND at>=?',
                    (account, device, model, int(start // 60 * 60)),
                ).fetchone()
            return row[0] if row else None
        except Exception:
            log.exception('Could not read jobs on the trial model')
            return None

    def follow(self, m, home, found, rows, current, context, settings, now):
        """Following Recommended: this look's target (recommend.follow), in the context for the
        view and remember() to keep; the home, which is the new target once it moved. Your pick
        holds (no target), and a trip, trial or repair freezes it, as does one model of a pair
        serving alone after a memory squeeze: the target stays the pair, which pair_return goes
        back to once it fits."""
        trip = m.get('excursion') if (m.get('excursion') or {}).get('target') == current else None
        fallback = m.get('pairFallback') if isinstance(m.get('pairFallback'), dict) else {}
        # Right after a battery pause (#136) the lead starts again: its clock ran while the tick
        # was off, so a long pause must not end in an instant move.
        frozen = bool(
            trip
            or m.get('recovery')
            or (finite(m.get('retryAt')) and m['retryAt'] > now)
            or self.battery_paused('ended', now)
            or (fallback.get('pair') and fallback.get('solo') == current)
        )
        usable = recommend.eligible(rows, current, settings.get('models') or ()) - set(
            context.get('blocked') or ()
        ) - set(context.get('unpaid') or ())
        held = held_home(home)
        state, moved = recommend.follow(
            m.get('recommended'), found, current, usable, now, held=held, frozen=frozen
        )
        context['following'] = {'state': state, 'moved': moved}
        # Your pick, a model that fits taking over from one that never loads, and a home flagged
        # as never loading (said plainly) stand over the target.
        if held or (home or {}).get('source') == 'fit' or never_home(home):
            return home
        return recommend.home_of(state, found) or home

    def set_following(self, on, now):
        """'follow-recommended' on the control endpoint (older pages): the Manager always runs
        Recommended now unless your pick holds, so on lets go of a pick (release_pin) and off is
        refused."""
        if not on:
            raise ValueError(
                'The Manager always runs Recommended now. To keep one model, choose A model you pick.'
            )
        with self.o.lock:
            held = held_home((self.o.state.get('manager') or {}).get('home'))
        if held:
            self.release_pin(now)
        return True

    def watchdog_view(self, settings, raw, now):
        wd = (settings.get('manager') or {}).get('watchdog') or {}
        return {
            'darkSince': self.dark_start(settings, raw),
            'windowSeconds': self.window(raw) if raw else None,
            'attempts': wd.get('attempts', 0),
            'nextAt': wd.get('nextAt'),
            'reason': self.dark_text,
        }

    def summary(self, settings, raw, now):
        """The control poll's compact manager status."""
        with self.o.lock:
            decision = copy.deepcopy(self.o.last_demand_decision)
        watchdog = None
        if self.dark_since is not None and active(settings):
            watchdog = {'darkSince': self.dark_start(settings, raw), 'reason': self.dark_text}
        out = control_summary(settings, decision, watchdog, now)
        if self.battery_paused('holds'):
            # Nothing moves while a pause holds (the tick is off): the card says so, by who holds
            # it, instead of when the Manager would move.
            out['followPaused'] = self.pause_kind()
        return out

    def pause_kind(self):
        """Who holds the Mac (#136): 'battery', 'user' (Pause now), 'addon' or 'resuming', from
        pick_refusal's sentence; 'paused' when it can't be told."""
        pause = getattr(self.o, 'pause_on_battery', None)
        try:
            from guardian_pause import PICK_REFUSAL

            said = pause.pick_refusal()
            return next((k for k, v in PICK_REFUSAL.items() if v == said), 'paused')
        except Exception:
            return 'paused'

    def battery_paused(self, what, now=None):
        """#136's Pause on battery, read without depending on it: 'holds' (a pause holds the
        Mac now) or 'ended' (one ended lately). False without it or when it can't be read."""
        pause = getattr(self.o, 'pause_on_battery', None)
        try:
            if pause is None:
                return False
            return bool(pause.holds() if what == 'holds' else pause.ended_lately(now))
        except Exception:
            log.exception('Pause on battery could not be read')
            return False

    def release_pin(self, now):
        """Unpin (the control endpoint's 'release-pin'): the manager chooses home again."""
        o = self.o
        with o.lock:
            model = unpin(o.state, now)
            o.save()
            o.proposal = None
            o.status = 'optimizing'
            o.detail = (
                'Your pick %s is released. The Manager runs the recommended model again: it '
                'stays on %s until another model is recommended for 15 minutes.' % (model, model)
            )
            detail = o.detail
            account, device = o.state.get('account', ''), o.state.get('device', '')
        log_event(o, account, device, now, 'manager', model, detail)
        return model

    def keep_home(self, m, home, now):
        """remember()'s home bookkeeping on the manager's state `m` (caller holds the lock): the
        model the Manager runs is saved as m['home'] (what recovery, alerts and the pages read).
        Your pick is never replaced here. (changed, detail): the event for a model that fits
        taking over on a dark Mac or a pair served alone; a move of Recommended's target says so
        itself (keep_following)."""
        saved = m.get('home') or {}
        if not home or held_home(saved) or (saved.get('model'), saved.get('source')) == (
            home['model'],
            home['source'],
        ):
            return False, None
        if held_home(home):
            # Only your own choice makes a pick (Confirm, a Manual move under the Manager). A
            # decision worked out before you let go of it must not write it back (Oct 29 23:33 CT:
            # "Let the Manager choose again" from the phone was accepted, yet the pick held all
            # night: the tick under way had read the pick, and remember() saved it again).
            return False, None
        m['home'] = {k: home[k] for k in SAVED_HOME_KEYS if k in home}
        fallback = m.get('pairFallback') or {}
        detail = None
        if home['source'] == 'fit' and home.get('instead'):
            detail = 'Running %s: %s %s %s' % (
                home['model'],
                home['instead'],
                INSTEAD_WHY.get(home.get('insteadWhy'), INSTEAD_WHY['memory']),
                fit_sentence('It', home.get('basis')),
            )
        elif home['source'] == 'fit':
            detail = 'Running %s: %s' % (home['model'], fit_sentence('it', home.get('basis')))
        elif fallback.get('solo') == home['model']:
            detail = '%s serves alone because %s did not fit in memory.' % (
                home['model'],
                fallback.get('pair'),
            )
        fit = home.get('neverLoads') or {}
        if detail and fit.get('reason'):
            detail += never_line(home)
        if detail:
            detail = display_names(
                readable(detail),
                {home['model'], fallback.get('pair'), fit.get('model'), home.get('instead')}
                - {None},
                getattr(self.o, 'catalog', None),
            )
        return True, detail

    def keep_fit(self, home, now):
        """A model that fits taking over on a dark Mac (watch): remember() runs only while a model
        is ready, so it is saved (and said once) here."""
        o = self.o
        with o.lock:
            if not self.active():
                return
            m = o.state.setdefault('manager', {})
            rec = m.get('recommended')
            if (
                home.get('instead')
                and isinstance(rec, dict)
                and recommend.target_of(rec) == home['instead']
            ):
                # Its target was the model that can't load now: following starts again from what
                # serves once a model is ready (recommend.follow), never a move back to it before
                # then; its usual lead brings it back when it pays more and fits.
                rec.pop('target', None)
                rec.pop('lead', None)
            changed, detail = self.keep_home(m, home, now)
            if changed:
                o.save()
            account, device = o.state.get('account', ''), o.state.get('device', '')
        if detail:
            log_event(o, account, device, now, 'manager', home['model'], detail)

    def remember(self, decision, now):
        """Background: persist what the pure decision used or decided (the model it runs,
        following's target, the end of a trip), then book finished trips."""
        view = decision.get('manager') or {}
        home = view.get('home')
        o = self.o
        detail = None
        with o.lock:
            if not self.active():
                return
            m = o.state.setdefault('manager', {})
            changed = False
            end = view.get('excursionEnd') or {}
            excursion = m.get('excursion') or {}
            if (
                end.get('reason')
                and excursion.get('target') == decision.get('currentModel')
                and not excursion.get('endReason')
            ):
                end_excursion(o.state, end['reason'], now, end.get('code'))
                changed = True
            kept, detail = self.keep_home(m, home, now)
            changed = changed or kept
            moved = self.keep_following(m, decision.get('followState'))
            changed = changed or moved is not None
            trip = m.get('excursion') or {}
            if (
                end.get('code') == 'explore-kept'
                and explore.is_explore(trip)
                and trip.get('target') == decision.get('currentModel')
            ):
                # The trial kept the lead with its own hour: it becomes what the Manager runs,
                # with no move (Recommended's target is the model serving).
                rec = m.get('recommended') if isinstance(m.get('recommended'), dict) else {'on': True}
                rec = {**rec, 'target': {'model': trip['target'], 'since': now}}
                rec.pop('lead', None)
                m['recommended'] = rec
                finish_excursion(m, now, end.get('reason') or 'kept', 'explore-kept')
                changed = True
            book = self.recommender.book  # the advisor's calls and grades (advice.Book)
            if book is not None and book.dirty:
                m['advice'] = copy.deepcopy(book.calls)
                book.dirty = False
                changed = True
            if stale_choice(m) and not change_busy(o.state, 'release the pin'):
                released = m.pop('home').get('model')
                m['lastAction'] = {'action': 'unpin', 'model': released, 'at': now, 'success': True}
                bloom_events.emit('recommend.release', model=released)
                changed = True
            if changed:
                o.save()
            account, device = o.state.get('account', ''), o.state.get('device', '')
        if detail:
            log_event(o, account, device, now, 'manager', home['model'], detail)
        if moved and moved.get('to'):
            log_event(o, account, device, now, 'manager', moved['to'], moved['text'])
        self.book(now)
        try:
            self.grade_moves(now)
        except Exception:
            log.exception('Grading moves failed')

    def keep_following(self, m, state):
        """remember()'s part for following Recommended (caller holds the lock): the decision's
        target, lead and moves saved while following is still on. A move of the target comes back
        as {'from', 'to', 'text'} for the event log (and recommend.move in events.log), any other
        change as {}; None when nothing changed."""
        saved = m.get('recommended') if isinstance(m.get('recommended'), dict) else {'on': True}
        if not isinstance(state, dict):
            return None
        keys = ('target', 'lead', 'moves')
        new = {**{k: v for k, v in saved.items() if k not in keys}, **{
            k: copy.deepcopy(state[k]) for k in keys if k in state
        }}  # fmt: skip
        if new == saved:
            return None
        before = recommend.target_of(saved)
        m['recommended'] = new
        after = recommend.target_of(new)
        if not before or not after or before == after:
            return {}  # saved, nothing to announce
        bloom_events.emit('recommend.move', model=after, previous=before)
        return {
            'from': before,
            'to': after,
            'text': 'The recommended model is now %s, ahead of %s for 15 minutes. The Manager '
            'moves to it after its usual checks.' % (after, before),
        }

    def book(self, now):
        """Background: write finished trips to the ledger once their credits settled ("Last
        excursion" gets its result). The evidence lane's kill switch and the starved-home lane's
        learning went with the home model. The demand-spike lane (B14) was retired Oct 6 and
        deleted in 58; its saved keys go here (SPIKE_KEYS)."""
        o = self.o
        with o.lock:
            m = o.state.get('manager') or {}
            due = [
                copy.deepcopy(r)
                for r in m.get('unbooked') or []
                if finite(r.get('endedAt')) and now - r['endedAt'] >= excursions.BOOK_DELAY_SECONDS
            ]
            account, device = o.state.get('account', ''), o.state.get('device', '')
            stale = [k for k in SPIKE_KEYS if k in m]
            for k in stale:
                m.pop(k, None)
            if stale:
                o.save()
        if not due:
            return
        ledger = self.excursions.ledger
        notes, booked = [], []
        for entry in due:
            try:
                record = excursions.book(o, ledger, entry, account, device)
            except Exception:
                log.exception('Could not book an excursion')
                record = None
            if record:
                booked.append(record)
                notes.append((record['model'], excursions.booked_text(record)))
        with o.lock:
            m = o.state.setdefault('manager', {})
            last = m.get('lastExcursion')
            for record in booked:
                # "Last excursion" gets its result once booked: what it paid per hour and what
                # home would likely have paid ("Qwen 3.8 trial: paid $0.04/h over 2 h; ...").
                if (
                    isinstance(last, dict)
                    and last.get('target') == record.get('model')
                    and last.get('startedAt') == record.get('startedAt')
                ):
                    last.update(
                        realizedUsdPerHour=excursions.rounded(record.get('realizedUsdPerHour'), 5),
                        homeUsdPerHour=excursions.rounded(
                            record.get('homeCounterfactualUsdPerHour'), 5
                        ),
                        booked=True,
                    )
            done = {(r.get('target'), r.get('startedAt')) for r in due}
            left = [
                r for r in m.get('unbooked') or [] if (r.get('target'), r.get('startedAt')) not in done
            ]
            if left:
                m['unbooked'] = left
            else:
                m.pop('unbooked', None)
            o.save()
        self.excursions.invalidate()
        for model, text in notes:
            log_event(o, account, device, now, 'manager', model, text)

    # ---- background tick: readiness, recovery, watchdog ----

    def dark_start(self, settings, raw):
        if self.dark_since is None:
            return None
        start = self.dark_since
        session = raw.get('started_at')
        if served(raw) == 0 and finite(session):
            # This session never served: it has been dark since it started or last
            # counted a ready minute, even if BloomGauge only noticed now (e.g. On).
            start = min(start, max(session, self.last_ready(settings)))
        # Our own switch or restore owns its time; the watchdog counts from its end.
        ended = (settings.get('lastSwitchResult') or {}).get('at')
        return max(start, ended) if finite(ended) else start

    def last_ready(self, settings):
        h = self.o.store.h
        with h.lock:
            row = h.db.execute(
                'SELECT MAX(at) FROM opt_ready_minutes WHERE account=? AND device=?',
                (settings.get('account', ''), settings.get('device', '')),
            ).fetchone()
        return row[0] + 60 if row and finite(row[0]) else 0

    def what(self, settings, raw, current, start):
        """The concrete not-ready reason the status shows."""
        from optimizer import drained_idle

        failure = settings.get('lastSwitchFailure') or {}
        session = raw.get('started_at')
        if (
            current
            and failure.get('model') == current
            and finite(failure.get('at'))
            and finite(session)
            and failure['at'] >= session
        ):
            why = self.failure_note(settings, current, failure['at'])
            return '%s never loaded after the switch at %s%s' % (
                current,
                clock(failure['at'] - (failure.get('elapsedSeconds') or 0)),
                ' (%s)' % why if why else '',
            )
        if drained_idle(raw):
            return 'Darkbloom has been drained and serving nothing since %s' % clock(start)
        if admission_closed(raw):
            return (
                'Darkbloom has admitted no work since %s: its drain or model switch timed out or '
                'failed, and it does not reopen by itself' % clock(start)
            )
        if loaded(raw, time.time())[1] and not self.loaded_since_error(settings, raw):
            return 'Darkbloom reported that %s failed to load' % current
        return '%s has not been ready since %s: nothing is loaded and no work has arrived' % (
            current or 'No model',
            clock(start),
        )

    def loaded_since_error(self, settings, raw):
        """Darkbloom's last load error in this provider session is older than the model's last
        load: this Mac has a ready minute of it (opt_ready_minutes, kept in every mode and across
        an app restart) that began after the error. daemon-state keeps the error until the next
        one, so without this every later idle unload reads as that failed load (B21, Sep 30: a
        memory refusal at 00:04:28, gemma loaded and served from 00:05, and the idle unloads at
        01:08, 02:22, 03:36 and 04:50 waited the watchdog's window instead of the idle reload)."""
        failure = raw.get('last_model_load_error')
        failure = failure if isinstance(failure, dict) else {}
        at, model = failure.get('at'), failure.get('model')
        if not finite(at) or not model:
            return False
        names = [n for n in dict.fromkeys([model, selection_key(raw.get('advertised_models'))]) if n]
        try:
            account = settings.get('account') or self.o.state.get('account', '')
            device = settings.get('device') or self.o.state.get('device', '')
            h = self.o.store.h
            with h.lock:
                row = h.db.execute(
                    'SELECT 1 FROM opt_ready_minutes WHERE account=? AND device=? AND at>=? '
                    'AND at>=? AND seconds>0 AND model IN (%s) LIMIT 1'
                    % ','.join('?' for _ in names),
                    (account, device, at, raw.get('started_at') or 0, *names),
                ).fetchone()
        except Exception:
            return False  # no history to read: the error stands, as before
        return row is not None

    def failure_note(self, settings, model, at):
        h = self.o.store.h
        with h.lock:
            row = h.db.execute(
                """SELECT detail FROM opt_events WHERE account=? AND device=? AND kind='failed'
                AND model=? AND at>=? ORDER BY at DESC LIMIT 1""",
                (settings.get('account', ''), settings.get('device', ''), model, at - 5),
            ).fetchone()
        text = (row[0] or '').split('. ')[0].strip().rstrip('.') if row else ''
        return text[:1].lower() + text[1:160] if text else None

    def say(self, text, status='waiting'):
        """The watchdog's status line, with models by their display names (event_text)."""
        text = event_text(self.o, readable(text))
        with self.o.lock:
            self.o.status = status
            self.o.detail = text
            self.dark_text = text
            # Kept after dark_text clears, so a line left up once the Mac is ready can be told
            # apart from anyone else's (Optimizer.clear_manager_wait).
            self.said_text = text

    def window(self, raw, drained=False):
        """W = max(10 min, drain deadline + 3 x median load). `drained`: BloomGauge's own
        command already waited out the drain, so only the loads remain."""
        from optimizer import graceful_drain, DRAIN_SECONDS

        now = time.time()
        at, seconds = self.load_cache
        if not 0 <= now - at < 600:
            o = self.o
            with o.store.h.lock:
                rows = o.store.h.db.execute(
                    """SELECT downtime FROM opt_events WHERE account=? AND device=? AND kind='switched'
                    AND downtime>0 ORDER BY at DESC LIMIT 10""",
                    (o.state.get('account', ''), o.state.get('device', '')),
                ).fetchall()
            values = [r[0] for r in rows if finite(r[0])]
            seconds = statistics.median(values) if values else LOAD_SECONDS
            self.load_cache = (now, seconds)
        drain = DRAIN_SECONDS if graceful_drain(raw) and not drained else 0
        return max(WATCHDOG_MIN_SECONDS, drain + 3 * seconds)

    def tick(self, now, settings, live, raw, current, options, environment):
        """Returns True when the manager owns this tick (no model ready, or it acted)."""
        if self.take_over(now, settings, live, raw, current):
            return True
        m = settings.get('manager') or {}
        ready, load_failed = loaded(raw, now)
        if load_failed and self.loaded_since_error(settings, raw):
            load_failed = False  # an old error: the model loaded and served after it (B21)
        if ready and not load_failed:
            self.warm_session = session_key(raw)
            self.dark_since = self.dark_text = self.offline_since = None
            self.unloaded_since = self.bootstrap_at = self.on_at = None
            self.running_again()
            self.relaunchable(now, raw)
            self.settle(now, m, raw, current)
            return self.pair_return(now, settings, live, raw, current, m)
        from optimizer import drained_idle

        # An idle reload of this model that failed within the hour doesn't rest again: the Mac
        # is dark, so the watchdog's reload, then restart, takes over under the restart budget
        # (Review A3: before, it waited an hour for the next single reload, for hours).
        idle = m.get('idleReload') or {}
        reload_failed = bool(
            idle.get('ok') is False
            and idle.get('model') == current
            and finite(idle.get('at'))
            and 0 <= now - idle['at'] < IDLE_RELOAD_SECONDS
        )
        # Darkbloom's idle timeout unloaded a model that served, or was seen ready, in this
        # session (Sep 29 08:03: a start's preload got no request for 60 min, and the 14-min
        # watchdog wait followed). Advertised but never loaded (0.9.10 loads on demand) is dark.
        resting = bool(
            (served(raw) or self.warm_session == session_key(raw))
            and not m.get('recovery')
            and not load_failed
            and not reload_failed
            and not drained_idle(raw)
            and not admission_closed(raw)
            and not provider_busy(raw)
            and (raw.get('trust') or {}).get('status') == 'online'
            and finite(raw.get('written_at'))
            and -5 < now - raw['written_at'] < 15
        )
        if not live.get('provider', {}).get('online'):
            return self.stopped(now, settings, live, raw, current, m)
        self.offline_since = None
        self.unloaded_since = self.bootstrap_at = None
        self.running_again()
        if closed(raw) and not self.repairable(raw):
            # A stop (or a drain or switch) that wasn't BloomGauge's left admission closed: it
            # is never "repaired" (Review A1). Say so once; nothing else runs.
            return self.stuck(now, live, raw, current)
        excursion = bool(current) and (m.get('excursion') or {}).get('target') == current
        trip = m.get('excursion') if excursion else None
        if load_failed and is_trial(trip) and not m.get('recovery') and not trip.get('endReason'):
            # Your trial's model failed to load again. Only slightly short of memory: loaded once
            # more after a minute (Optimizer.short_load_retry, one retry per trial, keyed on its
            # start). Otherwise, or when that fails too, the trial ends with the reason in one
            # sentence and home comes back as a repair of a dark Mac (recovery, as load_failed
            # sets it, then recover() below): every gate still holds, but not the hourly limit
            # and back-off of a planned move (BK Guardian, Oct 2: 58 min dark with a spent
            # budget when it went as a planned return home).
            o = self.o
            key = trial_key(trip)
            retry = getattr(o, 'short_load_retry', None)
            if callable(retry) and retry(key, current, raw, now) == 'wait':
                self.dark_since = self.dark_text = None
                with o.lock:
                    due = (o.state.get('loadRetry') or {}).get('due')
                self.say(retry_wait_text(o, raw, current, due))
                return True
            outcome = getattr(o, 'retry_outcome', None)
            text = load_failure_text(
                o,
                raw,
                current,
                trip.get('from'),
                retried=outcome(key, current) if callable(outcome) else None,
            )
            with o.lock:
                if self.active():
                    state = o.state.setdefault('manager', {})
                    end_excursion_in(state, text, now, 'load-failed')
                    state['recovery'] = {
                        'failedTarget': current,
                        'previous': trip.get('from'),
                        'at': now,
                        'attempts': 0,
                    }
                    o.state.pop('rollbackModel', None)
                    o.status = 'waiting'
                    o.detail = readable(text)
                    o.save()
            return True
        if resting and excursion:
            # An idle-unloaded excursion target earns nothing there: go home, don't reload it.
            self.dark_since = self.dark_text = None
            with self.o.lock:
                if self.active():
                    end_excursion(
                        self.o.state, 'Darkbloom unloaded it after it sat idle', now, 'idle'
                    )
            return False
        if resting and not self.cannot_reload(current, options):
            self.dark_since = self.dark_text = None
            return self.reload_resting(now, settings, live, raw, current, options, m)
        if provider_busy(raw) == 'draining':
            self.drain_voids_refusals()
        if self.dark_since is None:
            self.dark_since = now
        if m.get('recovery'):
            return self.recover(now, settings, live, raw, current, m)
        return self.watch(now, settings, live, raw, current, m)

    def take_over(self, now, settings, live, raw, current):
        """The Manager taking over from a selection it couldn't hold (takeover_target; On records
        m['takeover'], OptimizerControl.advance): its ONE start of the target, through the
        restore path (dispatch, then restore: work in flight, a drain, memory, heat, the restart
        budget's safety gates; it waits, never cancels accepted work). Your own step: 'manual'
        in the restart budget, never a Guardian action. Over once the target serves, once its
        start was sent (restored: a failure is the watchdog's, as after any restore), when
        what serves became a selection the Manager holds anyway, or when what serves is no
        longer what served when On recorded it (a pick made while it waited). True when it owns
        this tick."""
        m = settings.get('manager') or {}
        t = m.get('takeover')
        if not isinstance(t, dict) or not isinstance(t.get('target'), str):
            return False
        target = t['target']
        o = self.o
        online = live.get('provider', {}).get('online')
        if not online:
            return False  # a stopped Darkbloom is the watchdog's (stopped); this waits for it
        serving = serving_list(raw)
        done = sorted(serving) == sorted(members(target))
        # A selection the Manager holds serves, or the launch settings already name the target
        # (its start went out, the app reopened mid-takeover and the new session hasn't
        # advertised yet): nothing is left to start, never a second start. A model outside its
        # pool (outside_pool) is not one it holds: that is what this takeover leaves.
        moved = bool(current and not hold_error(current) and not outside_pool(settings, current))
        # What serves is no longer what served when On recorded the takeover (t['from']): you
        # picked something while it waited (work in flight), and its start would override that
        # pick. A set of 3+ has no selection key (`current` None), so it never reads as changed.
        changed = bool(current and t.get('from') and current != t['from'])
        late = finite(t.get('at')) and now - t['at'] > TAKEOVER_SECONDS
        if done or moved or changed or late:
            with o.lock:
                state = o.state.get('manager') or {}
                dropped = (state.get('takeover') or {}).get('id') == t.get('id')
                if dropped:
                    # The target serves, or the launch settings name it (its start went out):
                    # it stays the home. Expired, or another selection: the old home returns.
                    end_takeover(state, keep_home=done or current == target)
                    o.save()
            if late and not (done or moved or changed) and dropped:
                # No start in an hour: what serves keeps serving, and it says so once.
                text = (
                    'The Manager could not switch to %s in an hour, so what you had keeps running. '
                    'Turn the Manager off and on again to try once more.'
                    % model_name(o, target)
                )
                log_event(
                    o, live.get('account', ''), live.get('device', ''), now, 'manager-notice',
                    target, text,
                )  # fmt: skip
            return False
        return self.dispatch(
            now, target, 'takeover', settings, live, raw, current, t.get('detail') or target
        )

    def taking_over(self, what, why):
        """The status while the takeover waits for a check (dispatch): what serves keeps serving."""
        text = event_text(self.o, readable('%s %s' % (what, why)))
        with self.o.lock:
            self.o.status = 'waiting'
            self.o.detail = text

    def cannot_reload(self, current, options):
        """A resting selection the idle reload can never load (no usable local endpoint) and
        that the user did not choose to rest: it counts as dark, so the watchdog restores it
        (a restart) instead of it resting unpaid."""
        from provider_control import endpoint_issue

        return bool(
            endpoint_issue(options or []) and not idle_unload_chosen(self.o.home, options or [])
        )

    def resting_note(self, raw, current, options, now):
        """Why nothing is loaded when Darkbloom unloaded a model that served in this session
        because the user chose idle unloading (idle_unload_chosen), and the setting that
        changes it; None otherwise."""
        from optimizer import drained_idle

        if (
            not current
            or not served(raw)
            or loaded(raw, now)[0]
            or drained_idle(raw)
            or provider_busy(raw)
            or not idle_unload_chosen(self.o.home, options or [])
        ):
            return None
        return readable(
            'Darkbloom unloaded %s after it sat idle, as its idle setting asks: base rewards pause '
            'until a request loads it again. To keep it loaded, turn on Keep my model loaded in '
            'Control → Now.' % current
        )

    def reload_resting(self, now, settings, live, raw, current, options, m):
        """Darkbloom's idle timeout unloaded a model (or pair) that served in this session. An
        unloaded model earns no base reward, so load it again through the local endpoint right
        away, unless the user chose idle unloading, it was reloaded within IDLE_RELOAD_SECONDS,
        or a warm-up could not run now (memory, fresh readings). Returns True when a reload
        started; otherwise the normal decision keeps the tick (it may go home)."""
        last = m.get('idleReload') or {}
        if (
            hold_error(current)
            or idle_unload_chosen(self.o.home, options)
            or (
                last.get('model') == current
                and finite(last.get('at'))
                and 0 <= now - last['at'] < IDLE_RELOAD_SECONDS
            )
            or self.o.prewarm_reason(raw, now, allow_cache_recovery=True, move='restore')
        ):
            return False
        # A pause on battery that just ended unloaded the model, not Darkbloom's idle timeout.
        pause = getattr(self.o, 'pause_on_battery', None)
        try:
            lately = bool(pause is not None and pause.ended_lately(now))
        except Exception:
            lately = False
        return self.dispatch(
            now,
            current,
            'idle',
            settings,
            live,
            raw,
            current,
            ('The pause unloaded %s' if lately else 'Darkbloom unloaded %s after it sat idle')
            % current,
        )

    def reloaded(self, target, account, device, command_at, end, outcome):
        """An idle reload ended. Not a switch or a restore: no switch result, no notice and no
        change to the last switch time (the excursion dwell and minimum run count from it)."""
        attempted, success, _, _, detail = outcome
        o = self.o
        with o.lock:
            o.state.pop('pending', None)
            o.previous = None
            o.idle_since = None
            m = o.state.setdefault('manager', {})
            m['lastAction'] = {'action': 'idle', 'model': target, 'at': end, 'success': success}
            if attempted:
                # The hourly limit counts from the attempt, loaded or not; a failed one sends the
                # Mac to the readiness watchdog (tick: reload_failed).
                m['idleReload'] = {'model': target, 'at': command_at, 'ok': bool(success)}
                text = (
                    'Loaded %s again after Darkbloom unloaded it while idle, so it keeps earning base rewards.'
                    % target
                    if success
                    else 'Could not load %s again after Darkbloom unloaded it while idle. The readiness watchdog takes over: it tries again, then restarts Darkbloom if the model still does not load.'
                    % target
                )
            else:
                m['restoreAt'] = end + RESTORE_RETRY_SECONDS
                m['restoreBlocker'] = detail
                text = 'Loading %s again is waiting: %s' % (target, detail)
            text = readable(text)
            o.status = 'optimizing' if success else 'waiting'
            o.detail = text
            self.dark_text = None
            o.save()
        if attempted:
            log_event(o, account, device, end, 'manager', target, text)

    def commanded(self, target, now):
        self.last_command = {'at': now, 'target': target}

    def stopped(self, now, settings, live, raw, current, m):
        """The provider is not running. Start it again only if BloomGauge's own command left it
        stopped moments ago; a stop by the user (or before this app run) is always respected.

        That start is owed: while a hold makes it wait (the restart budget, Darkbloom updating
        itself, memory: dispatch notes it in `heldAt`) the window runs from the latest hold, so
        it isn't dropped mid-wait (Review A2). After STOPPED_OWED_SECONDS, or a window with no
        hold since, a start that had to wait is given up once, with a notice that says so."""
        command = self.last_command or {}
        self.dark_since = None
        if self.unloaded(now, live):
            return True
        command = self.reenable(now, settings, live, raw, current) or command
        at, held = command.get('at'), command.get('heldAt')
        if not finite(at) or now < at:
            self.dark_text = None
            return False
        anchor = max(at, held) if finite(held) else at
        if now - anchor > STOPPED_WINDOW_SECONDS or now - at > STOPPED_OWED_SECONDS:
            if finite(held) and not command.get('restarted'):
                return self.gave_up(now, live, command)
            self.dark_text = None
            return False
        if command.get('restarted'):
            self.say(
                'Darkbloom stopped again after BloomGauge started %s. Start it in Control → Now.'
                % command.get('target')
            )
            return True
        if self.offline_since is None:
            self.offline_since = now
        owner = (self.scope or {}).get('selection')  # the Guardian's: the owner's own choice
        home = {} if owner else self.home(settings, live, current, now, raw=raw) or {}
        good = (m.get('lastGood') or {}).get('model')
        target = owner or home.get('model') or good or command.get('target')
        what = command.get('why') or 'Darkbloom stopped after BloomGauge’s switch to %s at %s' % (
            command.get('target'),
            clock(command['at']),
        )
        # The reenabled agent is no wait for a relaunch: nothing started it while it was off.
        if now - self.offline_since < STOPPED_GRACE_SECONDS and not command.get('why'):
            self.say('%s. Starting %s at %s unless it comes back.' % (
                what, target, clock(self.offline_since + STOPPED_GRACE_SECONDS)
            ))
            return True
        if self.o.service_disabled() is not False:
            self.say('%s, and its launch agent is disabled. Start Darkbloom on the Mac.' % what)
            return True
        return self.dispatch(now, target, 'stopped', settings, live, raw, current, what)

    def reenable(self, now, settings, live, raw, current):
        """Oct 24 (Andrew's Mac, "plan decision 2"): BloomGauge's own drain timed out, which left
        Darkbloom running with admission closed and its launch agent disabled; the provider then
        died, and with the agent disabled nothing started it, so it never earned again. Turn the
        agent back on once and hand the start to the owed-start path (stopped: the restart budget's
        gates, the one start), which is what a stop by BloomGauge's own command always had; it
        replaces an older owed start, which the disabled agent would have held for its whole
        window. Only on positive evidence that the drain was BloomGauge's own (drain 'owner',
        seen before the provider died): a stop by you or by Darkbloom (`darkbloom stop`,
        Pause, BloomGauge's Stop) is never undone, nor is the Manager off or a Guardian keep.
        Darkbloom's last reading must say the drain timed out. Nothing of BloomGauge's own may be
        under way. One attempt per outage, and not within UNLOADED_RETRY_SECONDS of the last.
        Returns the command to carry on with, or None."""
        from guardian_modes import own_stop

        o = self.o
        raw = raw if isinstance(raw, dict) else {}
        rec = self.drain or {}
        last = getattr(self, 'enable_at', None)
        if (
            self.scope
            or not self.active()
            or getattr(self, 'reenabled', False)
            or finite(last) and 0 <= now - last < UNLOADED_RETRY_SECONDS
            or rec.get('owner') != 'bloomgauge'
            or not rec.get('closedAt')
            or rec.get('session') != session_key(raw)
            # The last reading before it died: the drain gave up (a stop that finished reads
            # 'drained' or 'forced', a crash of a serving provider 'serving').
            or (raw.get('lifecycle') or {}).get('outcome') != 'timedOut'
            or own_stop(settings, raw.get('started_at'))
        ):
            return None
        with o.lock:
            if o.state.get('pending') or o.state.get('requestedModel') or o.worker and o.worker.is_alive():
                return None
        if o.command_lock.locked() or o.service_disabled() is not True:
            return None
        self.enable_at = now
        if not o.enable_service():
            return None
        self.reenabled = True
        text = readable(
            'Darkbloom had stopped and its restart switch was off; BloomGauge turned it back on.'
        )
        account, device = (live or {}).get('account') or '', (live or {}).get('device') or ''
        if account:
            log_event(o, account, device, now, 'manager-notice', None, text)
        self.last_command = {'at': now, 'target': current, 'why': text.rstrip('.')}
        return self.last_command

    def owe(self, now, why):
        """The start BloomGauge owes (stopped) had to wait: it stays owed from now (A2)."""
        if isinstance(self.last_command, dict):
            self.last_command = {**self.last_command, 'heldAt': now, 'heldWhy': why}

    def running_again(self):
        """Darkbloom runs: a start BloomGauge owed is settled (a later stop starts over)."""
        self.reenabled = False
        command = self.last_command
        if isinstance(command, dict) and 'heldAt' in command:
            self.last_command = {k: v for k, v in command.items() if k not in ('heldAt', 'heldWhy')}

    def gave_up(self, now, live, command):
        """The owed start waited too long: replace the waiting status once with what happened
        and what to do, and send one notice (A2: the status never says "Restoring…" forever).
        Nothing more is automatic until Darkbloom runs again or you act."""
        if not command.get('gaveUp'):
            text = readable(
                'Darkbloom is still stopped. BloomGauge’s own command (%s at %s) left it stopped, '
                'and starting it again had to wait (%s), so BloomGauge stopped waiting. Start it '
                'in Control → Now.'
                % (
                    command.get('target') or 'a switch',
                    clock(command.get('at')),
                    (command.get('heldWhy') or 'a hold').strip().rstrip('.'),
                )
            )
            self.last_command = {**command, 'gaveUp': True, 'gaveUpText': text}
            self.say(text)
            account, device = (live or {}).get('account') or '', (live or {}).get('device') or ''
            if account:
                log_event(
                    self.o,
                    account, device, now, 'manager-notice', command.get('target'), text
                )
        else:
            self.say(command.get('gaveUpText') or 'Darkbloom is still stopped.')
        return False

    def relaunchable(self, now, raw):
        """Oct 24 (Andrew's Mac): a drain that failed left Darkbloom's launch agent disabled while
        it served on, so launchd wouldn't restart it after a crash, and only a later start enabled
        it again. The Manager on (not the Guardian's Manual keep) and the model ready with no drain,
        load or command of BloomGauge's own under way: enable it again (nothing starts or stops),
        at most once every UNLOADED_RETRY_SECONDS.

        Never at the first sight of it. A `darkbloom stop` you type in a Terminal disables the
        agent before the provider shows 'draining' (fake_darkbloom.drain has the same order), and
        enabling it then would have `unloaded` start Darkbloom again against your stop. So the
        agent must read disabled across AGENT_OFF_SECONDS (AGENT_OFF_LOOK_SECONDS apart, same
        provider session); a drain, load, command, gap or enabled reading forgets the sighting."""
        o = self.o
        last = getattr(self, 'enable_at', None)
        if (
            self.scope
            or not self.active()
            or provider_busy(raw)
            or finite(last) and 0 <= now - last < UNLOADED_RETRY_SECONDS
        ):
            self.agent_off = None
            return
        with o.lock:
            if o.state.get('pending') or o.state.get('requestedModel') or o.worker and o.worker.is_alive():
                self.agent_off = None
                return
        if o.command_lock.locked():
            self.agent_off = None
            return
        session = session_key(raw)
        seen = getattr(self, 'agent_off', None)
        if seen and seen[0] == session and 0 <= now - seen[2] < AGENT_OFF_LOOK_SECONDS:
            return  # looked a moment ago
        if o.service_disabled() is not True:
            self.agent_off = None
            return
        if not seen or seen[0] != session or not 0 <= now - seen[2] <= AGENT_OFF_GAP_SECONDS:
            self.agent_off = (session, now, now)  # the first sight
            return
        self.agent_off = (session, seen[1], now)
        if now - seen[1] < AGENT_OFF_SECONDS:
            return
        self.agent_off = None
        self.enable_at = now
        if o.enable_service():
            log.info(
                'Darkbloom served with its launch agent disabled for %d min; enabled it again.'
                % ((now - seen[1]) // 60)
            )

    def unloaded(self, now, live):
        """Darkbloom's launch agent is enabled but launchd doesn't have it loaded: a relaunch
        failed (Sep 29 08:19: `darkbloom restart` drained, then "launchctl bootstrap failed: 5:
        Input/output error"; nothing ran until it was bootstrapped by hand). `darkbloom stop`
        disables the agent, so this is never a user's stop. Load it again as login would, at
        most once every UNLOADED_RETRY_SECONDS."""
        o = self.o
        if not o.plist_path.exists() or o.service_disabled() is not False or o.service_loaded() is not False:
            self.unloaded_since = None
            return False
        if getattr(self, 'unloaded_since', None) is None:
            self.unloaded_since = now
        if now - self.unloaded_since < STOPPED_GRACE_SECONDS:
            self.say(
                'Darkbloom is not running: its background service did not start again. BloomGauge '
                'starts it at %s unless it comes back.' % clock(self.unloaded_since + STOPPED_GRACE_SECONDS)
            )
            return True
        last = getattr(self, 'bootstrap_at', None)
        if finite(last) and 0 <= now - last < UNLOADED_RETRY_SECONDS:
            self.say(
                'Darkbloom is not running, and starting its background service did not work. '
                'BloomGauge tries again at %s; check Darkbloom on the Mac.' % clock(last + UNLOADED_RETRY_SECONDS)
            )
            return True
        # Loading the agent starts Darkbloom: a repair, under the restart budget and its gates
        # (guardian_budget; G1's scope allows it under Autopilot, holds it after a stop).
        refused = o.guardian_check(
            'manager.unloaded',
            'recovery',
            'Darkbloom’s launch agent is enabled but not loaded (a relaunch failed).',
            record=True,
            action='bootstrap',
            down=True,
            service_disabled=False,
        )
        if refused:
            self.say('Darkbloom is not running: its background service did not start again. ' + refused)
            return True
        first = last is None
        self.bootstrap_at = now
        loaded = o.bootstrap_service()
        account, device = (live or {}).get('account') or '', (live or {}).get('device') or ''
        if first or loaded:
            log_event(
                o,
                account,
                device,
                now,
                'manager-notice',
                None,
                'Darkbloom stopped and its background service did not start again (a restart failed). '
                + ('BloomGauge started it.' if loaded else 'Starting it did not work yet.'),
            )
        if loaded:
            # A repair that worked is good news: quiet hours the owner turned on hold its push
            # (stall_control); they are off by default.
            log_event(o, account, device, now, 'recovered', None, 'Darkbloom’s background service was started again.')
        self.say(
            'Darkbloom stopped and its background service did not start again. '
            + ('BloomGauge started it; it is loading.' if loaded else 'Starting it did not work; BloomGauge tries again later.')
        )
        return True

    def settle(self, now, m, raw, current):
        o = self.o
        notes = []
        with o.lock:
            if not self.active():
                return
            state = o.state.setdefault('manager', {})
            changed = False
            good = state.get('lastGood') or {}
            if not hold_error(current) and (
                good.get('model') != current or not 0 <= now - good.get('at', 0) < 600
            ):
                state['lastGood'] = {'model': current, 'at': now}
                changed = True
            recovery = state.pop('recovery', None)
            if recovery:
                changed = True
                notes.append(
                    '%s became ready after a delayed load. Automatic control continues.' % current
                    if current == recovery.get('failedTarget')
                    else '%s is ready again. Automatic control continues.' % current
                )
            if state.get('watchdog'):
                state.pop('watchdog')
                changed = True
            home = state.get('home') or {}
            if pinned(home) and home.get('model') == current and (
                home.get('failures') or home.get('failedAt')
            ):
                home.update(failures=0)  # the pick is serving: its earlier failures are moot
                home.pop('failedAt', None)
                changed = True
            hold = state.get('homeRetry') or {}
            if hold and hold.get('model') == current:
                state.pop('homeRetry')
                changed = True
            counts = state.get('blockCounts') or {}
            if current in counts:  # it loaded: a later failure is blocked 24 h again
                counts.pop(current)
                if not counts:
                    state.pop('blockCounts')
                changed = True
            excursion = state.get('excursion')
            if excursion and excursion.get('target') != current:
                finish_excursion(state, now, 'the serving model changed', 'changed')
                changed = True
            fallback = state.get('pairFallback') or {}
            trip = state.get('excursion') or {}
            if (
                fallback
                and current not in (fallback.get('pair'), fallback.get('solo'))
                and not (trip.get('target') == current and not trip.get('endReason'))
            ):
                state.pop('pairFallback')  # the user chose something else (an excursion returns)
                changed = True
            if changed:
                o.save()
            account, device = o.state.get('account', ''), o.state.get('device', '')
        for note in notes:
            log_event(o, account, device, now, 'manager', current, readable(note))

    def recover(self, now, settings, live, raw, current, m):
        """After a failed automatic switch: wait briefly for the target, then restore."""
        o = self.o
        rec = m['recovery']
        age = now - rec.get('at', now)
        if rec.get('attempts', 0) >= RESTORE_ATTEMPTS:
            self.give_up(now, rec)
            return True
        busy = provider_busy(raw)
        what = self.what(settings, raw, current, rec.get('at', now))
        grace = self.grace(rec.get('failedTarget'))
        # Darkbloom says outright that its drain or switch failed (BloomGauge's own, or yours by
        # On): nothing is loading and nothing will, so the target gets no grace (watch's first
        # repair goes at once for the same reason; Oct 15: "Checking until 6:06 PM whether it
        # loads" for 3 min on a Mac whose old model sat with admission closed).
        if (
            (age < grace and not self.failed_drain(raw, now))
            or busy == 'draining'
            or (busy and age < self.window(raw))
        ):
            self.say(
                '%s. Checking until %s whether it loads, then restoring %s.'
                % (what, clock(rec.get('at', now) + grace), rec.get('previous'))
            )
            return True
        home = self.home(settings, live, current, now, raw=raw) or {}
        candidates = [
            rec.get('previous'),
            home.get('model'),
            (m.get('lastGood') or {}).get('model'),
            current,
        ]
        target = next(
            (
                c
                for c in candidates
                if c
                and not hold_error(c)
                and (c != rec.get('failedTarget') or c == rec.get('previous'))
                and not blocked(m, c, now)
            ),
            None,
        )
        return self.dispatch(now, target, 'recovery', settings, live, raw, current, what)

    def watch(self, now, settings, live, raw, current, m):
        o = self.o
        wd = m.get('watchdog') or {}
        start = self.dark_start(settings, raw)
        elapsed = now - start
        ended = (settings.get('lastSwitchResult') or {}).get('at')
        # A drain that timed out or finished is over: no drain allowance, only the loads.
        window = self.window(
            raw, drained=(finite(ended) and start == ended) or admission_closed(raw)
        )
        busy = provider_busy(raw)
        owner = (self.scope or {}).get('selection')  # the Guardian's: the owner's own choice
        home = {'model': owner} if owner else self.home(settings, live, current, now, raw=raw) or {}
        if not owner and home.get('source') == 'fit':
            self.keep_fit(home, now)
        good = None if owner else (m.get('lastGood') or {}).get('model')
        target = home.get('model') or good or current
        if (
            wd.get('attempts', 0) >= 1
            or home.get('failedAt')
            or blocked(m, target, now)
            or retry_hold(m, target, now)
        ):
            target = good if good and not blocked(m, good, now) else target
        # The first restore waits the full window; its one retry follows the failed model's grace.
        # When Darkbloom says outright that a drain or switch timed out or failed, and it is
        # BloomGauge's own (or yours, by On: repairable), nothing will reopen it, so the first
        # repair doesn't wait out the window (Andrew, Sep 29), only for a quiet Mac, 30 min at
        # most (Oct 25: dispatch, quiet_wait_until). A closed admission nobody
        # explains never gets here (tick: stuck); a drain that only finished keeps the window.
        first = start if self.failed_drain(raw, now) else start + window
        # Darkbloom refused the load for memory that clearing the file cache frees (B21): the
        # first restore goes almost at once. Every restore gate (work in flight, a drain, an
        # update, the restart and purge budgets, an outage) still applies after `due`.
        cache = (
            not wd.get('attempts')
            and not self.loaded_since_error(settings, raw)
            and self.cache_refusal(now, live, raw, current, target, m, other=not never_home(home))
        )
        if cache:
            first = min(first, start + CACHE_REFUSAL_SECONDS)
        # G2 (Oct 14: On at 5:27:43 into a dark spell that began at 5:25 got "restores Gemma at
        # 5:38 PM", the window counted from 5:25): a spell that was running when you turned the
        # Manager on has shown it isn't a load about to finish once it has outlasted the grace a
        # failed switch gets, so the first restore goes then, or at On if that is later. Every
        # gate below still holds (work in flight, a drain, an outage, the restart and purge
        # budgets); a spell that begins after On waits the window as before. A home that never
        # loads here (never_home) has no restore to hurry, and its status line keeps the fit story
        # (the last-resort switch, or that no model that fits is downloaded) for the whole wait.
        if (
            not wd.get('attempts')
            and finite(self.on_at)
            and start <= self.on_at
            and not never_home(home)
        ):
            first = min(first, max(self.on_at, start + RESTORE_GRACE_SECONDS))
        failed = (settings.get('lastSwitchFailure') or {}).get('model') or target
        due = max(
            ended + self.grace(failed) if wd.get('attempts', 0) >= 1 and finite(ended) else first,
            self.observed_since + OBSERVE_SECONDS,
        )
        what = self.what(settings, raw, current, start)
        moved = settings.get('lastSwitchFailure') or {}
        if (
            self.scope
            and admission_failed(raw)
            and moved.get('model') not in (None, current)
            and moved_by_bloomgauge(moved, now)  # not your own pick: that one restarts
            and not moved.get('drainedRestartAt')
            and self.repairable(raw)
        ):
            # Oct 24: Manual after the Manager's move failed in the drain. The end of the request
            # it waited for reopens Darkbloom on what it serves (optimizer.restore_drained, once;
            # manual_selection.held_tick), not on the move's target that provider.toml names now,
            # and one still running at the model's time (20 minutes, 26 on Qwen 3.8 27B) gets the
            # auto-force (auto_force_tick).
            self.say(drain_timed_out_text(moved['model'], reopens=current))
            return True
        # A pair you picked that never loaded goes back to the model before it (pick_back): the
        # lines below say so, not "restores the pair".
        back = self.pick_back(now, target, live, raw, False, m) if self.scope else None
        restores = (
            readable('goes back to %s (serving before your pick)' % back['target'])
            if back
            else 'restores %s' % (target or 'the Manager’s model')
        )
        if busy == 'draining' or (busy and elapsed < 2 * window):
            self.say(
                '%s. Darkbloom is %s; BloomGauge %s if nothing loads after it.'
                % (what, busy, restores)
            )
            return True
        held = self.outage_wait(now, back['target'] if back else target, start, window)
        if held:
            self.say('%s. %s' % (what, held))
            return True
        if now < due:
            self.say(
                '%s. %sIf it is still not ready at %s, BloomGauge %s.%s'
                % (
                    what,
                    'It was refused for memory that clearing the macOS file cache frees. '
                    if cache
                    else '',
                    clock(due),
                    restores,
                    fit_status(home),
                )
            )
            return True
        # The last-resort home is a new target, not another try of the one that kept failing.
        fresh = home.get('source') == 'fit' and target == home.get('model') and failed != target
        if (
            finite(wd.get('nextAt'))
            and now < wd['nextAt']
            and (wd.get('early') or not self.changed(wd, settings, live, raw, target))
            and not fresh
        ):
            self.say(
                '%s, and restoring did not work. BloomGauge tries again at %s; check Darkbloom on '
                'the Mac.%s' % (what, clock(wd['nextAt']), fit_status(home))
            )
            return True
        return self.dispatch(now, target, 'watchdog', settings, live, raw, current, what)

    def failed_drain(self, raw, now):
        """Darkbloom says its drain or model switch failed (admission_failed) in a drain
        BloomGauge may repair (its own, or yours by On), and BloomGauge hasn't restored since it
        first saw it closed: the watchdog's first repair skips the window (dispatch then holds it
        while a request is in flight, up to REPAIR_QUIET_SECONDS). After that restore the
        usual window applies again, so a restore that leaves the same state never loops."""
        if not (admission_failed(raw) and self.repairable(raw)):
            return False
        closed_at = (self.drain_record(raw, now) or {}).get('closedAt')
        restored_at = (self.last_command or {}).get('at')
        return not (finite(restored_at) and finite(closed_at) and restored_at >= closed_at)

    def quiet_wait_until(self, now, settings, raw):
        """Oct 25: when the repair of a failed drain stops waiting for a quiet Mac (epoch
        seconds), or None when it doesn't wait: the drain didn't fail (admission_failed), no
        request is in flight (inference_active False), or the cap passed. An unknown flag (None)
        counts as a request in flight, for the cap only. The cap runs from when the failed drain
        was first seen, kept in the saved state per provider session and failure so an app
        restart doesn't start it over; the start is the failure's own time when it is this
        session's and BloomGauge sent no command since (the failed start or switch that left it
        closed; a later command's own drain is a new failure the old time says nothing about),
        else the first sighting."""
        if not admission_failed(raw) or raw.get('inference_active') is False:
            return None
        o = self.o
        key = session_key(raw)
        failure = (settings.get('lastSwitchFailure') or {}).get('at')
        command = settings.get('providerCommand')
        command_at = command.get('at') if isinstance(command, dict) else None
        with o.lock:
            m = o.state.setdefault('manager', {})
            rec = m.get('quietWait')
            if not (
                isinstance(rec, dict)
                and rec.get('session') == key
                and rec.get('failureAt') == failure
                and finite(rec.get('since'))
            ):
                started = raw.get('started_at')
                own = (
                    finite(failure)
                    and failure <= now
                    and (not finite(started) or failure >= started)
                    # Oct 25 review: a failure older than BloomGauge's last command is an earlier
                    # incident in this session (lastSwitchFailure is never cleared), and anchoring
                    # the cap on it ended the wait before it began.
                    and (not finite(command_at) or failure >= command_at)
                )
                rec = {'session': key, 'failureAt': failure, 'since': failure if own else now}
                m['quietWait'] = rec
                o.save()
        until = rec['since'] + REPAIR_QUIET_SECONDS
        return until if now < until else None

    def quiet_wait_text(self, now, settings, raw):
        until = self.quiet_wait_until(now, settings, raw)
        return (
            'A request is still running; the restore waits for it to finish, and Darkbloom takes '
            'nothing new meanwhile (BloomGauge stops waiting at %s).' % clock(until)
        )

    def cache_refusal(self, now, live, raw, current, target, m, other=True):
        """B21: Darkbloom's load error for `target`'s model in this session is a memory refusal,
        and the restore can clear the file cache for it now. A local reload clears it before the
        load when the readings show a cold model blocked by file cache (file_cache_blocked), or
        right after Darkbloom refuses the load again when they show room (Darkbloom doesn't count
        the unloaded weights' pages as free: optimizer.load_after_refusal); either needs the
        purge permission and a recovery this session still allows (refusal_purge_allowed). A
        restart clears it before the start (purge_before_load) when the file cache covers the
        shortfall (purge_credit, as the restore's own memory check counts it). Other load errors,
        or a cleanup that can't run or already didn't help, keep the watchdog's window.

        G5: when the restore goes to another model than the one Darkbloom refused (the home, once
        On or a pin moved the target), the refusal still counts. That restore is a restart, which
        clears the cache first, so it takes the restart's rule below: the cleanup has to be what
        makes the model fit. Not for a home that never loads here (`other` False: never_home)."""
        from optimizer import memory_refused

        o = self.o
        # G5 (Oct 14: On turned the target from the refused GPT-OSS into Gemma and the fast path
        # went off with it).
        away = bool(
            other and target and current and target != current and memory_refused(raw, current)
        )
        if not (target and (away or memory_refused(raw, target)) and loaded(raw, now)[1]):
            return False
        try:
            budget = o.selection_budget(target, live, raw)
            if not budget:
                return False
            # Without the readings (`live`): G4's early restart (refused_with_room) must not end
            # this fast path, or that restart would wait out the window again.
            if self.reloads('watchdog', target, current, m, raw):
                fits = budget['afterUnloadGB'] >= budget['requiredGB']
                return bool(
                    (fits or o.cache_recovery_needed(raw))
                    and o.refusal_purge_allowed(raw, target, now)
                )
            credit = o.purge_credit(target, live, now)
            return bool(
                credit > 0
                and budget['afterUnloadGB'] < budget['requiredGB']
                <= budget['afterUnloadGB'] + credit
            )
        except Exception:
            log.exception('Could not check whether the file cache blocks the restore')
            return False

    def outage_wait(self, now, target, start, window):
        """The readiness watchdog during a Darkbloom-side problem (network_health: network-wide,
        Macs like this one, or the target model): nothing on this Mac fixes it, so no restore,
        a local reload included (Sep 25: 85 min of "verification pending" fleet-wide). A dark
        spell that began before such a problem ended gets the watchdog's window again from its
        end, plus this install's jitter, to come back by itself. The reason to wait, or None."""
        health = getattr(self.o, 'network_health', None)
        if health is None:
            return None
        import network_health

        try:
            outage = health.outage(now, model=target)
            signal = health.signal(now, model=target) if outage else None
            ended = (
                health.ended_outage(now, model=target)
                if not outage and hasattr(health, 'ended_outage')
                else None
            )
        except Exception:
            log.exception('Network health unavailable to the readiness watchdog')
            return None
        if outage:
            return network_health.describe(outage, signal) + (
                ' Not restoring: nothing to fix on this Mac. Waiting for Darkbloom to recover.'
            )
        end = (ended or {}).get('end')
        if finite(end) and finite(start) and start < end:
            due = end + window + (getattr(health, 'jitter', 0) or 0)
            if now < due:
                return (
                    'Darkbloom’s network problem ended at %s; if this Mac is still not ready at '
                    '%s, BloomGauge restores %s.' % (clock(end), clock(due), target or 'the model')
                )
        return None

    def reloads(self, purpose, target, current, m, raw, live=None):
        """This restore is a local reload, not a restart: an idle reload, or the first try on a
        cold but correct selection (a restart is the retry, and also follows a reload that
        can't work: no local endpoint, deferred too often, turned away again and again with
        room to spare: refused_with_room). A drained provider refuses new
        work, a local warm-up included: it needs a restart, as does one whose drain or switch
        timed out (admission closed, never reopened). A stalled session is warm already: its
        restart is the point (the Guardian's 'stall'); a stopped provider must be started."""
        from optimizer import drained_idle

        attempts = (m.get('recovery') if purpose == 'recovery' else m.get('watchdog')) or {}
        return purpose == 'idle' or bool(
            purpose not in ('stopped', 'stall')
            and target == current
            and not attempts.get('attempts')
            and attempts.get('deferred', 0) < RELOAD_DEFERRALS
            and not self.refused_with_room(attempts, target, raw, live)
            and not self.endpoint_missing()
            and not drained_idle(raw)
            and not admission_closed(raw)
        )

    def refused_with_room(self, attempts, target, raw, live):
        """G4: Darkbloom turned the watchdog's or recovery's reload of `target` away
        RELOAD_REFUSALS times in this dark spell (its 429/503, counted in `attempts['refused']`
        by restored) and BloomGauge's own memory check fits the model as it is, no cleanup
        needed. The next try is a restart. Only while nothing is loaded: a restart would take
        down a model that is serving (one of a pair), so then the reload goes on until
        RELOAD_DEFERRALS, as it does without readings to check (`live` None) or when the check
        fails."""
        if live is None or attempts.get('refused', 0) < RELOAD_REFUSALS or raw.get('warm_models'):
            return False
        try:
            budget = self.o.selection_budget(target, live, raw)
        except Exception:
            log.exception('Could not check whether %s has room for the restart', target)
            return False
        return bool(budget and budget['afterUnloadGB'] >= budget['requiredGB'])

    def drain_voids_refusals(self):
        """G4: Darkbloom is draining (its own update or reconnect, a model switch, a stop). A
        drain closes admission, and a local warm-up then gets the same 503 as a capacity refusal
        (0.9.22: "Provider capacity is temporarily unavailable."), so the status and the text
        can't tell them apart. Darkbloom's state shows a drain a few seconds after it begins, and
        a reload sent in between is counted as turned away. So once a drain shows, the refusals
        counted so far in this dark spell are not evidence of anything: the count starts over,
        and a refusal after the drain is the first. A reload sent while the drain shows is never
        made (dispatch waits); the retry count (`deferred`) is not touched. A drain that ends
        before any tick sees it is not caught: it adds one count at most, and it takes two to end
        the reloads, so it matters only after a real refusal, and the restart that follows goes
        through every gate and the restart budget."""
        o = self.o
        with o.lock:
            state = o.state.get('manager')
            changed = False
            for key in ('watchdog', 'recovery'):
                tries = state.get(key) if isinstance(state, dict) else None
                if isinstance(tries, dict) and tries.get('refused'):
                    tries['refused'] = 0
                    changed = True
            if changed:
                o.save()

    def saved_selection(self, target):
        """Outside demand mode a restart serves what Darkbloom's own next start would:
        provider.toml's enabled_models when it lists one or two models (Darkbloom 0.9.10+
        follows it, and `darkbloom restart` re-uses it). Every restart sends `--model`, which
        rewrites that list, so starting only the model Darkbloom serves now would replace a list
        you saved that it hasn't applied yet (Review A4). `target` without such a list; three or
        more models never get here (Guardian.keep stands aside)."""
        try:
            options = self.o.read_options()[1]
        except Exception:
            return target
        listed = toml_models(self.o.home, options)
        saved = selection_key(list(dict.fromkeys(listed))) if listed else None
        return saved or target

    def restart_refused(self, now, target, purpose, what, raw, stopped):
        """Why this restart is held now, else None: one restart-budget check (guardian_budget;
        restore() asks again, and records it, just before the command). Outside demand mode the
        Guardian's own gates come first (guardian_modes.Guardian.hold: a Darkbloom problem, a
        session still being verified, an update) and it asks the budget itself. A repair of a Mac
        that is down is a recovery that may pass the hourly cap once; a stall restart counts
        against the same caps with no such pass (BK Main, Sep 29: G4's original rule), and going
        back to a pair is voluntary. Starting a stopped provider isn't held for a Darkbloom
        outage: a stopped process can't reconnect when it ends (Review A2)."""
        o = self.o
        guardian = getattr(o, 'guardian', None) if self.scope else None
        if guardian is not None:
            return guardian.hold(self.scope, purpose, target, False, raw, now)
        if purpose == 'takeover':
            # Your own step (you turned the Manager on): 'manual' as a person's, never held by
            # the caps or back-off; the safety gates still hold it.
            return o.guardian_check(
                'manager.takeover', 'manual', what, target=target, raw=raw, person=True
            )
        return o.guardian_check(
            'manager.' + purpose,
            'voluntary' if purpose == 'pair' else 'recovery',
            what,
            target=target,
            raw=raw,
            action='start' if stopped else 'restart',
            down=purpose not in ('pair', 'stall'),
        )

    def dispatch(self, now, target, purpose, settings, live, raw, current, what):
        """Start one restore in the worker slot, after cheap in-tick checks."""
        o = self.o
        m = settings.get('manager') or {}
        reason = notice = remember = None
        stopped = purpose == 'stopped'
        if stopped:
            # Readings other than the provider's own must be fresh; it is known to be stopped.
            live = {**live, 'provider': {**live.get('provider', {}), 'online': True, 'memoryGB': 0}}
        if (
            target
            and self.scope
            and purpose in ('watchdog', 'stopped', 'stall')
            and not self.reloads(purpose, target, current, m, raw, live)
        ):
            target = self.saved_selection(target)  # Review A4: never one model over your list
        # A pair you picked that never loaded, with nothing of it serving: back to the model that
        # was serving before the pick (Andrew, Oct 25: S-1, a Mac that waits to "restore" a pair it
        # has no memory for earns nothing). Every gate below is about that model.
        back = (
            self.pick_back(now, target, live, raw, stopped, m)
            if target and self.scope and purpose in ('watchdog', 'stopped')
            else None
        )
        if back:
            target, what = back['target'], back['what']
            notice = None if back['said'] else back['notice']  # logged once per pick
        if not target:
            reason = 'No known-good model to restore.'
        elif finite(m.get('restoreAt')) and now < m['restoreAt']:
            reason = m.get('restoreBlocker') or 'Waiting before retrying the restore.'
        elif (
            not stopped and raw.get('inference_active') is not False and not admission_closed(raw)
        ):
            # A drain that timed out closed admission: what it left running never finishes.
            reason = 'Work is in flight; the restore waits so no accepted request is cancelled.'
        elif not stopped and self.quiet_wait_until(now, settings, raw) is not None:
            reason = self.quiet_wait_text(now, settings, raw)
        elif not stopped and provider_busy(raw) == 'draining':
            reason = 'Darkbloom is draining accepted work; the restore waits for it.'
        else:
            # A restore is not a voluntary move: battery power, the 95 °C line and (for a
            # model served here before) catalog age don't hold it.
            reason = o.environment_reason(live, now, manual=True, move='restore', target=target)
            if not reason:
                budget = o.selection_budget(target, live, raw)
                # The purge frees file cache, not a loaded model's weights: a cold selection
                # (idle-unloaded home) gets the credit too, or the Mac stays dark.
                # A stopped provider's warm list is the last process's: its weights are cache now.
                cold = stopped or not set(members(target)) <= set(raw.get('warm_models') or [])
                credit = (
                    o.purge_credit(target, live, now)
                    if budget and (target != current or cold)
                    else 0
                )
                if not budget:
                    reason = '%s is not available to load right now.' % target
                elif budget['afterUnloadGB'] + credit < budget['requiredGB']:
                    reason = 'Not enough free memory to restore %s yet.' % target
                    # B13: say so when the file cache would have covered it and the cleanup is
                    # what is missing, not memory.
                    if not credit and (target != current or cold):
                        reason += restore_cache_cause(o, budget, target, live, now)
                # Guardian hook: a model Darkbloom refused that can't fit this Mac is not retried.
                held = getattr(o, 'guardian_doesnt_fit', None)
                held = held(target, now) if callable(held) else None
                reason = held if isinstance(held, str) and held else reason
                # A stopped provider's readings are the last process's: its start is the retry.
                # The Guardian serves no other model than the owner chose (no pair_fallback), but
                # for pick_back above.
                fallback = (
                    self.pair_fallback(now, target, live, raw, current, m)
                    if reason and purpose in ('watchdog', 'recovery') and not self.scope
                    else None
                )
                if fallback:
                    # Waiting for this pair would never end (full-pair-ep-48-*-running).
                    pair, (target, notice) = target, fallback
                    old = m.get('pairFallback') or {}
                    refused_at = (raw.get('last_model_load_error') or {}).get('at')
                    recent = old.get('pair') == pair and (
                        0 <= now - old.get('at', 0) < PAIR_REFUSALS_SECONDS
                    )
                    # A fallback that didn't start and is tried again, or the refusal of a
                    # return that restored() counted already, is not a new refusal.
                    counted = recent and (
                        refused_at == old.get('refusedAt')
                        or (finite(refused_at) and refused_at <= old.get('countedAt', 0))
                    )
                    refusals = (old.get('refusals', 0) if recent else 0) + (0 if counted else 1)
                    remember = {
                        'pair': pair,
                        'solo': target,
                        'at': now,
                        'refusedAt': refused_at,
                        'countedAt': old.get('countedAt', 0) if recent else 0,
                        'refusals': max(refusals, 1),
                        'retryAt': now
                        + min(
                            PAIR_RETRY_SECONDS * 2 ** (max(refusals, 1) - 1),
                            PAIR_RETRY_MAX_SECONDS,
                        ),
                    }
                    notice = readable(
                        notice
                        + ' It goes back to the pair once there is enough free memory for it '
                        '(checking from %s).' % clock(remember['retryAt'])
                    )
                    what, reason = notice.split(': it refused')[0], None
        if reason and purpose in ('idle', 'stall'):
            return False  # not a dark Mac: the normal decision (or the stall ladder) keeps the tick
        if reason and purpose == 'takeover':
            self.taking_over(what, reason)  # what serves keeps serving meanwhile: not a dark Mac
            return True
        if reason:
            if stopped:
                self.owe(now, reason)  # the start stays owed while it waits (A2)
            self.say('%s. %s' % (what, 'Restoring %s: %s' % (target, reason) if target else reason))
            return True
        reload = self.reloads(purpose, target, current, m, raw, live)
        # G4 (Oct 14): the restart came early because Darkbloom kept turning the reload away with
        # room to spare (the same call without the readings is the plain deferral rule); said once.
        early = (
            not reload
            and purpose in ('watchdog', 'recovery')
            and self.reloads(purpose, target, current, m, raw)
        )
        refused = None if reload else self.restart_refused(now, target, purpose, what, raw, stopped)
        spell = m.get('recovery' if purpose == 'recovery' else 'watchdog') or {}
        if early and refused and not spell.get('restartedEarly'):
            # The first early restart of this dark spell is held (the restart budget, the
            # Guardian's gates): the reloads go on up to RELOAD_DEFERRALS, as without G4, rather
            # than none being tried until it is allowed. Once it has been made, a held restart
            # just waits, as every held restart does.
            reload, early, refused = True, False, None
        # A local load is a model command too (B19): none while Darkbloom updates itself. A
        # restart or start waits at the restart budget's own 'updating' gate (restart_refused).
        updating = darkbloom_updating(o, now) if reload else None
        if updating and purpose == 'idle':
            with o.lock:  # not a dark Mac: nothing loads, and the tick says why
                o.status = 'waiting'
                o.detail = readable('%s. %s' % (what, updating))
            return True
        if updating and purpose == 'takeover':
            self.taking_over(what, updating)
            return True
        if updating:
            self.say('%s. Restoring %s: %s' % (what, target, updating))
            return True
        if not reload:
            held = getattr(getattr(o, 'stall', None), 'held', None)
            if refused and purpose == 'stall' and callable(held):
                held(now, refused)  # the ladder's status says why; it asks again later
            if refused and purpose in ('pair', 'stall'):
                return False  # the normal decision (or the stall ladder) keeps the tick
            if refused and purpose == 'takeover':
                self.taking_over(what, refused)
                return True
            if refused:
                if stopped:
                    self.owe(now, refused)
                self.say('%s. Restoring %s: %s' % (what, target, refused))
                return True
        with o.lock:
            if (
                o.update_guard.active()
                or not self.guarding(o.state, (self.scope or {}).get('scope'))
                or o.state.get('pending')
                or o.state.get('requestedModel')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.command_lock.locked()
            ):
                return purpose != 'stall'  # a stall restart that didn't start: the ladder retries
            stall = getattr(getattr(o, 'stall', None), 'status', None) or {}
            o.state['pending'] = {
                'model': target,
                'previous': current,
                'at': now,
                'kind': 'manager-restore',
                'purpose': purpose,
                **(
                    {'takeoverId': (m.get('takeover') or {}).get('id')}
                    if purpose == 'takeover'
                    else {}
                ),
                # B23: the stall restart is for a Mac Darkbloom pays no base reward (its wording;
                # the restart budget counts it as any stall restart).
                **(
                    {'stallTrigger': stall.get('trigger')}
                    if purpose == 'stall' and stall.get('trigger') in ('base', 'user')
                    else {}
                ),
                'reload': reload,
                'session': session_key(raw),
                **({'fallbackFrom': remember['pair']} if remember else {}),
                **({'pickBack': {'id': back['id'], 'pick': back['pick']}} if back else {}),
                **({'guardian': self.scope['scope']} if self.scope else {}),
            }
            if remember:
                o.state.setdefault('manager', {})['pairFallback'] = remember
            if back and isinstance(o.state.get('pickFrom'), dict):
                o.state['pickFrom']['said'] = True  # the notice is logged once per pick
            early_refusals = 0
            if early:  # said once per dark spell, whatever happens to the restart
                tries = (o.state.get('manager') or {}).get(
                    'recovery' if purpose == 'recovery' else 'watchdog'
                )
                if isinstance(tries, dict) and not tries.get('restartedEarly'):
                    tries['restartedEarly'] = True
                    early_refusals = tries.get('refused', 0)
            o.save()
            o.status = 'switching'
            verb = 'Loading' if reload else 'Starting' if stopped else 'Restoring'
            o.detail = readable(
                '%s Starting it and checking it is warm.' % what
                if purpose == 'takeover'
                else '%s. %s %s and verifying it is warm.'
                % (what, 'Restarting' if purpose == 'stall' else verb, target)
            )
            self.dark_text = None if purpose in ('idle', 'stall', 'takeover') else o.detail
            o.worker = threading.Thread(
                target=self.restore,
                args=(
                    target,
                    purpose,
                    live['account'],
                    live['device'],
                    self.dark_start(settings, raw) or now,
                ),
                daemon=False,
            )
            o.worker.start()
        if notice:
            log_event(o, live['account'], live['device'], now, 'manager-notice', target, notice)
        if early_refusals:
            log_event(
                o, live['account'], live['device'], now, 'manager', target,
                readable(
                    'Darkbloom turned the reload of %s away %d times and the Mac has room for it, '
                    'so BloomGauge restarts it instead of trying again.' % (target, early_refusals)
                ),
            )  # fmt: skip
        return True

    def pair_return(self, now, settings, live, raw, current, m):
        """Serving one model of a pair Darkbloom refused (pair_fallback): back to the pair once
        its retry time has come, BloomGauge's memory check fits it, the Mac is idle and a
        voluntary move may run (battery, heat), while the home is still the pair (a pin) or the
        one-model stand-in. A home the manager chose on its own evidence (history, Macs like
        yours) or another pin keeps the model. Returns True only when the restore started;
        otherwise the normal decision keeps the tick."""
        fallback = m.get('pairFallback') or {}
        pair = fallback.get('pair')
        home = m.get('home') or {}
        o = self.o
        stand_in = home.get('source') in ('current', recommend.SOURCE) and home.get('model') == current
        if (
            not pair
            or current != fallback.get('solo')
            or not finite(fallback.get('retryAt'))
            or now < fallback['retryAt']
            or not (not home or stand_in or home.get('model') == pair)
            or (pinned(home) and home.get('model') != pair)
            or raw.get('inference_active') is not False
            or provider_busy(raw)
            or (finite(m.get('restoreAt')) and now < m['restoreAt'])
            or o.environment_reason(live, now, manual=True, target=pair)
        ):
            return False
        with o.lock:
            if (
                o.update_guard.active()
                or o.state.get('pending')
                or o.state.get('requestedModel')
                or (o.worker and o.worker.is_alive())
                or (o.warmup_worker and o.warmup_worker.is_alive())
                or o.command_lock.locked()
            ):
                return False
        budget = o.selection_budget(pair, live, raw)
        if not budget or budget['afterUnloadGB'] + o.purge_credit(pair, live, now) < budget[
            'requiredGB'
        ]:
            return False
        # A voluntary move: the restart budget, and the moment just after Darkbloom's base-reward
        # check (guardian_hold); until then the solo model keeps serving.
        if o.guardian_hold(now, 'manager.pair', pair, raw, 'Going back to the pair %s.' % pair):
            return False
        return self.dispatch(
            now,
            pair,
            'pair',
            settings,
            live,
            raw,
            current,
            readable('There is enough free memory for %s again' % pair),
        )

    def pair_fallback(self, now, target, live, raw, current, m):
        """(solo model, why) when the pair to restore is the serving pair, Darkbloom refused a
        member this session (its load gate: loaded() load_failed) and BloomGauge's memory
        check can't fit the pair either; else None. The member that loaded (warm, serving)
        comes first, then the other member unless Darkbloom refused it; each must fit alone
        now and not be blocked. A pair only short of memory for a while, with no refusal from
        Darkbloom, keeps waiting as before."""
        models = members(target)
        if (
            len(models) != 2
            or target != current
            or selection_key(raw.get('advertised_models')) != target
            or not finite(raw.get('written_at'))
            or not -5 < now - raw['written_at'] < 15
            or not loaded(raw, now)[1]
        ):
            return None
        o = self.o
        pair = o.selection_budget(target, live, raw)
        if pair and pair['afterUnloadGB'] >= pair['requiredGB']:
            return None
        refused = (raw.get('last_model_load_error') or {}).get('model')
        if refused not in models:
            return None
        warm = raw.get('warm_models') if isinstance(raw.get('warm_models'), list) else []
        order = [x for x in models if x in warm] + [
            x for x in models if x not in warm and x != refused
        ]
        for solo in order:
            if blocked(m, solo, now) or retry_hold(m, solo, now):
                continue
            budget = o.selection_budget(solo, live, raw)
            if not budget or budget['afterUnloadGB'] + o.purge_credit(
                solo, live, now
            ) < budget['requiredGB']:
                continue
            return solo, readable(
                'Darkbloom can’t load %s together on this Mac: it refused %s, and there isn’t '
                'enough free memory for both. BloomGauge serves %s alone%s instead of waiting '
                'for the pair.'
                % (
                    target,
                    refused,
                    solo,
                    ', which is already loaded,' if solo in warm else '',
                )
            )
        return None

    def pick_back(self, now, target, live, raw, stopped, m):
        """The way back when `target`, the Guardian's owner selection, is a pair you picked (a
        Manual set of two) that never loaded: {'target': the model before, 'pick': the pair,
        'id': the pick's request, 'what', 'notice'}, else None. The model before is what Darkbloom
        was serving when you pressed Confirm (state['pickFrom'], pick_origin). Only when no model
        of the pair is loaded and either BloomGauge's memory check says the pair can't fit now (or
        isn't available) or a restore of it already failed, and the model before fits now. A pair
        that half loaded keeps serving what loaded, a pair that may still load waits, and the
        Guardian still never serves a model you didn't pick except this one way back, within
        PICK_BACK_SECONDS of the pick. The pair is not tried again by itself: you pick it again.
        (The Manager has its own, pair_fallback.)"""
        o = self.o
        if not self.scope or len(members(target)) != 2:
            return None
        origin = self.pick_on_file(target, now)
        if not origin:
            return None
        before = origin['from']
        warm = [] if stopped or not isinstance(raw.get('warm_models'), list) else raw['warm_models']
        if set(members(target)) & set(warm):
            return None  # a model of the pair serves: nothing to go back from
        try:
            budget = o.selection_budget(target, live, raw)
            tight = bool(budget) and (
                budget['afterUnloadGB'] + o.purge_credit(target, live, now) < budget['requiredGB']
            )
            short = tight or not budget
            back = o.selection_budget(before, live, raw)
            room = bool(
                back
                and back['afterUnloadGB'] + o.purge_credit(before, live, now) >= back['requiredGB']
            )
        except Exception:
            log.exception('Could not check the way back from a pick that did not load')
            return None
        # Guardian hook: a model Darkbloom refused that can't fit this Mac is not asked again.
        held = getattr(o, 'guardian_doesnt_fit', None)
        held = held(before, now) if callable(held) else None
        failed = (m.get('watchdog') or {}).get('attempts', 0) >= 1
        if not (short or failed) or not room or (isinstance(held, str) and held):
            return None
        why = (
            'there isn’t enough free memory for it'
            if tight
            else 'it isn’t available to load right now'
            if short
            else 'restoring it failed'
        )
        what = readable('Your pick %s didn’t load: %s' % (target, why))
        notice = readable(
            '%s. BloomGauge goes back to %s, which %s serving before it.'
            % (what, before, 'was' if len(members(before)) == 1 else 'were')
        )
        return {
            'target': before,
            'pick': target,
            'id': origin.get('id'),
            'what': what,
            'notice': notice,
            'said': bool(origin.get('said')),
        }

    def pick_on_file(self, target, now):
        """A copy of the record of the pick of `target` (state['pickFrom'], pick_record) while it
        can still be used, else None."""
        with self.o.lock:
            return copy.deepcopy(pick_record(self.o.state.get('pickFrom'), now, target))

    def pick_settled(self, selection, raw, ready, now):
        """Keep this Mac earning's tick: the pick on file is over once the launch settings name
        something else, or the pair is loaded and accepted (`ready`: loaded() without a load
        error, and Darkbloom advertises that pair, not the session before it). Not a pick made
        after this tick's readings (`now`), or while a command is in flight: the settings
        `selection` and the readings still name what ran before it."""
        o = self.o
        with o.lock:
            origin = o.state.get('pickFrom')
            if not isinstance(origin, dict):
                return
            if o.state.get('pending') or (finite(origin.get('at')) and origin['at'] >= now):
                return
            if selection == origin.get('pick') and not (
                ready and same_selection(raw, origin.get('pick'))
            ):
                return
            o.state.pop('pickFrom', None)
            o.save()

    def endpoint_missing(self):
        from provider_control import endpoint_issue

        try:
            return bool(endpoint_issue(self.o.read_options()[1]))
        except Exception:
            return False  # the restore reads the settings again and waits

    def restore(self, target, purpose, account, device, dark_at):
        """Worker: force-load `target` (restart only if needed, never --force) and verify warm."""
        import autopilot
        from optimizer import ExternalChange, NothingSent, drained_idle
        from prewarm import WarmupDeferred, WarmupError

        o = self.o
        start = time.time()
        success = attempted = False
        stage, code, detail, command_at = 'preflight', 'unknown', '', None
        takeover = purpose == 'takeover'
        with o.command_lock:
            try:
                # Taking over from a Manual set of 3+: read_options can't name that selection,
                # and the start replaces it (launch_settings).
                selection, options, environment = (
                    o.launch_settings() if takeover else o.read_options()
                )
                raw = o.read_state()
                with o.lock:
                    pending = copy.deepcopy(o.state.get('pending')) or {}
                stopped = purpose == 'stopped'
                # A provider loading its startup models (every 30 s writes) is running.
                running = matching_process(process_identity(raw)) is True and state_fresh(
                    raw, time.time()
                )
                # A drain disables launchd recovery until the start that follows it; when none
                # followed, the provider runs drained with its launch agent disabled. That is
                # not the user's `darkbloom stop` (which ends the process): restart it, and the
                # start enables the launch agent again.
                disabled = o.service_disabled()
                closed = drained_idle(raw) or admission_closed(raw)
                fenced = disabled is True and running and not stopped and closed
                if (
                    o.stop.is_set()
                    or not self.guarding(o.state, pending.get('guardian'))
                    or pending.get('kind') != 'manager-restore'
                    or pending.get('model') != target
                    or session_key(raw) != pending.get('session')
                    or (raw and device_id(raw) != device)
                    or (disabled is not False and not fenced)
                    or running != (not stopped)
                ):
                    raise ExternalChange('The provider stopped or changed before the restore.')
                downloaded = downloaded_models(o, raw)
                listed = many_models(o.home, options, downloaded=downloaded, for_commands=True)
                if listed and not takeover:  # you asked the Manager to replace your list
                    # provider.toml lists 3+ models (Darkbloom's own list, models still
                    # downloading included): `start --model` would replace it. Checked again
                    # here, under the command lock, because the list can change between the
                    # Guardian's check (Guardian.keep) and now.
                    raise ExternalChange(
                        'Darkbloom is set to run %d models, and a restart would replace that '
                        'list. Nothing was sent.' % listed
                    )
                if not stopped and closed and not self.repairable(raw):
                    # Only BloomGauge's own drain is repaired (Review A1); dispatch checked too.
                    raise ExternalChange(
                        'Darkbloom’s drain was not BloomGauge’s; it is left as it is.'
                    )
                if not stopped and (
                    (raw.get('inference_active') is not False and not closed)
                    or provider_busy(raw) == 'draining'
                ):
                    raise Blocked('Work arrived before the restore; no request was cancelled.')
                idle = purpose == 'idle'
                if idle and not (target == selection and same_selection(raw, target)):
                    raise Blocked('The selection changed; there is nothing to reload.')
                if pending.get('reload') and target == selection and same_selection(raw, target):
                    # The right model is selected but cold: load it through the local endpoint,
                    # unless Darkbloom began updating itself since dispatch (B19; nothing sent).
                    updating = darkbloom_updating(o)
                    if updating:
                        raise Blocked(updating)
                    if not idle:
                        log_event(
                            o,
                            account,
                            device,
                            start,
                            'manager',
                            target,
                            'Loading %s through the local endpoint; it was selected but not loaded.'
                            % target,
                        )
                    attempted, stage, command_at = True, 'verify', time.time()
                    try:
                        success = bool(
                            o.perform_prewarm(
                                target, raw, options, deadline=time.time() + 240, move='restore'
                            )
                        )
                    except (WarmupDeferred, NothingSent) as error:
                        # Nothing was loaded (a recheck just before the local request, or a
                        # launchctl or settings read that failed; or Darkbloom itself turned the
                        # warm-up away, 429/503): a retry after RESTORE_RETRY_SECONDS, not a
                        # failed reload or restore. restored counts the refusals too (G4).
                        attempted, code = False, 'reload-deferred'
                        if getattr(error, 'code', None) == 'warmup-capacity':
                            code = 'reload-refused'
                        detail = str(error) or 'The provider changed before the reload.'
                    except WarmupError as error:
                        code = getattr(error, 'code', None) or 'warmup-failed'
                    return
                # Darkbloom Autopilot (enrolled, or a command running) or 0.9.15: no `start
                # --model` (autopilot.py), before any cleanup or budget record. Guardian revives
                # an enrolled Mac with `darkbloom restart` (Optimizer.restart_service).
                ap_refused = autopilot.refusal(o.autopilot_state(raw, options))
                if ap_refused is not None:
                    raise Blocked(str(ap_refused))
                # A restart that reloads the same cold model needs the cleanup as much as a
                # switch (a reload of it recovers the cache in perform_prewarm instead).
                cold = stopped or not set(members(target)) <= set(raw.get('warm_models') or [])
                tried = target != selection or cold
                purged = tried and o.purge_before_load(target)
                if purged:
                    fresh = o.read_state()
                    if session_key(fresh) != session_key(raw):
                        raise ExternalChange('The provider changed during file-cache cleanup.')
                    raw = fresh
                live = o.live or {}
                if stopped:
                    live = {
                        **live,
                        'provider': {**live.get('provider', {}), 'online': True, 'memoryGB': 0},
                    }
                budget = o.selection_budget(target, live, raw)
                if (
                    not budget
                    or budget['afterUnloadGB'] < budget['requiredGB']
                    or o.environment_reason(
                        live, time.time(), manual=True, move='restore', target=target
                    )
                ):
                    if purged and budget and budget['afterUnloadGB'] < budget['requiredGB']:
                        # The cleanup didn't free enough: no credit for an hour, as after a
                        # switch, or every retry purges again while the Mac stays dark.
                        with o.lock:
                            o.state['purgeShortfall'] = {
                                'model': target,
                                'at': time.time(),
                                'kind': 'restore',
                            }
                            o.save()
                    if budget and budget['afterUnloadGB'] < budget['requiredGB'] and tried:
                        # B13: the cache is why, not heat or readings.
                        raise Blocked(
                            restore_cache_blocked(target, purged, getattr(o, 'purge_skip', None))
                        )
                    raise Blocked('Memory, heat or fresh readings changed before the restore.')
                # The restart budget has the last word (guardian_budget): the Guardian's keep-warm
                # outside demand mode counts as 'guardian.*', the manager's as 'manager.*'. A
                # stall restart counts against the same caps with no pass for a down Mac (BK
                # Main, Sep 29); starting a stopped provider is a 'start' (no outage hold, A2).
                who = ('guardian.' if pending.get('guardian') else 'manager.') + purpose
                # The restart you asked for is yours (beta 54): 'manual', never refused by the
                # budget's caps or back-off; its safety gates still hold it.
                user = (
                    purpose == 'stall' and pending.get('stallTrigger') == 'user'
                ) or takeover
                person = {'person': True} if user else {}
                budget_kind = 'manual' if user else 'voluntary' if purpose == 'pair' else 'recovery'
                action = 'start' if stopped else 'restart'
                base = pending.get('stallTrigger') == 'base'  # B23: no base reward (wording)
                if purpose == 'stall':
                    # A preview first: a refusal must not leave the ladder's step recorded.
                    refused = o.guardian_check(
                        who,
                        budget_kind,
                        'Restarting %s (stall).' % target,
                        target=target,
                        raw=raw,
                        down=False,
                        service_disabled=disabled,
                        **person,
                    )
                    if refused:
                        raise Blocked(refused)
                    if not o.stall.confirm_restart(account, device, raw, target, {}, time.time()):
                        # The ladder records its restart step here, once every check has passed.
                        raise Blocked('Work resumed or the stall changed before the restart.')
                refused = o.guardian_check(
                    who,
                    budget_kind,
                    'Restoring %s (%s).' % (target, purpose),
                    target=target,
                    raw=raw,
                    record=True,
                    action=action,
                    down=purpose not in ('pair', 'stall', 'takeover'),
                    service_disabled=disabled,
                    **person,
                )
                if refused:
                    raise Blocked(refused)  # nothing sent: retried after RESTORE_RETRY_SECONDS
                log_event(
                    o,
                    account,
                    device,
                    start,
                    'switching',
                    target,
                    readable(
                        '%s %s (%s). No accepted work is cancelled; --force is never used.'
                        % (
                            'Starting' if takeover else 'Restoring',
                            target,
                            {
                                'watchdog': 'readiness watchdog',
                                'stopped': 'provider stopped',
                                'pair': 'enough free memory for the pair again',
                                'takeover': 'you turned the Manager on',
                                'stall': 'Darkbloom paid this Mac no base reward'
                                if base
                                else 'no work reached it while demand held',
                            }.get(purpose, 'failed switch'),
                        )
                    ),
                )
                attempted, stage, command_at = True, 'start', time.time()
                if not stopped:
                    self.commanded(target, command_at)
                # `start --model target`, or a plain `darkbloom restart` while Darkbloom serves
                # every downloaded model by its own setting and that is the target: `--model`
                # would turn enabled_models = [] into a fixed list (B52, restart_same).
                if takeover:
                    # Your step replaces what runs: always `start --model target`, never a plain
                    # `darkbloom restart` of the list it replaces.
                    o.command(target, options, environment)
                else:
                    o.restart_same(
                        target, options, environment, who, 'Restoring %s (%s)' % (target, purpose),
                        raw=raw,
                    )  # fmt: skip
                stage = 'verify'
                expected = o.started_launch(options, environment)
                success = o.verify_started(
                    target,
                    raw.get('started_at'),
                    360,
                    expected,
                    MEMORY_WAIT_SECONDS,
                    move='restore',
                )
                if not success and o.target_serving_after_wait(
                    target, raw.get('started_at'), device, expected
                ):
                    success = True
                if not success:
                    failure = getattr(o, 'verification_failure', None)
                    code = getattr(failure, 'code', None) or 'readiness-timeout'
            except Blocked as error:
                detail = str(error)
            except autopilot.REFUSED as error:
                attempted, stage, detail = False, 'preflight', str(error)  # nothing was sent
            except ExternalChange as error:
                detail = str(error) or 'The provider changed during the restore.'
            except subprocess.TimeoutExpired:
                code = 'startup-timeout' if stage == 'start' else code
            except Exception:
                code = 'startup-command' if stage == 'start' else 'unknown'
            finally:
                self.restored(
                    target,
                    purpose,
                    account,
                    device,
                    (command_at, dark_at),
                    (attempted, success, stage, code, detail),
                )

    def restored(self, target, purpose, account, device, times, outcome):
        command_at, dark_at = times
        attempted, success, stage, code, detail = outcome
        o = self.o
        end = time.time()
        duration = max(0, end - command_at) if command_at else 0
        if purpose == 'idle':
            return self.reloaded(target, account, device, command_at, end, outcome)
        if purpose == 'stopped':
            if attempted:  # once sent, a stop after it isn't restarted again
                self.last_command = {**(self.last_command or {}), 'restarted': True}
            else:
                self.owe(end, detail or 'the start could not be sent yet')  # still owed (A2)
        try:
            selection = o.read_options()[0]
        except Exception:
            selection = None
        drained = False  # the start failed in Darkbloom's own drain (a request outlasted it)
        if attempted and not success and stage == 'start':
            with o.lock:
                before = (o.state.get('pending') or {}).get('session')
            drained = self.start_drained(before)
        notices = []
        with o.lock:
            pending = o.state.pop('pending', None) or {}
            fallback_from = pending.get('fallbackFrom')
            pick_back = pending.get('pickBack')  # your pair never loaded: back to the model before
            guardian = pending.get('guardian')  # the Guardian's: the owner's pick, not a home
            o.previous = None
            o.idle_since = None
            m = o.state.setdefault('manager', {})
            home = {} if guardian else m.get('home') or {}
            m['lastAction'] = {'action': purpose, 'model': target, 'at': end, 'success': success}
            if not attempted:
                # e.g. launch settings that cannot be read (the watchdog still runs, _tick)
                detail = (
                    detail or 'Darkbloom’s settings or status could not be read; nothing was sent.'
                )
                m['restoreAt'] = end + RESTORE_RETRY_SECONDS
                m['restoreBlocker'] = detail
                text = 'Restoring %s is waiting: %s' % (target, detail)
                if code in ('reload-deferred', 'reload-refused'):
                    # After RELOAD_DEFERRALS of these, the next try is a restart (dispatch); after
                    # RELOAD_REFUSALS of Darkbloom's own refusals when the model has room (G4).
                    key = 'recovery' if purpose == 'recovery' else 'watchdog'
                    if key == 'watchdog' or m.get(key):
                        tries = m[key] = m.get(key) or {}
                        tries['deferred'] = tries.get('deferred', 0) + 1
                        if code == 'reload-refused':
                            tries['refused'] = tries.get('refused', 0) + 1
            else:
                m.pop('restoreAt', None)
                m.pop('restoreBlocker', None)
                if purpose == 'takeover' and (m.get('takeover') or {}).get('id') in (
                    None,
                    pending.get('takeoverId'),
                ):
                    # Its one start was sent: a failure is the watchdog's. Not a newer takeover's
                    # (Manual, then On again while this start was still being verified).
                    m.pop('takeover', None)
                o.state['lastSwitchResult'] = {
                    'at': end,
                    'outcome': 'recovered' if success else 'failed',
                }
            if attempted and success:
                o.state['expectedModel'] = target
                o.state['lastSwitchAt'] = end
                o.state.pop('rollbackModel', None)
                pair = m.get('pairFallback') or {}
                if purpose == 'pair' and pair.get('pair') == target:
                    if home.get('source') == 'current' and home.get('model') == pair.get('solo'):
                        # The stand-in home goes with it; the pair is home again (choose_home).
                        m.pop('home', None)
                        home = {}
                    # Only the refusals stay (a new one within a week waits longer).
                    m['pairFallback'] = {
                        k: pair[k] for k in ('pair', 'at', 'refusals', 'refusedAt', 'countedAt') if k in pair
                    }
                failed = (m.pop('recovery', None) or {}).get('failedTarget')
                m.pop('watchdog', None)
                if pinned(home) and home.get('model') != target:
                    home['failedAt'] = end
                if purpose == 'takeover' and not held_home(home) and home.get('model') != target:
                    m['home'] = home = {'model': target, 'source': 'current', 'at': end}
                if pick_back:
                    # The pick is over: it is not asked again, and its card says what happened.
                    o.state.pop('pickFrom', None)
                    back_text = event_text(
                        o,
                        readable(
                            'Your pick %s didn’t load. Now serving %s, which %s serving before it.'
                            % (
                                pick_back.get('pick'),
                                target,
                                'was' if len(members(target)) == 1 else 'were',
                            )
                        ),
                    )
                    result = o.state.get('manualResult')
                    if isinstance(result, dict) and result.get('id') == pick_back.get('id'):
                        # Not "already running", as a pair confirmed again that never loaded says.
                        result['status'], result['detail'] = 'failed', back_text
                text = (
                    back_text + ' Pick it again to retry.'
                    if pick_back
                    else 'Now serving %s alone instead of %s. Automatic control continues.'
                    % (target, fallback_from)
                    if fallback_from
                    else 'The Manager took over: now serving %s%s. Automatic control continues.'
                    % (target, ' alone' if len(members(target)) == 1 else '')
                    if purpose == 'takeover'
                    else 'There was enough free memory for %s again: serving the pair. Automatic control continues.'
                    % target
                    if purpose == 'pair'
                    else 'Restored %s after the switch to %s failed. Automatic control continues.'
                    % (target, failed)
                    if purpose == 'recovery'
                    else 'Started %s again: Darkbloom had stopped and its restart switch was off. Automatic control continues.'
                    % target
                    if purpose == 'stopped' and (self.last_command or {}).get('why')
                    else 'Started %s again: Darkbloom had stopped after a switch. Automatic control continues.'
                    % target
                    if purpose == 'stopped'
                    else 'Restarted %s for a fresh session after Darkbloom stopped paying this Mac’s base reward. Automatic control continues.'
                    % target
                    if purpose == 'stall' and pending.get('stallTrigger') == 'base'
                    else 'Restarted %s for a fresh session after no work reached it. Automatic control continues.'
                    % target
                    if purpose == 'stall'
                    else 'Watchdog restored %s after %d min with no ready model. Automatic control continues.'
                    % (target, max(0, end - dark_at) // 60 + 1)
                )
                if guardian:  # Keep this Mac earning, with automatic control off
                    text = text.replace('Automatic control continues.', 'Your model choice is unchanged.')
                if pinned(home) and home.get('model') != target and home.get('model') != fallback_from:
                    text += (
                        ' Your pick %s could not be restored; pick it again to retry.'
                        % home['model']
                    )
                if not (fallback_from or pick_back):  # dispatch already explained the fallback
                    notices.append(text)
            elif attempted:
                o.state['lastSwitchFailure'] = {
                    'model': target,
                    'stage': stage,
                    'code': code,
                    'recovery': 'failed',
                    'recoveryCode': 'restore-not-ready',
                    'at': end,
                    'elapsedSeconds': duration,
                    'by': 'manager',  # its own move (watch: Manual after it failed)
                }
                if selection:
                    o.state['expectedModel'] = selection
                if target == home.get('model') and not drained:
                    # Home: a retry hold; a pin: a failure. Not after a drain that gave up: the
                    # target never started, so nothing was learned about it.
                    self.hold_target(m, target, end)
                text = (
                    drain_timed_out_text(target, restoring=True)
                    if drained
                    else 'Restoring %s did not verify.' % target
                )
                pair = m.get('pairFallback') or {}
                if purpose == 'pair' and pair.get('pair') == target:
                    # Darkbloom refused it again: the next try waits twice as long.
                    pair['refusals'] = pair.get('refusals', 0) + 1
                    pair['at'] = pair['countedAt'] = end
                    pair['retryAt'] = end + min(
                        PAIR_RETRY_SECONDS * 2 ** (pair['refusals'] - 1), PAIR_RETRY_MAX_SECONDS
                    )
                    text = 'Going back to %s did not work: Darkbloom could not load both. BloomGauge tries again from %s if there is room.' % (
                        target,
                        clock(pair['retryAt']),
                    )
                if purpose == 'recovery':
                    rec = m.get('recovery') or {}
                    rec['attempts'] = rec.get('attempts', 0) + 1
                    rec['at'] = end
                    m['recovery'] = rec
                else:
                    wd = m.get('watchdog') or {}
                    if finite(wd.get('nextAt')) and command_at < wd['nextAt']:
                        # A state change ended the back-off early (changed): that one retry
                        # failed, so the back-off holds until its time with no further early
                        # retry (Darkbloom relaunching a crashing provider is a new session
                        # every time).
                        wd['early'] = True
                    else:
                        wd.pop('nextAt', None)  # this restore took the back-off's turn
                        wd['attempts'] = wd.get('attempts', 0) + 1
                    if wd.get('attempts', 0) >= RESTORE_ATTEMPTS:
                        back_off(wd, end, o.live)
                        notices.append(
                            'No model is ready and two restores did not work. BloomGauge tries again at %s; if that fails too, ask in Darkbloom’s Slack.'
                            % clock(wd['nextAt'])
                        )
                    m['watchdog'] = wd
            text = readable(text)
            notices = [readable(note) for note in notices]
            o.status = 'optimizing' if success else 'waiting'
            o.detail = text
            self.dark_text = None if success else text
            o.next_identity = 0
            o.save()
        if attempted:
            kind = 'recovered' if success else 'failed'
            log_event(o, account, device, end, kind, target, text, duration)
        for note in notices:
            log_event(o, account, device, end, 'manager-notice', target, note)

    def give_up(self, now, rec):
        """Two failed restores after a failed switch: the watchdog's back-off takes over and the
        user is told (notice and phone push). Automatic control stays on, so a dark Mac is
        still restored later."""
        o = self.o
        with o.lock:
            if not self.active():
                return
            m = o.state.setdefault('manager', {})
            m.pop('recovery', None)
            wd = m['watchdog'] = back_off(m.get('watchdog') or {}, now, o.live)
            detail = (
                'Restoring after the failed switch to %s did not work twice. Automatic control stays on. BloomGauge tries again at %s; if that fails too, ask in Darkbloom’s Slack.'
                % (rec.get('failedTarget'), clock(wd['nextAt']))
            )
            detail = readable(detail)
            o.status = 'waiting'
            o.detail = self.dark_text = detail
            o.save()
            account, device = o.state.get('account', ''), o.state.get('device', '')
        log_event(o, account, device, now, 'manager-notice', rec.get('failedTarget'), detail)

    def changed(self, wd, settings, live, raw, target):
        """A watchdog back-off ends early when Darkbloom started a new session after it began (a
        restart by the user or by Darkbloom), or when free memory grew by at least `target`'s own
        memory estimate (room for the whole model) since then."""
        started = raw.get('started_at')
        if finite(started) and finite(wd.get('since')) and started > wd['since']:
            return True
        free = (live.get('hardware') or {}).get('memoryAvailableGB')
        if not (finite(free) and finite(wd.get('freeGB'))):
            return False
        rows = self.o.candidates({}, {}, live, settings)
        size = next((r.get('memoryGB') for r in rows if r.get('id') == target), None)
        return finite(size) and size > 0 and free - wd['freeGB'] >= size

    def grace(self, model):
        """Seconds a failed `model` gets to come up before a restore: this Mac's p90 load time
        (start command returned -> verified ready, so without a >= 0.9.9 drain, which the
        failed switch already waited out) over its last LOAD_SAMPLES successful switches to it
        in 30 days (load_timed), once there are GRACE_MIN_SAMPLES, never under
        RESTORE_GRACE_SECONDS."""
        now = time.time()
        with self.o.lock:
            loads = (self.o.state.get('manager') or {}).get('loadSeconds') or {}
            rows = copy.deepcopy(loads.get(model) or []) if isinstance(loads, dict) else []
        values = sorted(
            r[1]
            for r in rows
            if isinstance(r, list)
            and len(r) == 2
            and finite(r[0])
            and 0 <= now - r[0] < HOME_WINDOW
            and finite(r[1])
            and r[1] > 0
        )
        seconds = RESTORE_GRACE_SECONDS
        if len(values) >= GRACE_MIN_SAMPLES:
            seconds = max(seconds, values[math.ceil(0.9 * len(values)) - 1])
        return seconds

    def load_timed(self, model, seconds, now):
        """A switch to `model` was verified ready `seconds` after its start command returned
        (caller holds o.lock). Kept per model, the last LOAD_SAMPLES in 30 days, for grace()."""
        if not model or not finite(seconds) or seconds <= 0:
            return
        m = self.o.state.setdefault('manager', {})
        loads = m.get('loadSeconds') if isinstance(m.get('loadSeconds'), dict) else {}
        rows = [
            r
            for r in loads.get(model) or []
            if isinstance(r, list)
            and len(r) == 2
            and finite(r[0])
            and 0 <= now - r[0] < HOME_WINDOW
        ]
        loads[model] = (rows + [[now, seconds]])[-LOAD_SAMPLES:]
        m['loadSeconds'] = loads

    # ---- hooks from the switch, manual and external-change paths (caller holds o.lock) ----

    def hold_target(self, m, model, now):
        """A failed auto-chosen target: blocked 24 h, 48 h, then 96 h while it keeps failing (a
        model that becomes ready starts over); home retries with a doubling hold; pins never.
        Recommended's target is an automatic choice like any other: blocked, so following gives
        way to what serves (recommend.follow) instead of trying it again as home."""
        home = m.get('home') or {}
        if model == home.get('model') and home.get('source') != recommend.SOURCE:
            if pinned(home):
                home['failures'] = home.get('failures', 0) + 1
                if home['failures'] >= 2:
                    home['failedAt'] = now
                note_hold(model, 'pick', 0, home['failures'])
                return
            failures = (m.get('homeRetry') or {}).get('failures', 0) + 1
            m['homeRetry'] = {
                'model': model,
                'failures': failures,
                'at': now,
                'until': now + min(BLOCK_SECONDS, HOME_RETRY_SECONDS * 2 ** (failures - 1)),
            }
            note_hold(model, 'home', (m['homeRetry']['until'] - now) / 60, failures)
        else:
            counts = m.setdefault('blockCounts', {})
            counts[model] = counts.get(model, 0) + 1
            m.setdefault('blocked', {})[model] = now + min(
                BLOCK_MAX_SECONDS, BLOCK_SECONDS * 2 ** (counts[model] - 1)
            )
            note_hold(model, 'target', (m['blocked'][model] - now) / 60, counts[model])
            m['blocked'] = {k: v for k, v in m['blocked'].items() if finite(v) and v > now}

    def not_taken(self, target):
        """After a command: why the provider is not serving `target` (for the status), or None."""
        o = self.o
        try:
            raw = o.read_state()
        except (OSError, ValueError):
            raw = {}
        # 0.9.10 loads its startup models before it registers, writing only every 30 s:
        # that is starting, not stopped.
        running = matching_process(process_identity(raw)) is True and state_fresh(raw, time.time())
        if not running:
            return 'Darkbloom stopped after the switch to %s' % target
        advertised = selection_key(raw.get('advertised_models'))
        if advertised == target:
            return None
        try:
            plist, options, _ = o.read_options(plist_only=True)
        except Exception:
            plist, options = None, []
        pinned_models = toml_selection(o.home, options)
        return (
            'Darkbloom restarted with %s instead of %s '
            '(provider.toml enabled_models: %s; launch agent: %s)'
            % (advertised or 'no model', target, pinned_models or 'not set', plist or 'unreadable')
        )

    def start_drained(self, before, switch=False):
        """The `darkbloom start` (`switch`: `darkbloom switch`) that just failed died in
        Darkbloom's own drain (drain_timed_out) of the provider session recorded before it
        (`before`, a session_key). A daemon-state that still shows the drain running gets a few
        seconds to show its end (it is rewritten about every 2 s, and the CLI may exit first);
        any other state, or none, is not a drain."""
        o = self.o
        for attempt in range(DRAIN_SETTLE_TRIES):
            try:
                latest = o.read_state()
            except Exception:
                return False
            if drain_timed_out(before, latest, switch):
                return True
            draining = bool(
                before and session_key(latest) == before and provider_busy(latest) == 'draining'
            )
            if (
                not draining
                or attempt + 1 == DRAIN_SETTLE_TRIES
                or o.stop.wait(DRAIN_SETTLE_SECONDS)
            ):
                return False
        return False

    def switch_failed(
        self, request_kind, previous, target, recovered, attempted, failure, now, drained=False
    ):
        """Replaces 'pause after a failed automatic switch'. Returns False for legacy paths.
        `drained`: the start failed in Darkbloom's own drain (drain_timed_out): the target never
        started, so it is not held back; the recovery below still restores what served."""
        o = self.o
        if request_kind != 'demand' or not self.active():
            return False
        m = o.state.setdefault('manager', {})
        if attempted and failure is not None and target != previous and not drained:
            self.hold_target(m, target, now)
        if recovered or failure is None or not attempted:
            m.pop('recovery', None)
            if not recovered:
                m['retryAt'] = now + RETRY_SECONDS
        else:
            m['recovery'] = {
                'failedTarget': target,
                'previous': previous,
                'at': now,
                'attempts': 1 if failure.get('recoveryCode') == 'restore-not-ready' else 0,
            }
            try:
                selection = o.read_options()[0]
            except Exception:
                selection = None
            if selection in (target, previous):
                o.state['expectedModel'] = selection
        m['lastAction'] = {'action': 'switch', 'model': target, 'at': now, 'success': False}
        if recovered:
            log_event(
                o,
                o.state.get('account', ''),
                o.state.get('device', ''),
                now,
                'manager-notice',
                previous,
                readable(
                    'Restored %s after the switch to %s failed. Automatic control continues; %s is held back.'
                    % (previous, target, target)
                ),
            )
        return True

    def note_move(self, m, previous, target, demand_kind, proposal, now):
        """Keep a real automatic move in m['moves'] for its grade (move_grade.py; log only, the
        caller holds o.lock and saves). Never raises."""
        try:
            rec = move_grade.move(
                previous,
                target,
                move_grade.kind_of(demand_kind, proposal),
                getattr(self.recommender, 'last', None),
                proposal,
                now,
            )
            if rec:
                book = move_grade.Book(m.get('moves') if isinstance(m.get('moves'), list) else None)
                book.record(rec)
                m['moves'] = book.calls
        except Exception:
            log.exception('Could not keep a move for grading')

    def grade_moves(self, now):
        """Background: grade the kept moves whose window has passed (move_grade.py, the
        advisor's grading on paid figures) and log each grade. Changes no decision."""
        o = self.o
        if now - getattr(self, '_moves_graded_at', -math.inf) < move_grade.EVERY_SECONDS:
            return
        self._moves_graded_at = now
        with o.lock:
            saved = (o.state.get('manager') or {}).get('moves')
            if not isinstance(saved, list) or not move_grade.Book(saved).due(now):
                return
            book = move_grade.Book(copy.deepcopy(saved))
            account, device = o.state.get('account', ''), o.state.get('device', '')
        pending = book.pending()
        try:
            earned, _ = o.demand_auto.evidence(account, device, book.models(), now)
            minutes, own = move_grade.inputs(earned, book)
            book.grade(minutes, recommend.shared_hours(), now, own)
        except Exception:
            log.exception('Grading moves failed; trying again next time')
            return
        if not book.dirty:
            return
        graded = {(c['at'], c['model']): c['grade'] for c in pending if 'grade' in c}
        with o.lock:
            m = o.state.setdefault('manager', {})
            for c in m.get('moves') or ():
                g = graded.get((c.get('at'), c.get('model'))) if isinstance(c, dict) else None
                if g and 'grade' not in c:
                    c['grade'] = g
            o.save()
        for c in pending:
            if 'grade' in c:
                move_grade.note_grade(c, now)

    def switch_deferred(self, request_kind, target, now):
        """A manager move deferred before its command (caller holds o.lock): nothing was sent,
        so it is retried after a short, growing wait, not on every tick (each try purges,
        lists models and fetches the catalog)."""
        if request_kind != 'demand' or not self.active():
            return
        m = self.o.state.setdefault('manager', {})
        last = m.get('deferred') or {}
        count = (
            last.get('count', 0) + 1
            if last.get('model') == target
            and finite(last.get('at'))
            and 0 <= now - last['at'] < 2 * RETRY_SECONDS
            else 1
        )
        m['deferred'] = {'model': target, 'count': count, 'at': now}
        m['retryAt'] = now + min(RETRY_SECONDS, DEFER_RETRY_SECONDS * 2 ** (count - 1))

    def switch_done(
        self, request_kind, request_id, pending, previous, target, success, decision, now
    ):
        o = self.o
        if request_kind.startswith('manual'):
            return self.manual_finished(
                request_id, target, (o.state.get('manualResult') or {}).get('status')
            )
        if request_kind != 'demand' or not success or not self.active():
            return False
        m = o.state.setdefault('manager', {})
        m.pop('retryAt', None)
        m.pop('deferred', None)
        m['lastAction'] = {
            'action': pending.get('demandKind'),
            'model': target,
            'at': now,
            'success': True,
        }
        proposal = ((decision or {}).get('manager') or {}).get('proposal') or {}
        self.note_move(m, previous, target, pending.get('demandKind'), proposal, now)
        if pending.get('demandKind') == 'excursion' and proposal.get('target') == target:
            finish_excursion(m, now, 'another excursion started', 'replaced')
            m.pop('arming', None)
            m['excursion'] = {
                'target': target,
                'from': previous,
                'startedAt': now,
                'leftAt': pending['at'] if finite(pending.get('at')) else now,
                'predictedUsdPerHour': proposal.get('predictedUsdPerHour'),
                'reason': proposal.get('reason'),
                'maxMinutes': proposal.get('maxMinutes')
                if finite(proposal.get('maxMinutes'))
                else EXCURSION_MAX_MINUTES,
                'evidence': proposal.get('evidence'),
            }
            if proposal.get('kind'):  # 'rule' or 'explore': that lane's excursion
                m['excursion']['kind'] = proposal['kind']
            if proposal.get('kind') == explore.KIND:
                explore.started(m, target, now)
                bloom_events.emit(
                    'explore.start',
                    model=target,
                    previous=previous,
                    mine=round((proposal.get('predictedUsdPerHour') or 0) * recommend.HUNDREDTHS),
                    theirs=round(((proposal.get('evidence') or {}).get('fromUsdPerHour') or 0) * recommend.HUNDREDTHS),
                )
        elif target == (m.get('home') or {}).get('model'):
            end = ((decision or {}).get('manager') or {}).get('excursionEnd') or {}
            finish_excursion(m, now, end.get('reason') or 'came back', end.get('code'))
            m.pop('homeRetry', None)
        return True

    def manual_queued(self, request_id, model, unchanged=False, trial=None, current=None):
        """A manual pick while the manager runs becomes the pin; automatic control resumes after.
        `trial` (hours in TRIAL_HOURS, or 0: until you end it): a trial instead of a pin, from the
        home model (else `current`, the model serving now); it starts when the switch lands."""
        o = self.o
        if not self.active():
            return False
        m = o.state.setdefault('manager', {})
        if trial is not None:
            m['resume'] = {
                'id': request_id,
                'model': model,
                'trial': {
                    'hours': trial or None,
                    'at': time.time(),
                    'from': (m.get('home') or {}).get('model') or current,
                    'evidence': self.trial_evidence(),
                },
            }
        elif unchanged:
            m['home'] = pin(model, time.time())
            finish_excursion(m, time.time(), 'you picked a model', 'manual')
        else:
            m['resume'] = {'id': request_id, 'model': model}
        return True

    def trial_evidence(self):
        """Home's pay figures for a trial's ledger row and "home would likely have paid", from
        the excursions' latest context (cached; no I/O): the same keys as a proposal's
        evidence (excursions.propose), so excursions.book prices home the same way."""
        data = getattr(self, 'excursions', None)
        lock = getattr(data, 'lock', None)
        if lock is None:
            return {}
        with lock:
            x = copy.deepcopy(data.value) if isinstance(data.value, dict) else {}
        network = x.get('homeNetwork') or {}
        out = {
            'homeUsdPerHour': excursions.rounded(x.get('homeUsdPerHour'), 5),
            'homeBasis': x.get('homeBasis'),
            'homeWallUsdPerHour': excursions.rounded(x.get('homeWallUsdPerHour'), 5),
            'homeNetworkUsdPerHour': excursions.rounded(network.get('usdPerHour'), 5),
            'homeNetworkSpread': excursions.rounded(network.get('spread')),
            'homeNetworkSource': network.get('source'),
            'homeNetworkDedicated': network.get('dedicated'),
            'homeNetworkRequests': excursions.rounded(network.get('requests'), 1),
            'memoryGB': x.get('memoryGB'),
        }
        return {k: v for k, v in out.items() if v is not None}

    def manual_finished(self, request_id, model, status):
        o = self.o
        bloom_events.emit(
            'pick.done',
            model=model or (o.state.get('manualResult') or {}).get('model'),
            req=request_id,
            status=status,
            why='operation-interrupted' if status == 'interrupted' else None,
        )
        trial = ((o.state.get('manager') or {}).get('resume') or {}).get('trial')
        why = None
        if isinstance(trial, dict) and status in ('recovered', 'failed') and model:
            try:
                raw = o.read_state()
            except (OSError, ValueError):
                raw = {}
            why = load_failure_text(o, raw, model, None, again=False).rstrip('.') + (
                ', so the trial didn’t start and %s kept serving.'
                % model_name(o, trial.get('from') or o.state.get('expectedModel'))
            )
        return resume_manual(o.state, request_id, model, status, why)

    def end_trial(self, now):
        """End now (the control endpoint's 'end-trial', kept as an alias of 'end-excursion'):
        end_excursion_now."""
        return self.end_excursion_now(now, missing='No trial is running.')

    def end_excursion_now(
        self,
        now,
        missing='No trial or switch-rule trip is running. If a switch is still under way, '
        'try again once it finishes.',
    ):
        """Go back now (the control endpoint's 'end-excursion'; 'end-trial' too): your trial, or a
        trip your switch rule started, ends and the Manager goes back to the home model on its
        next decision. A trial whose switch is still running goes home as soon as it lands; a rule
        trip only exists once its switch lands (switch_done), so before that this says to try again
        (the page hides "Go back now" until then). A rule
        trip ended this way holds that rule for an hour (switch_rules.REARM_SECONDS, decision 13).
        Returns the model."""
        o = self.o
        with o.lock:
            m = o.state.get('manager') or {}
            trip, resume = m.get('excursion'), m.get('resume') or {}
            rule = isinstance(trip, dict) and trip.get('kind') == switch_rules.KIND
            if self.active() and (is_trial(trip) or rule):
                if not trip.get('endReason'):
                    end_excursion(o.state, 'you ended it', now, 'ended')
                model, home = trip.get('target'), trip.get('from')
            elif isinstance(resume.get('trial'), dict):
                rule = False
                resume['trial']['ended'] = True
                model, home = resume.get('model'), resume['trial'].get('from')
            else:
                raise ValueError(missing)
            o.save()
            o.status = 'optimizing'
            o.detail = (
                'You ended the switch-rule trip to %s. Going back to %s; that rule waits %d '
                'minutes before it switches again.'
                % (
                    model_name(o, model),
                    model_name(o, home) if home else 'the Manager’s model',
                    switch_rules.REARM_SECONDS // 60,
                )
                if rule
                else 'You ended the trial of %s. Going back to %s.'
                % (
                    model_name(o, model),
                    model_name(o, home) if home else 'the Manager’s model',
                )
            )
            detail = o.detail
            account, device = o.state.get('account', ''), o.state.get('device', '')
        log_event(o, account, device, now, 'manager', model, detail)
        return model

    def external(self, now, settings, live, raw, current):
        """The serving model changed outside BloomGauge: keep it (a pin), never pause or revert.

        Returns True once handled. False: nothing to adopt yet (stopped, or a selection that
        disagrees with what the daemon advertises); the caller still runs the watchdog.
        """
        o = self.o
        online = live.get('provider', {}).get('online')
        if not online or not same_selection(raw, current):
            with o.lock:
                if not online and not o.state.get('pending'):
                    o.state['expectedModel'] = current  # nothing to adopt while stopped
                o.status = 'waiting'
                offered = raw.get('advertised_models')
                if not isinstance(offered, list):
                    offered = []
                offered = [x for x in offered if isinstance(x, str)]
                o.detail = (
                    'Darkbloom is not running.'
                    if not online
                    # After Darkbloom Autopilot is turned off, Darkbloom offers its whole list
                    # until one model is picked: say that, not "no model".
                    else 'Darkbloom still offers %d models. Pick one model to finish; the '
                    'Manager then keeps it running.' % len(offered)
                    if len(offered) >= 3 and not selection_key(offered)
                    else 'Darkbloom advertises %s while its launch settings select %s. Holding until they agree; a dark Mac is still restored.'
                    % (selection_key(raw.get('advertised_models')) or 'no model', current)
                )
            return False
        m = settings.get('manager') or {}
        own = {
            (m.get('recovery') or {}).get('failedTarget'),
            (m.get('recovery') or {}).get('previous'),
            (m.get('home') or {}).get('model') if pinned(m.get('home')) else None,
            # Its own start, seen after the app reopened mid-takeover (Fable, Oct 13): not a pick.
            (m.get('takeover') or {}).get('target'),
        } - {None}
        failed = settings.get('lastSwitchFailure') or {}
        if (
            moved_by_bloomgauge(failed, now)
            and finite(failed.get('at'))
            and 0 <= now - failed['at'] < LATE_FINISH_SECONDS
        ):
            own.add(failed.get('model'))  # its own switch, finished by Darkbloom after it failed here
        with o.lock:
            if o.state.get('pending') or o.state.get('expectedModel') != settings.get(
                'expectedModel'
            ):
                return
            o.state['expectedModel'] = current
            o.state['lastSwitchAt'] = now
            o.state.pop('rollbackModel', None)
            if current in own or hold_error(current):
                detail = 'Now serving %s.' % current
            else:
                state = o.state.setdefault('manager', {})
                state['home'] = pin(current, now, 'external')
                for key in ('recovery', 'retryAt'):
                    state.pop(key, None)
                finish_excursion(state, now, 'the model was changed outside BloomGauge', 'external')
                detail = (
                    'The serving model changed outside BloomGauge to %s. Holding it as your pick; the manager will not switch away from it.'
                    % current
                )
            detail = readable(detail)
            o.status = 'optimizing'
            o.detail = detail
            o.save()
        account, device = live.get('account', ''), live.get('device', '')
        log_event(o, account, device, now, 'manager', current, detail)
        return True

    def load_failed(self, now, settings, current):
        """A verified model failed to load again after reconnecting: recover, do not pause."""
        o = self.o
        with o.lock:
            m = o.state.setdefault('manager', {})
            previous = settings.get('rollbackModel')
            trip = m.get('excursion')
            text = None
            if is_trial(trip) and trip.get('target') == current:
                # Your trial's model: the trial ends with the reason, never blocked (you chose
                # it), and home comes back through recovery as for any failed load.
                try:
                    raw = o.read_state()
                except (OSError, ValueError):
                    raw = {}
                outcome = getattr(o, 'retry_outcome', None)
                text = load_failure_text(
                    o,
                    raw,
                    current,
                    trip.get('from') or previous,
                    retried=outcome(trial_key(trip), current) if callable(outcome) else None,
                )
                end_excursion_in(m, text, now, 'load-failed')
                previous = trip.get('from') or previous
            elif current != previous:
                self.hold_target(m, current, now)
            m['recovery'] = {
                'failedTarget': current,
                'previous': previous,
                'at': now,
                'attempts': 0,
            }
            o.state.pop('rollbackModel', None)
            o.status = 'waiting'
            o.detail = readable(
                text
                or 'Darkbloom reported that %s failed to load after reconnecting. Restoring %s unless it recovers.'
                % (current, previous)
            )
            o.save()
