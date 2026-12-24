"""Event log: what the Manager, a model pick or a Darkbloom command did, and why. A small
rotating file (events.log) next to bloom.log, plus the newest events in memory, for the
diagnostic report.

bloom.log says what went wrong; this says what happened and in what order, so a stalled
switch or a flipped Manager can be read back from a report. One line per event:

    2026-10-25T00:47:51-0500 pick.received model=Example-7B from=mac confirm=yes req=83df8202

Only codes from the table below, model names, counts, whole seconds and minutes, and percents
are ever written: never earnings, accounts, devices, tokens, request text, paths, addresses or
emails. Every value goes through a fail-closed guard first (_guard): a code that is not in the
table is written as 'other', anything else that does not look exactly right is left out, and
fields an event does not list are dropped. report_events() rebuilds each event from its parsed
line through the same guard instead of copying text, so a hand-edited events.log can't leak
either.

emit() and its variants are one-line hooks in code that must not change behavior: they never
raise, wait at most LOCK_WAIT for the lock, and swallow every file error (the event then lives
in memory only). The module imports nothing but the standard library, not even bloom_log, so
any module can import it cheaply.
"""

import collections
import datetime
import logging
import math
import os
import re
import threading
import time

RING = 300  # newest events kept in memory
READ_LIMIT = 20000  # the most events events_between() looks through: every file, about a month
MAX_BYTES = 1024 * 1024  # size events.log reaches before it rotates
FILES = 4  # events.log and events.log.1 to .3: about a month at a few hundred events a day
LOCK_WAIT = 0.2  # seconds an emit waits for the lock before it gives the event up
HINT_SECONDS = 30  # how long a hint() waits for the mode change it explains
READ_BYTES = 2 * 1024 * 1024  # the most report_events() reads from one file
TABLE_MAX = 256  # throttle and change-only keys remembered
NAME = 'events.log'
OTHER = 'other'  # what a coded value that is not in the table is written as


def _words(text):
    """The words of `text` as a tuple, ending in 'other' (what anything unlisted becomes)."""
    return tuple(text.split()) + (OTHER,)


# =============================================================================================
# THE TABLE. Which events exist, the fields each takes in line order, and what each field may
# hold. Hooks only pass values; a new code is added here, nowhere else. A value outside its
# list is written as 'other', never as free text. Each list ends with 'other' for that reason,
# so a list is every value a line can carry.
# =============================================================================================

# MODES: the Manager's mode (mode.change from and to). Emitted by note_mode(), called once per
# tick from Optimizer._tick in optimizer.py. It takes the raw state names too: 'observe' counts
# as off, 'demand' and the old 'week', 'optimize' and 'combo' count as on.
MODES = _words('on off')
_MODE_ALIASES = {'observe': 'off', 'demand': 'on', 'week': 'on', 'optimize': 'on', 'combo': 'on'}

# SOURCES: where a pick came from (pick.received from). Emitted by ManualSelection.admit and
# admit_set in manual_selection.py, from their `source` argument.
SOURCES = _words('mac phone')

# WHY: the reason, in one vocabulary for mode.change, pick.done, op.blocked and darkbloom.cmd.
#   mode.change    set with hint() just before the mode is set: user-on and user-off
#                  (ModeConfirm.manual and manager_change in mode_confirm.py, OptimizerControl.
#                  advance, Optimizer.pause_automatic), pick and pick-done (manual_selection.py,
#                  resume_manual in manager.py), blocked
#                  (Optimizer.pause_internal), startup (Optimizer.__init__), recovery and auto
#                  (Optimizer.trial_then_manager_now, the Autopilot paths in optimizer.py).
#   pick.done      why a pick ended as it did (manual_selection.py run_set and run_start),
#                  e.g. drain-timeout, readiness-timeout, operation-interrupted.
#   op.blocked     why the Manager stopped (OptimizerControl.block in optimizer_control.py).
#   control.request  user: the owner sent it from the Mac or the phone; setup: setup sent it for
#                  them (control_log.py).
#   darkbloom.cmd  why a command went out (optimizer.py, provider_control.py, darkbloom_setup.py,
#                  autopilot_view.py, guardian_idle.py): a person's action (user-*), a Manager
#                  dispatch purpose (watchdog, stopped, stall, pair, idle, takeover, recovery),
#                  a decision (home, excursion, end-excursion, return-home), a pick that
#                  restarts because the request in its way is hung (pick-hung), or a forced
#                  restart after a wait gave up (drain-timeout, drain-timeout-20min,
#                  no-finish-30min, runaway-gemma-20min), or a pause (battery-pause: Pause on
#                  battery, user-pause: Pause now; guardian_pause.py). The minutes in these names are
#                  stable labels, not the limits: the limits are per model (serving_now.py
#                  auto_force_seconds and runaway_seconds; drain-timeout-20min goes at 26 minutes
#                  on Qwen 3.8 27B).
WHY = _words(
    'user-on user-off user-start user-stop user-restart user-force pick pick-hung pick-done '
    'startup recovery blocked auto manager watchdog stopped stall pair idle takeover home excursion '
    'end-excursion return-home drain-timeout drain-timeout-20min no-finish-30min '
    'runaway-gemma-20min readiness-timeout operation-interrupted setup autopilot battery-pause '
    'user-pause user'
)

# CODES: what blocked or timed out a turn-on or a pick (op.blocked code, op.timeout code). The
# `code` of OptimizerControl.block and fail_operation in optimizer_control.py, the Autopilot
# refusals in autopilot.py, and the codes of the Refusals (provider_control.py) and warm-up errors
# raised in optimizer.py.
CODES = _words(
    'review timeout plan-changed provider-changed session-changed provider-stopped start-failed '
    'endpoint-setup readiness changed operation verification interrupted update provider-setup '
    'multi-model provider-status identity model-scope catalog serving-unavailable saved-pool '
    'wider-list autopilot darkbloom-0.9.15 darkbloom-busy readiness-changed readiness-timeout '
    'work-arrived loaded-model-unconfirmed cache-recovery-limited cache-readings '
    'model-load-error class-drought drained model-selection no-plan not-ready provider-config '
    'provider-offline unknown'
)

# ACTIONS: what the person can do about a block (op.blocked action). The `action` of
# OptimizerControl.block in optimizer_control.py.
ACTIONS = _words('retry controller configure upgrade manual')

# STEPS: where a turn-on or a pick is (op.step, op.wait and op.timeout step). Emitted by
# OptimizerControl.advance in optimizer_control.py and by ManualSelection in manual_selection.py.
STEPS = _words(
    'turn-on provider-start provider-status provider-busy drain readiness takeover pick switch '
    'restart verify restore idle cache memory'
)

# STATUSES: how a step or a pick stands (op.step status, pick.done status). The turn-on
# operation's statuses (pending, starting, waiting, active, blocked, cancelled) and a pick's
# results (queued, working, completed, failed, recovered, unchanged, interrupted, cleared,
# not-needed), from optimizer_control.py and manual_selection.py.
STATUSES = _words(
    'pending starting waiting active blocked cancelled queued working running started done '
    'completed failed recovered unchanged interrupted cleared not-needed'
)

# COMMAND_KINDS: what was sent to Darkbloom (darkbloom.cmd kind). Emitted where the command is
# sent or refused first: command_models, command_switch, restart_service, run_force_restart,
# bootstrap_service and enable_service (launchctl) in optimizer.py, provider_control.py,
# darkbloom_setup.py (login, logout), autopilot_view.py, guardian_idle.py write_cli (idle);
# hold and release (`darkbloom addon hold|release`) in guardian_pause.py, sandbox-pause,
# sandbox-resume and sandbox-setup (`darkbloom sandbox pause|resume|setup`) in sandbox_control.py.
COMMAND_KINDS = _words(
    'start stop restart restart-force switch models status autopilot-on autopilot-off idle '
    'login logout bootstrap enable hold release sandbox-pause sandbox-resume sandbox-setup'
)

# RESULTS: how a command ended (darkbloom.cmd result). 'refused*' means it was not sent: the
# refusals that autopilot_view.py, provider_control.py and optimizer.py raise before sending.
RESULTS = _words(
    'ok failed timeout busy refused refused-autopilot refused-busy refused-version cancelled '
    'skipped'
)

# ADMISSION: whether Darkbloom takes new work (op.wait, service.state and request.watch
# admission). Read in serving_now.py and provider_reporting.py.
ADMISSION = _words('open draining closed unknown')

# YESNO: the booleans (pick.received confirm, service.state loaded and disabled, shadow.home
# agree). The one list without 'other': a value that is not a bool, 0, 1, yes or no is left out.
YESNO = ('yes', 'no')

# The shadow Manager (1.65 shadow work) emits shadow.move and shadow.home; its lists:
# MOVE_WHY: why it would move (shadow.move why).
MOVE_WHY = _words('pay-gain stuck errors hint')
# MOVE_HOW: how the move would be made (shadow.move how).
MOVE_HOW = _words('live restart')
# CONFIDENCE: how sure it is (shadow.move and shadow.home conf).
CONFIDENCE = _words('low mid high')
# OLD_MOVE: what the current Manager did meanwhile (shadow.move old).
OLD_MOVE = _words('hold same')

# NOMODEL_WHY: what Darkbloom itself says about an empty Mac (nomodel.alert why). Emitted by
# no_model_watch.py from the notification loop: memory (a load was refused for memory), autopilot
# (Autopilot is on and nothing was loaded) or other.
NOMODEL_WHY = _words('memory autopilot')
# TIERS: what a Recommended model's expected pay rests on (recommend.change tier;
# expected_pay.py: this Mac's own pay, Macs like yours, or the network's rough figure).
TIERS = _words('own class network')
# The Standard rule's guard (switch_rules.estimate_veto) emits standard.veto when expected pay
# (expected_pay) stops a switch the pay test would have made; its list:
# VETO_WHY: what stopped it (standard.veto why).
VETO_WHY = _words('no-estimate not-switchable not-ahead')
# The Manager's own decision, one line when it changes (manager.decide, from Manager.decide in
# manager.py), and the models it weighed for it (manager.weigh, one line each, written with it).
# DECISIONS: what it decided (manager.decide action): the `action` of manager.decide().
DECISIONS = _words('hold excursion end-excursion return-home blocked move')
# GATES: why no model may be proposed now (manager.decide gate): evidence `gate`, spaces as -.
GATES = _words('off paused no-home pinned away daily-limit dwell environment')
# WEIGH_WHY: why a weighed model was not eligible (manager.weigh why): the evidence row's `why`,
# spaces as -. An eligible model has no why.
WEIGH_WHY = _words(
    'home not-available not-selected pair gemma-pair memory blocked cooling-down '
    'openrouter-marks-it-degraded no-evidence no-home-rate under-1.5x-home gain-too-small '
    'not-enough-checks-yet not-ahead-at-every-check paid-less-before the-gate'
)
# SETUP_STEPS: an in-app Darkbloom setup step (setup.step step), from darkbloom_setup.py.
SETUP_STEPS = _words('install signin signout start enrolled-start remove')
# APP_ACTIONS: something BloomGauge did to itself or the Mac (app.action what): cache_recovery.py
# (cache-purge), app_restart.py (restart), update_remote.py (update-install).
APP_ACTIONS = _words('cache-purge restart update-install')
# ALERT_KINDS: an alert's kind (alert.sent kind), notify_settings.KINDS with - for camel case
# (alerts.event_kind). network-low is networkLow from PR #124.
ALERT_KINDS = _words(
    'earnings-high switch-considered model-switched problems demand-spike network-news '
    'tiny-requests power offline network-low'
)
# WHERE: where an alert went (alert.sent where).
WHERE = _words('mac phone')
# SENT: what became of an alert (alert.sent result): sent, held (quiet hours, switched off) or
# failed.
SENT = _words('sent held failed')
# STALL_STEPS: a stall-ladder step the ladder took (stall.step step), StallControl.record in
# stall_control.py (its STEPS).
STALL_STEPS = _words('probe restart unstarted escape hold')
# SETTINGS: which saved setting changed (setting.change name): the dashboard route that saved it
# (collector.py do_POST), without the /api/ and with / as -.
SETTINGS = _words(
    'switch-rules switch-rules-week model-slots notifications notifications-native '
    'demand-alerts-notifications browser-view remote nudge-key energy-tariff guardian-alarm '
    'usage pay-sharing feature-counts setup-counts machines pay-levels agent-access sandbox'
)
# ESTIMATE_SOURCES: where an expected-pay estimate's inputs came from (estimate.input source):
# this Mac's own history, Macs of its class, or the network as a whole (Projections lane, Oct 27).
ESTIMATE_SOURCES = _words('own class network')
# The advisor's calls (advice.py; shared in detailed usage data on Andrew's OK of the privacy
# text, Oct 30): ADVICE_KINDS what it said (advice.call/advice.grade kind); ADVICE_RESULTS how it
# turned out 4 h later (advice.grade result; none: no figure for one side).
ADVICE_KINDS = _words('switch stay')
ADVICE_RESULTS = _words('right wrong none')
# Capped exploration (explore.py, Oct 30): how a trial of an unproven model ended (explore.end
# result): kept (still Recommended after its hour), back, no-work (no paid job in 20 min), or why
# else it ended.
EXPLORE_RESULTS = _words('kept back no-work ended replaced returned')
# Move grades (move_grade.py, Oct 31): which kind of real automatic move was graded (move.grade
# kind): Recommended's move, a capped trial, a switch rule's trip, another trip, or the way back.
MOVE_KINDS = _words('recommend explore rule trip back')
# Where a move grade's "stayed" figure came from: Macs like yours x this Mac's ratio, or this Mac's
# own rate on the model it left over the 2 h before the move.
MOVE_SOURCES = _words('shared own-before')
# Manager usage (manager_usage.py, Nov 2): how this Mac runs, read every control tick
# (manager.choice choice and prior): the Manager running the best model (Recommended), the Manager on
# your own pick, Manual (the Manager off: you choose), or paused (a pause on battery or a
# Darkbloom add-on holds Darkbloom).
CHOICES = _words('best pick manual paused')
# HOLD_KINDS: what a failed load held back (manager.hold kind; ManagerControl.hold_target): an
# automatic target (blocked 24/48/96 h), the Manager's own model (a doubling retry), or your pick
# (never held: its failures are counted).
HOLD_KINDS = _words('target home pick')
# CONTROLS: what the owner asked the Manager for (control.request what; control_log.py, from
# OptimizerControl.action and Optimizer.control_action). go-home: Change model to the home model
# while on a trip; go-back: Go back now; manager: the Manager on or off (with `on`); follow: run
# the Recommended model or not (with `on`). The rest are the request's own action names.
CONTROLS = _words(
    'go-home go-back end-trial change-model set-home manager manual release-pin keep-current '
    'keep-earning keep-loaded battery-pause recheck restart force-restart start pause restore '
    'update-policy resume-demand update-plan follow explore'
)

# The list each enumerated kind in FIELDS draws its values from.
_LISTS = {
    'mode': MODES,
    'source': SOURCES,
    'why': WHY,
    'code': CODES,
    'action': ACTIONS,
    'step': STEPS,
    'status': STATUSES,
    'kind': COMMAND_KINDS,
    'result': RESULTS,
    'admission': ADMISSION,
    'move-why': MOVE_WHY,
    'how': MOVE_HOW,
    'conf': CONFIDENCE,
    'old': OLD_MOVE,
    'nomodel-why': NOMODEL_WHY,
    'tier': TIERS,
    'veto-why': VETO_WHY,
    'decision': DECISIONS,
    'gate': GATES,
    'weigh-why': WEIGH_WHY,
    'setup-step': SETUP_STEPS,
    'app-action': APP_ACTIONS,
    'alert-kind': ALERT_KINDS,
    'where': WHERE,
    'sent': SENT,
    'stall-step': STALL_STEPS,
    'setting': SETTINGS,
    'estimate-source': ESTIMATE_SOURCES,
    'advice-kind': ADVICE_KINDS,
    'advice-result': ADVICE_RESULTS,
    'explore-result': EXPLORE_RESULTS,
    'move-kind': MOVE_KINDS,
    'move-source': MOVE_SOURCES,
    'choice': CHOICES,
    'hold-kind': HOLD_KINDS,
    'control': CONTROLS,
}
_SETS = {kind: frozenset(values) for kind, values in _LISTS.items()}

# Numbers are whole and never negative: a float is rounded; a negative, NaN, infinity or bool
# is left out; a number above the largest for its kind is written as that largest. The kinds
# and their largest values (gpu is a percent; cost is minutes; gain is a percent gain).
NUMBER_MAX = {
    'count': 999999,
    'seconds': 999999,
    'minutes': 10000,
    'percent': 100,
    'gain': 1000,
    'moves': 10000,
    'cents': 100000,
    'hundredths': 99999999,
}

# FIELDS: (event, field, kind) in line order. The kind belongs to the event and field together,
# not to the field name: from and to are modes in mode.change but models in shadow.move, and
# why means something different in shadow.move. A kind is a list above (by the name in _LISTS),
# a number kind (NUMBER_MAX), or one of 'model' (a model name, see _model_ok), 'req' (a request
# id, cut to its first 8 hex characters) and 'yesno' (written yes or no).
FIELDS = (
    # Emitted by note_mode() from Optimizer._tick in optimizer.py, reason from hint().
    ('mode.change', 'from', 'mode'),
    ('mode.change', 'to', 'mode'),
    ('mode.change', 'why', 'why'),
    # Emitted by ManualSelection.admit and admit_set in manual_selection.py when a pick arrives.
    ('pick.received', 'model', 'model'),
    ('pick.received', 'from', 'source'),
    ('pick.received', 'confirm', 'yesno'),
    ('pick.received', 'req', 'req'),
    # Emitted where a pick's result is set (manual_selection.py, manager.py).
    ('pick.done', 'model', 'model'),
    ('pick.done', 'req', 'req'),
    ('pick.done', 'status', 'status'),
    ('pick.done', 'why', 'why'),
    # Emitted by OptimizerControl.advance and block (optimizer_control.py). op.wait is written
    # when a wait starts, then once a minute.
    ('op.step', 'step', 'step'),
    ('op.step', 'status', 'status'),
    ('op.wait', 'step', 'step'),
    ('op.wait', 'waited', 'seconds'),
    ('op.wait', 'running', 'count'),
    ('op.wait', 'waiting', 'count'),
    ('op.wait', 'admission', 'admission'),
    ('op.blocked', 'code', 'code'),
    ('op.blocked', 'why', 'why'),
    ('op.blocked', 'action', 'action'),
    ('op.timeout', 'step', 'step'),
    ('op.timeout', 'waited', 'seconds'),
    ('op.timeout', 'code', 'code'),
    # Emitted where a command is sent to Darkbloom, or refused before it is sent.
    ('darkbloom.cmd', 'kind', 'kind'),
    ('darkbloom.cmd', 'model', 'model'),
    ('darkbloom.cmd', 'why', 'why'),
    ('darkbloom.cmd', 'result', 'result'),
    ('darkbloom.cmd', 'seconds', 'seconds'),
    # Emitted when the launch agent or the open-for-work state changes (optimizer.py
    # service_loaded and service_disabled, serving_now.py).
    ('service.state', 'loaded', 'yesno'),
    ('service.state', 'disabled', 'yesno'),
    ('service.state', 'admission', 'admission'),
    ('service.state', 'model', 'model'),
    # Emitted every 5 minutes while a request runs (optimizer.py auto_force_tick,
    # serving_now.py).
    ('request.watch', 'model', 'model'),
    ('request.watch', 'running', 'count'),
    ('request.watch', 'waiting', 'count'),
    ('request.watch', 'oldest', 'seconds'),
    ('request.watch', 'gpu', 'percent'),
    ('request.watch', 'finished', 'count'),
    ('request.watch', 'admission', 'admission'),
    # Emitted by the shadow Manager. gain is a percent, cost is minutes.
    ('shadow.move', 'from', 'model'),
    ('shadow.move', 'to', 'model'),
    ('shadow.move', 'why', 'move-why'),
    ('shadow.move', 'gain', 'gain'),
    ('shadow.move', 'cost', 'minutes'),
    ('shadow.move', 'how', 'how'),
    ('shadow.move', 'conf', 'conf'),
    ('shadow.move', 'old', 'old'),
    ('shadow.home', 'model', 'model'),
    ('shadow.home', 'conf', 'conf'),
    ('shadow.home', 'agree', 'yesno'),
    ('shadow.home', 'moves', 'moves'),
    # Emitted by no_model_watch.py: nothing was loaded for 15 minutes (minutes counted), and the
    # Mac has a model again (minutes it was empty).
    ('nomodel.alert', 'minutes', 'minutes'),
    ('nomodel.alert', 'why', 'nomodel-why'),
    ('nomodel.clear', 'minutes', 'minutes'),
    # Emitted by recommend.note (recommend.py, from ManagerControl.decide): the Recommended model
    # when it or its agreement with home changes, and once an hour with how far it leads the
    # serving model (gain, a percent) and the minutes a move to it takes to pay back.
    ('recommend.change', 'model', 'model'),
    ('recommend.change', 'tier', 'tier'),
    ('recommend.change', 'home', 'model'),
    ('recommend.change', 'agree', 'yesno'),
    ('recommend.hour', 'model', 'model'),
    ('recommend.hour', 'serving', 'model'),
    ('recommend.hour', 'home', 'model'),
    ('recommend.hour', 'agree', 'yesno'),
    ('recommend.hour', 'gain', 'gain'),
    ('recommend.hour', 'payback', 'minutes'),
    # ManagerControl: you turned "The Manager runs Recommended" on or off (set_following), and
    # the model it runs moved to the one Recommended named (keep_following; previous: the one
    # it leaves).
    ('recommend.follow', 'on', 'yesno'),
    ('recommend.move', 'model', 'model'),
    ('recommend.move', 'previous', 'model'),
    # remember(): a home you chose before following was turned on is let go (stale_choice).
    ('recommend.release', 'model', 'model'),
    # Emitted by evaluate() in switch_rules.py when the Standard rule's guard vetoes a switch.
    ('standard.veto', 'model', 'model'),
    ('standard.veto', 'home', 'model'),
    ('standard.veto', 'why', 'veto-why'),
    # Emitted by Manager.decide in manager.py when the decision (action, target, gate or end)
    # changes. gain is the proposed model's predicted gain over home in percent.
    ('manager.decide', 'action', 'decision'),
    ('manager.decide', 'from', 'model'),
    ('manager.decide', 'to', 'model'),
    ('manager.decide', 'gate', 'gate'),
    ('manager.decide', 'gain', 'gain'),
    ('manager.decide', 'weighed', 'count'),
    # yes: the serving model's own last hour paid $0 with 30+ warm minutes (the quiet-hour
    # signal, recommend.pick `quiet`); no: it paid; left out: no own last-hour figure.
    ('manager.decide', 'quiet', 'yesno'),
    # Written right after each manager.decide, one per model the decision weighed (at most 10,
    # home first): its predicted pay for this Mac in hundredths of a cent an hour (whole cents
    # would round every sub-cent hour to 0), its public pay against home in percent, and why it
    # was not eligible.
    ('manager.weigh', 'model', 'model'),
    ('manager.weigh', 'pay', 'hundredths'),
    ('manager.weigh', 'ratio', 'gain'),
    ('manager.weigh', 'why', 'weigh-why'),
    # Emitted by darkbloom_setup.py when an in-app setup step ends.
    ('setup.step', 'step', 'setup-step'),
    ('setup.step', 'result', 'result'),
    ('setup.step', 'seconds', 'seconds'),
    # Emitted where BloomGauge acts on itself or the Mac.
    ('app.action', 'what', 'app-action'),
    ('app.action', 'result', 'result'),
    ('app.action', 'seconds', 'seconds'),
    # Emitted by alerts.py for each Mac or phone alert.
    ('alert.sent', 'kind', 'alert-kind'),
    ('alert.sent', 'where', 'where'),
    ('alert.sent', 'result', 'sent'),
    # Emitted by stall_control.py for each stall-ladder step.
    ('stall.step', 'step', 'stall-step'),
    ('stall.step', 'model', 'model'),
    ('stall.step', 'result', 'result'),
    # Emitted by collector.py when a dashboard route saves a setting. Which setting only, never
    # its value.
    ('setting.change', 'name', 'setting'),
    ('setting.change', 'result', 'result'),
    # Emitted by control_log.py for each control request the owner sends from the Mac or the
    # phone (why user), or that setup sends for them (why setup): what it was, the model it named,
    # on or off for a toggle, and whether it was taken (ok), refused with a reason, or failed.
    ('control.request', 'what', 'control'),
    ('control.request', 'model', 'model'),
    ('control.request', 'on', 'yesno'),
    ('control.request', 'from', 'source'),
    ('control.request', 'why', 'why'),
    ('control.request', 'result', 'result'),
    # Emitted by agent_access.py for each change the owner's own agent asks for (Settings ›
    # Agents, through agent_mcp.py): what it asked, the model it named, and whether it was
    # taken (ok), refused (by the agent limits or the route's own checks) or failed.
    ('agent.request', 'what', 'control'),
    ('agent.request', 'model', 'model'),
    ('agent.request', 'result', 'result'),
    # Emitted by PayLevels.save (pay_levels.py) when the owner saves Fair, Good and Great, in
    # hundredths of a cent an hour; none of the three when they cleared them.
    ('levels.set', 'result', 'result'),
    ('levels.set', 'fair', 'hundredths'),
    ('levels.set', 'good', 'hundredths'),
    ('levels.set', 'great', 'hundredths'),
    # The inputs behind one expected-pay estimate, written by the estimator when they change
    # (emit_changed, one key per model and source) or at most hourly: where they came from, the
    # window in minutes, requests per Mac-hour (hundredths), input and output tokens per request,
    # the list price used in hundredths of a cent per million tokens (8 cents = 800), the
    # paid-to-list factor applied in percent (realize, 0-150), and the final expected pay in
    # hundredths of a cent an hour (cents).
    ('estimate.input', 'model', 'model'),
    ('estimate.input', 'source', 'estimate-source'),
    ('estimate.input', 'window', 'minutes'),
    ('estimate.input', 'rate', 'hundredths'),
    ('estimate.input', 'in', 'count'),
    ('estimate.input', 'out', 'count'),
    ('estimate.input', 'inprice', 'hundredths'),
    ('estimate.input', 'outprice', 'hundredths'),
    ('estimate.input', 'realize', 'gain'),
    ('estimate.input', 'cents', 'hundredths'),
    # The range shown around that estimate, written with it (estimate.input is full at 12 fields):
    # low and high in hundredths of a cent an hour, the stretch in hours it is sized to hold 8
    # times in 10 (hours), and the past hours it was measured on (scored, 0: default width). The
    # shared accuracy score checks real pay against it (Andrew, Oct 30).
    ('estimate.band', 'model', 'model'),
    ('estimate.band', 'low', 'hundredths'),
    ('estimate.band', 'high', 'hundredths'),
    ('estimate.band', 'hours', 'count'),
    ('estimate.band', 'scored', 'count'),
    # Which shared "Macs like yours" figure an estimate stood on, written with estimate.input when
    # it used one (alone or blended into this Mac's own; Oct 31 data audit): whether its newest part
    # is the live 60 minutes, the fewest Macs behind any hour it pooled, the loaded minutes and
    # hours pooled, how many minutes before the estimate its newest part ended, its share of the
    # estimate in percent (100: the whole estimate), and this Mac's factor on it in percent
    # (100: paid like the group).
    ('estimate.shared', 'model', 'model'),
    ('estimate.shared', 'live', 'yesno'),
    ('estimate.shared', 'macs', 'count'),
    ('estimate.shared', 'loaded', 'minutes'),
    ('estimate.shared', 'hours', 'count'),
    ('estimate.shared', 'minutes', 'minutes'),
    ('estimate.shared', 'weight', 'percent'),
    ('estimate.shared', 'factor', 'gain'),
    # A watchdog flag: this Mac's prompt size for a model differs from the network's by more than
    # 2x for 2 hours. ratio is this Mac's size against the network's, in percent.
    ('flag.prompt', 'model', 'model'),
    ('flag.prompt', 'ratio', 'gain'),
    ('flag.prompt', 'minutes', 'minutes'),
    # A watchdog flag: the request-based estimate for a model differs from the token-based one by
    # more than 2x for 3 hours. ratio is request-based against token-based, in percent.
    ('flag.estgap', 'model', 'model'),
    ('flag.estgap', 'ratio', 'gain'),
    ('flag.estgap', 'minutes', 'minutes'),
    # The advisor (advice.py, from Recommender.advise): a call when it is kept (one per 2 h
    # window): its model and the one it was weighed against, each one's expected pay for this Mac
    # in hundredths of a cent an hour, the chance it pays off in percent, where the call's own
    # estimate came from, and whether Your pick held the Mac (advice only).
    ('advice.call', 'kind', 'advice-kind'),
    ('advice.call', 'model', 'model'),
    ('advice.call', 'other', 'model'),
    ('advice.call', 'mine', 'hundredths'),
    ('advice.call', 'theirs', 'hundredths'),
    ('advice.call', 'chance', 'percent'),
    ('advice.call', 'source', 'estimate-source'),
    ('advice.call', 'held', 'yesno'),
    # Its grade: what each model paid over the 2 h (hundredths of a cent an hour) and the net in
    # hundredths of a cent, a size only (result says which way).
    ('advice.grade', 'kind', 'advice-kind'),
    ('advice.grade', 'model', 'model'),
    ('advice.grade', 'other', 'model'),
    ('advice.grade', 'result', 'advice-result'),
    ('advice.grade', 'mine', 'hundredths'),
    ('advice.grade', 'theirs', 'hundredths'),
    ('advice.grade', 'net', 'hundredths'),
    ('advice.grade', 'chance', 'percent'),
    # The Manager's own trial of an unproven model (explore.py): what it tried, from what, and the
    # two expected figures in hundredths of a cent an hour (mine: the trial model's estimate;
    # theirs: the model it left).
    ('explore.start', 'model', 'model'),
    ('explore.start', 'previous', 'model'),
    ('explore.start', 'mine', 'hundredths'),
    ('explore.start', 'theirs', 'hundredths'),
    ('explore.end', 'model', 'model'),
    ('explore.end', 'previous', 'model'),
    ('explore.end', 'result', 'explore-result'),
    ('explore.end', 'minutes', 'minutes'),
    # A real automatic move's grade (move_grade.py, from ManagerControl.grade_moves, about 4 h
    # after the move; log only): the kind of move, the model it moved to and the one it left,
    # whether it paid back its switching cost over the 2 h after it against staying (result, the
    # advisor's words), what this Mac was paid an hour over those 2 h (dark minutes included) and
    # what staying would have paid, and the net, in hundredths of a cent (net a size, result says
    # which way), the move's estimated one-way cost in hundredths of a cent, Recommended's gain in
    # percent, where the staying figure came from, and how long ago the move was.
    ('move.grade', 'kind', 'move-kind'),
    ('move.grade', 'model', 'model'),
    ('move.grade', 'other', 'model'),
    ('move.grade', 'result', 'advice-result'),
    ('move.grade', 'mine', 'hundredths'),
    ('move.grade', 'theirs', 'hundredths'),
    ('move.grade', 'net', 'hundredths'),
    ('move.grade', 'cost', 'hundredths'),
    ('move.grade', 'gain', 'gain'),
    ('move.grade', 'source', 'move-source'),
    ('move.grade', 'minutes', 'minutes'),
    # Manager usage (manager_usage.py, Nov 2; Andrew: "we should be tracking use of manager"):
    # how this Mac runs changed (choice: now, prior: before, CHOICES; their own field names, as
    # from/to already hold mode.change's on/off; model: your pick's model, and a new pick is a
    # change too; why: the hint waiting, as mode.change). The owner's request just before it
    # (control.request) says whether it came from the Mac or the phone.
    ('manager.choice', 'choice', 'choice'),
    ('manager.choice', 'prior', 'choice'),
    ('manager.choice', 'model', 'model'),
    ('manager.choice', 'why', 'why'),
    # A failed load held a model back (ManagerControl.hold_target): which model, what was held,
    # for how long (minutes; 0 for your pick, which is never held) and the failures in a row.
    ('manager.hold', 'model', 'model'),
    ('manager.hold', 'kind', 'hold-kind'),
    ('manager.hold', 'minutes', 'minutes'),
    ('manager.hold', 'count', 'count'),
    # Live sensing, shadow only (live_sense.py, from Recommender.look, once per 5 min): the model
    # a Manager re-ranking on live load would pick, what serves, what Recommended picked, whether
    # the two agree, the unproven model a trial would go to first, and how many models it weighed.
    ('sense.shadow', 'model', 'model'),
    ('sense.shadow', 'current', 'model'),
    ('sense.shadow', 'recommended', 'model'),
    ('sense.shadow', 'agree', 'yesno'),
    ('sense.shadow', 'explore', 'model'),
    ('sense.shadow', 'weighed', 'count'),
    # One per model it weighed: expected pay scaled by live load and as expected_pay gave it, in
    # hundredths of a cent an hour, the multiplier in percent, and the load now and over the last
    # hour in hundredths of a request per warm Mac (the public capacity feed).
    ('sense.model', 'model', 'model'),
    ('sense.model', 'pay', 'hundredths'),
    ('sense.model', 'base', 'hundredths'),
    ('sense.model', 'factor', 'gain'),
    ('sense.model', 'load', 'count'),
    ('sense.model', 'was', 'count'),
)

# Fields that carry pay (manager.weigh pay, estimate.input cents, estimate.band low and high and the owner's levels.set, all in
# hundredths of a cent an hour): kept in events.log on the Mac, but left out of the diagnostics
# timeline unless the person chose to include earnings (diagnostics.timeline).
MONEY_FIELDS = frozenset(
    (
        ('manager.weigh', 'pay'),
        ('estimate.input', 'cents'),
        ('estimate.band', 'low'),
        ('estimate.band', 'high'),
        ('levels.set', 'fair'),
        ('levels.set', 'good'),
        ('levels.set', 'great'),
        ('advice.call', 'mine'),
        ('advice.call', 'theirs'),
        ('advice.grade', 'mine'),
        ('advice.grade', 'theirs'),
        ('advice.grade', 'net'),
        ('explore.start', 'mine'),
        ('explore.start', 'theirs'),
        ('move.grade', 'mine'),
        ('move.grade', 'theirs'),
        ('move.grade', 'net'),
        ('move.grade', 'cost'),
        ('sense.model', 'pay'),
        ('sense.model', 'base'),
    )
)


def _tables():
    """What FIELDS says, as the lookups the guard needs and the constants the report reads."""
    spec, events, models, by_event, by_field = {}, {}, {}, {}, {}
    for event, field, kind in FIELDS:
        spec.setdefault(event, []).append((field, kind))
        events.setdefault(event, []).append(field)
        models.setdefault(event, [])
        by_event.setdefault(event, {})
        words = YESNO if kind == 'yesno' else _LISTS.get(kind)
        if kind == 'model':
            models[event].append(field)
        elif words:
            by_event[event][field] = words
            by_field[field] = by_field.get(field, frozenset()) | frozenset(words)
    return (
        {event: tuple(pairs) for event, pairs in spec.items()},
        {event: tuple(names) for event, names in events.items()},
        {event: tuple(names) for event, names in models.items()},
        by_event,
        by_field,
    )


# What the report and the contract tests read: plain constants built from FIELDS.
# EVENTS: event -> its field names in line order.
# MODEL_FIELDS: event -> the names of its model-valued fields (an empty tuple if none). Values
#   are written and reported as given; the report turns them into aliases, not this module.
# ENUMS: field name -> frozenset of every word that field can carry in any event: the words of
#   its list or lists above ('other' included), or yes and no. Numbers, models and req are not
#   in it. Two events can give one name different lists (why, from): ENUMS holds both.
# EVENT_ENUMS: event -> {field name: tuple of the words it can carry in that event}, for when
#   the union in ENUMS is too loose.
_SPEC, EVENTS, MODEL_FIELDS, EVENT_ENUMS, ENUMS = _tables()


# ---------------------------------------------------------------------------------------------
# The guard. Everything written, and everything the report rebuilds, passes through here.
# ---------------------------------------------------------------------------------------------

# Dotted endings that make a model-like value a host name.
_HOST_ENDINGS = frozenset(
    'local lan home internal localdomain localhost corp intranet private test example invalid '
    'com net org io dev app ai co me us uk de edu gov info biz xyz cloud arpa onion'.split()
)
_MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._+-]*(?:/[A-Za-z0-9][A-Za-z0-9._+-]*)?')
_ALNUM_RUN = re.compile(r'[A-Za-z0-9]{20,}')
_ADDRESS = re.compile(r'(?:^|[^0-9])[0-9]{1,3}(?:\.[0-9]{1,3}){3}(?:$|[^0-9])')
_SECRET_START = re.compile(
    r'(?:sk|pk|rk|sess)-|(?:ghp|gho|ghu|ghs|github_pat)_|xox[abprs]-', re.IGNORECASE
)
_SECRET_WORD = re.compile(r'secret|passw|token|bearer|api[-_.]?key', re.IGNORECASE)
_REQ = re.compile(r'[0-9A-Fa-f]{8,}(?:-[0-9A-Fa-f]+)*')
_DIGITS = re.compile(r'[0-9]{1,9}')


def _text(value):
    """The stripped text of a str, else None. A str subclass is copied first, so none of its own
    methods run; nothing here ever calls str() on an object."""
    if isinstance(value, str):
        return str.__str__(value).strip()
    return None


def _unsafe(text, slash=False):
    """True for text that must not be written: a web address, email, path, or anything with
    whitespace, control or non-ASCII characters. A / is only fine if `slash` (a repo/name)."""
    low = text.lower()
    if '://' in low or 'ts.net' in low:
        return True
    if not text.isascii() or not text.isprintable() or ' ' in text:
        return True
    return '@' in text or '\\' in text or '~' in text or (not slash and '/' in text)


def _model_ok(text):
    """True for a model name: letters, digits and . _ + - with at most one inner /, at most 64
    characters, at least one letter, and nothing that reads as a host name, an address or a
    key. Names like Example-7B or a repo/name pair pass; a.local and host.example.com do not."""
    if len(text) > 64 or not _MODEL.fullmatch(text):
        return False
    if not any(char.isalpha() for char in text):
        return False
    if _ALNUM_RUN.search(text) or _ADDRESS.search(text) or _SECRET_WORD.search(text):
        return False
    for part in text.split('/'):
        if _SECRET_START.match(part):
            return False
        labels = part.split('.')
        if len(labels) > 1 and labels[-1].lower() in _HOST_ENDINGS:
            return False
        # a.b.c reads as a host name, Example-1.5B-Instruct (digit-led labels) does not
        if len(labels) >= 3 and all(label[:1].isalpha() for label in labels):
            return False
    return True


def _number(value, maximum):
    """A whole number from 0 to `maximum` from an int, a float or a string of digits. None for
    anything else, and for a bool, NaN, infinity or a negative."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        number = int.__int__(value)
    elif isinstance(value, float):
        number = float.__float__(value)
        if not math.isfinite(number):
            return None
        number = int(round(number)) if number >= 0 else -1
    else:
        text = _text(value)
        if text is None or not _DIGITS.fullmatch(text):
            return None
        number = int(text)
    return None if number < 0 else min(number, maximum)


def _yesno(value):
    if isinstance(value, bool):
        return 'yes' if value else 'no'
    if isinstance(value, int):
        number = int.__int__(value)
        return 'yes' if number == 1 else 'no' if number == 0 else None
    text = _text(value)
    if text is not None and text.lower() in ('yes', 'no'):
        return text.lower()
    return None


def _code(kind, value):
    """A value of an enumerated kind: itself if it is on the list, else 'other'. Anything that
    isn't a string (a number, an object) is 'other' too, never echoed."""
    text = _text(value)
    if text is None or len(text) > 64:
        return OTHER
    if not text:
        return None
    name = text.lower().replace('_', '-')
    if kind == 'mode':
        name = _MODE_ALIASES.get(name, name)
    return name if name in _SETS[kind] else OTHER


def _guard(kind, value):
    """The text to write for one value of this kind, or None to leave the field out."""
    if value is None:
        return None
    if kind in _SETS:
        return _code(kind, value)
    if kind in NUMBER_MAX:
        number = _number(value, NUMBER_MAX[kind])
        return None if number is None else str(number)
    if kind == 'yesno':
        return _yesno(value)
    text = _text(value)
    if not text or len(text) > 200:
        return None
    if kind == 'model':
        return None if _unsafe(text, slash=True) or not _model_ok(text) else text
    if kind == 'req':
        # a request id is a uuid or hex string; only its first 8 characters are kept
        if _unsafe(text) or len(text) > 64 or not _REQ.fullmatch(text):
            return None
        return text[:8].lower()
    return None


def safe_model(text):
    """`text` if it is a model name the event log would write, else None: the same check the
    hourly table uses before it keeps a model name."""
    return _value('model', text)


def _value(kind, value):
    try:
        return _guard(kind, value)
    except Exception:
        return None


def _guard_event(event, fields):
    """(event name, ((field, text), ...)) in the table's order, or None for an unknown event.
    Fields the event doesn't list are dropped; so is any value the guard refuses."""
    name = _text(event)
    spec = _SPEC.get(name) if name else None
    if spec is None:
        return None
    pairs = []
    for field, kind in spec:
        value = fields.get(field)
        if value is None and field == 'from':
            value = fields.get('from_')  # `from` is a Python keyword: from_=... also works
        text = _value(kind, value)
        if text is not None:
            pairs.append((field, text))
    return name, tuple(pairs)


# ---------------------------------------------------------------------------------------------
# Storage: the ring, events.log and its backups.
# ---------------------------------------------------------------------------------------------


class _Auto:
    def __repr__(self):
        return 'AUTO'


# reset(log_dir=AUTO): write next to bloom.log, wherever bloom_log.setup() put it (the app).
AUTO = _Auto()

_lock = threading.Lock()  # guards everything below; every wait for it is bounded
_ring = collections.deque(maxlen=RING)  # the lines written, oldest first
_dir = AUTO  # None keeps events in memory only; a path pins the folder
_max_bytes = MAX_BYTES
_clock = time.time  # seconds since the epoch: the time on each line
_mono = time.monotonic  # waits between events (throttles, hints)
_last = {}  # emit_throttled: key -> when it last wrote
_seen = {}  # emit_changed: key -> the fields it last wrote
_hint = None  # hint(): (why, expires)
_mode = None  # note_mode(): the mode seen last


def _directory():
    """The folder events.log goes in, or None to keep events in memory only. In the app that is
    the folder of bloom.log: the file handler bloom_log.setup() put on the 'bloom' logger (found
    each time, so a log folder that goes away is never recreated from a stale answer)."""
    if _dir is not AUTO:
        return _dir
    for handler in list(logging.getLogger('bloom').handlers):
        path = getattr(handler, 'baseFilename', None)
        if isinstance(path, str) and os.path.basename(path) == 'bloom.log':
            return os.path.dirname(path)
    return None


def _stamp(now):
    return time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(now))


def _rotate(path):
    """events.log -> events.log.1 -> ... -> events.log.(FILES-1); the oldest is replaced."""
    for number in range(FILES - 1, 0, -1):
        source = path if number == 1 else '%s.%d' % (path, number - 1)
        try:
            os.replace(source, '%s.%d' % (path, number))
        except OSError:
            pass


def _append(line):
    """Add `line` to events.log, rotating first if it would pass the size. Every error is
    swallowed: the event is still in the ring."""
    try:
        folder = _directory()
        if not folder:
            return
        if _dir is AUTO:
            if not os.path.isdir(folder):
                return  # the app's log folder is gone (data removed): never bring it back
        else:
            os.makedirs(folder, mode=0o700, exist_ok=True)
        path = os.path.join(folder, NAME)
        data = (line + '\n').encode('ascii')
        try:
            size = os.path.getsize(path)
        except OSError:
            size = 0
        if size and size + len(data) > _max_bytes:
            _rotate(path)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NONBLOCK, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    except Exception:
        pass


def _remember(table, key, value):
    table.pop(key, None)
    table[key] = value
    if len(table) > TABLE_MAX:
        for old in list(table)[: TABLE_MAX // 2]:
            del table[old]


def _record(event, fields, throttle=None, changed=None):
    """The one path every emit takes: guard the fields, then (within a bounded wait for the
    lock) apply the throttle or change-only rule, add the line to the ring and the file. Returns
    True when a line was written. Never raises."""
    try:
        guarded = _guard_event(event, fields)
        if guarded is None:
            return False
        name, pairs = guarded
        if not _lock.acquire(timeout=LOCK_WAIT):
            return False
        try:
            now = _mono()
            if throttle is not None:
                key, interval = throttle
                last = _last.get(key)
                if last is not None and 0 <= now - last < interval:
                    return False
            if changed is not None and _seen.get(changed) == pairs:
                return False
            line = ' '.join([_stamp(_clock()), name] + ['%s=%s' % pair for pair in pairs])
            _ring.append(line)
            try:
                _append(line)
            except Exception:
                pass  # the file is a bonus: the event is in the ring and counts as written
            if throttle is not None:
                _remember(_last, throttle[0], now)
            if changed is not None:
                _remember(_seen, changed, pairs)
            return True
        finally:
            _lock.release()
    except Exception:
        return False


def emit(event, **fields):
    """Record one event. Fields the event doesn't list are dropped, values the guard refuses are
    left out, unknown events are ignored. Never raises, never waits long."""
    _record(event, fields)


def emit_throttled(key, interval_s, event, **fields):
    """emit(), but not again for the same `key` within `interval_s` seconds. Keys come from a
    small fixed set of names, not from data. True when the event was written."""
    ok = isinstance(interval_s, (int, float)) and not isinstance(interval_s, bool)
    return _record(event, fields, throttle=(key, interval_s if ok else 60))


def emit_changed(key, event, **fields):
    """emit(), but only when the guarded fields differ from what `key` last wrote (the first
    call always writes). Keys come from a small fixed set of names. True when it was written."""
    return _record(event, fields, changed=key)


def peek_hint():
    """The why a hint() is waiting with (not taken: the next mode.change still carries it), or
    None. For manager.choice (manager_usage.py), read just before note_mode()."""
    try:
        found = _hint
        return found[0] if found is not None and _mono() < found[1] else None
    except Exception:
        return None


def hint(why):
    """Say why the Manager's mode is about to change: the next mode.change within HINT_SECONDS
    carries it as `why`. Call just before the mode is set."""
    global _hint
    try:
        code = _value('why', why)
        if not _lock.acquire(timeout=LOCK_WAIT):
            return
        try:
            _hint = (code, _mono() + HINT_SECONDS) if code else None
        finally:
            _lock.release()
    except Exception:
        pass


def note_mode(mode):
    """Called every tick with the Manager's mode ('on' or 'off', or the raw 'demand' and
    'observe'). The first call only records it; after that a change is written as mode.change
    from, to and, if a hint() is waiting, why (a change with no hint has no why)."""
    global _mode, _hint
    try:
        current = _value('mode', mode) if isinstance(mode, str) else None
        if current is None:
            return
        if not _lock.acquire(timeout=LOCK_WAIT):
            return
        try:
            previous, _mode = _mode, current
            if previous is None or previous == current:
                return
            why = _hint[0] if _hint is not None and _mono() < _hint[1] else None
            _hint = None
        finally:
            _lock.release()
        emit('mode.change', **{'from': previous, 'to': current, 'why': why})
    except Exception:
        pass


# ---------------------------------------------------------------------------------------------
# Reading back for the diagnostic report.
# ---------------------------------------------------------------------------------------------


def _parse(line):
    """(seconds, event, ((field, text), ...)) rebuilt from one line, or None when it isn't an
    event of ours. The values go through the same guard as emit(); the line's own text is never
    copied, so extra fields, odd spacing and hostile values in a hand-edited file all vanish."""
    try:
        if not isinstance(line, str) or len(line) > 1000:
            return None
        parts = line.split()
        if len(parts) < 2 or len(parts[0]) > 30:
            return None
        seconds = datetime.datetime.strptime(parts[0], '%Y-%m-%dT%H:%M:%S%z').timestamp()
        spec = _SPEC.get(parts[1])
        if spec is None:
            return None
        found = {}
        for token in parts[2:]:
            field, _, value = token.partition('=')
            if field not in found:
                found[field] = value
        pairs = []
        for field, kind in spec:
            text = _value(kind, found.get(field))
            if text is not None:
                pairs.append((field, text))
        return int(seconds), parts[1], tuple(pairs)
    except Exception:
        return None


def _read_lines(path):
    """The lines of one log file, oldest first (the last READ_BYTES of it at most)."""
    try:
        if not os.path.isfile(path):
            return []
        with open(path, 'rb') as handle:
            size = os.fstat(handle.fileno()).st_size
            cut = size > READ_BYTES
            if cut:
                handle.seek(size - READ_BYTES)
            data = handle.read(READ_BYTES)
    except Exception:
        return []
    lines = data.decode('utf-8', 'replace').split('\n')
    return lines[1:] if cut else lines  # a cut file starts mid-line


def _tail(folder, want):
    """The last `want` lines of events.log and its backups, oldest first."""
    lines = []
    if folder and want > 0:
        base = os.path.join(folder, NAME)
        paths = [base] + ['%s.%d' % (base, number) for number in range(1, FILES)]
        for path in paths:  # newest file first, until there are enough lines
            lines = _read_lines(path) + lines
            if len(lines) >= want:
                break
    return lines[-want:] if want > 0 else []


def report_events(limit=200, now=None, cap=2000, stamped=False):
    """The newest `limit` events, newest first, for the diagnostic report:
    [{'event': str, 'ageSeconds': int, 'fields': {name: str | int}}]. Numbers are ints, model
    names are as written. `now` (seconds since the epoch; the module clock if left out) is what
    the ages count from. The events in memory are merged with the parsed events.log files (so
    they survive an app restart), each event once. Every event is rebuilt from allowlisted fields
    through the guard, never copied from a line, and lines that aren't events are skipped. Never
    raises; if the lock can't be had it returns []. `cap` is the most `limit` may ask for (the
    Activity log asks for the whole month); `stamped` adds each event's time in seconds since the
    epoch as 'at'."""
    try:
        if isinstance(limit, bool) or not isinstance(limit, int):
            limit = 200
        limit = max(0, min(limit, cap))
        if not limit or not _lock.acquire(timeout=LOCK_WAIT * 5):
            return []
        try:  # only a snapshot is taken under the lock, so the files are read without it
            ring = list(_ring)
            folder = _directory()
            stamp = _clock()
        finally:
            _lock.release()
        if isinstance(now, (int, float)) and not isinstance(now, bool) and math.isfinite(now):
            stamp = now
        recent = [event for event in map(_parse, ring) if event]
        held = collections.Counter(recent)
        older = []
        for event in map(_parse, _tail(folder, limit + RING)):
            if event is None:
                continue
            if held[event] > 0:  # the ring has this one: count it once
                held[event] -= 1
            else:
                older.append(event)
        merged = sorted(older + recent, key=lambda event: event[0])
        report = []
        for seconds, name, pairs in reversed(merged[-limit:]):
            kinds = dict(_SPEC[name])
            fields = {
                field: int(text) if kinds[field] in NUMBER_MAX else text for field, text in pairs
            }
            age = max(0, int(stamp - seconds))
            item = {'event': name, 'ageSeconds': age, 'fields': fields}
            if stamped:
                item['at'] = seconds
            report.append(item)
        return report
    except Exception:
        return []


def _merged(limit):
    """(stamp, events): the module clock and the newest `limit` events, oldest first, each
    (seconds, event, pairs) rebuilt through the guard. The events in memory are merged with the
    parsed events.log files (so they survive an app restart), each event once. None if the lock
    can't be had."""
    if not _lock.acquire(timeout=LOCK_WAIT * 5):
        return None
    try:  # only a snapshot is taken under the lock, so the files are read without it
        ring = list(_ring)
        folder = _directory()
        stamp = _clock()
    finally:
        _lock.release()
    recent = [event for event in map(_parse, ring) if event]
    held = collections.Counter(recent)
    older = []
    for event in map(_parse, _tail(folder, limit + RING)):
        if event is None:
            continue
        if held[event] > 0:  # the ring has this one: count it once
            held[event] -= 1
        else:
            older.append(event)
    merged = sorted(older + recent, key=lambda event: event[0])
    return stamp, merged[-limit:]


def _fields(name, pairs, skip=()):
    kinds = dict(_SPEC[name])
    return {
        field: int(text) if kinds[field] in NUMBER_MAX else text
        for field, text in pairs
        if kinds[field] not in skip
    }


def events_between(after, until, limit=400):
    """Events with after < seconds <= until, oldest first, at most `limit` (the oldest ones):
    [(seconds, event, {name: str | int})], for detailed activity sharing (activity_sharing.py).
    The same guarded rebuild as report_events, with one more rule: request IDs (kind 'req') are
    left out, so nothing that names one pick on this Mac leaves it. Never raises; [] on any
    error."""
    try:
        limit = max(0, min(int(limit), 2000))
        if not limit:
            return []
        found = _merged(READ_LIMIT)
        if found is None:
            return []
        picked = [event for event in found[1] if after < event[0] <= until][:limit]
        return [(seconds, name, _fields(name, pairs, skip=('req',))) for seconds, name, pairs in picked]
    except Exception:
        return []


def reset(log_dir=None, max_bytes=None, clock=None):
    """For tests: forget every event, throttle, hint and the mode seen, and point the log at a
    folder. log_dir=None keeps events in memory only (nothing is written anywhere); a path
    writes events.log there; AUTO finds the folder of bloom.log, as the app does. max_bytes is a
    small rotation size; clock is a function returning seconds, used for the time on each line
    and for every wait."""
    global _dir, _max_bytes, _clock, _mono, _hint, _mode
    with _lock:
        _ring.clear()
        _last.clear()
        _seen.clear()
        _hint = _mode = None
        _dir = log_dir if log_dir is None or log_dir is AUTO else os.fspath(log_dir)
        _max_bytes = max_bytes or MAX_BYTES
        _clock, _mono = (time.time, time.monotonic) if clock is None else (clock, clock)


def log_path():
    """Where events.log is written right now, or '' when events are kept in memory only."""
    try:
        folder = _directory()
        return os.path.join(folder, NAME) if folder else ''
    except Exception:
        return ''
