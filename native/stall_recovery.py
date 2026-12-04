"""Work that stops abruptly: detect it in minutes, then try to get it going again.

A steady flow of jobs that suddenly drops to zero is rarely a gradual demand
decline. It can be the network routing elsewhere, a stale coordinator session,
or the local engine. BloomGauge escalates one step at a time, waiting after each:

  1. probe    a tiny test request routed back to this Mac through Darkbloom
              (or to the local engine when no API key is stored); no downtime
  2. restart  restart the provider on the same model (a fresh session), only
              while the model's network demand is high or Macs like this one
              are getting work (the peer trigger below)
  3. escape   let the optimizer move to another model now instead of after
              the ordinary idle escape
  4. hold     stop trying and tell the user; nothing more is automatic

When the model's own network demand collapsed as well, the flow stopping is
explained by demand, so BloomGauge goes straight to the escape.

Two triggers start the ladder. The first is this Mac's own history: steady work
that suddenly stops. The second is Macs like this one (same chip and memory,
same model, dedicated or mixed; network_evidence.py): they are clearly getting
work in the public counters while this Mac, warm and trusted, gets none. It
catches stalls the first misses, at rates below its steady-work bar, and it
means demand for this hardware held even when the model's demand readings fell.

This module is pure: it reads observations and returns the next step.
"""

import itertools
import math
import statistics
import time
from model_combinations import members
import network_health  # a module import: network_health imports this module too

BASELINE_SECONDS = 20 * 60
MIN_ACTIVE_MINUTES = 12  # of the 20 before the silence
# Calibrated on Sep 8-25, 2026 gaps after steady work with no switch in them.
# Below 5 jobs a minute, even 15-minute gaps ended on their own. At 10+ a
# minute, a 5-minute gap lasted 10+ more minutes 31% of the time and an
# 8-minute gap 71%. Gaps of 3 minutes are routine at every rate.
MIN_JOBS_PER_MINUTE = 5.0
SILENCE_SECONDS = 5 * 60  # first step
RESTART_SILENCE_SECONDS = 8 * 60
# 'unstarted': a restart the switch checks refused for minutes (stall_control); the ladder
# moves on at once, and it doesn't count against RESTARTS_PER_DAY.
STEP_WAIT_SECONDS = {'probe': 3 * 60, 'restart': 5 * 60, 'unstarted': 0, 'escape': 5 * 60}
# The optimizer confirms an opportunity for 5 minutes before it switches, so an
# escape that hasn't led to a switch yet gets longer before BloomGauge gives up.
ESCAPE_UNMOVED_SECONDS = 20 * 60
DEMAND_HELD = 0.5  # recent load and pressure vs the baseline window
# A restart also needs this much absolute pressure (active + queued per warm provider over the
# last 3 minutes). Below it (gap-3's low tercile, 0.10-0.33) a restart earned no more than
# waiting ($0.00270 vs $0.00268 per stall); PLAN §6.5 gate 1. Not while Macs like this one are
# getting work (the peer trigger's evidence, B22): demand for this hardware held.
RESTART_MIN_PRESSURE = 0.33
RESTARTS_PER_DAY = 3
RESTART_SPACING_SECONDS = 3600
# Beta 54 (LADDER-B54.md). The spacing is per model session: a ladder restart of another model
# before this session's switch doesn't hold this model's restart (Oct 4 14:41: the 14:17 Qwen
# restart held gemma's after the Manager's 14:31 switch home); it still counts in
# RESTARTS_PER_DAY. The restart you ask for (stall_control.USER_RESTART_REASON, attempts marked
# 'user') counts in neither. While only the spacing holds the restart and Macs like this one are
# getting work, the ladder waits instead of stopping: a test request at most NUDGE_REPEAT_CAP per
# NUDGE_REPEAT_SECONDS while this Mac stays quiet, then the restart when the spacing allows.
NUDGE_REPEAT_SECONDS = 15 * 60
NUDGE_REPEAT_CAP = 1
# The repeat test request's own words in its 'stall-probe' event: G11's soak reads it as excluded
# (guardian_shadow.live_from_event), since G11's plan doesn't mirror the spacing wait yet.
REPEAT_PROBE_WORDS = 'Sending another test request while waiting for the restart.'
EPISODE_LIMIT_SECONDS = 3 * 3600  # after this, a silence is ordinary quiet, not a stall
# A switch recorded shortly before a restart or escape step is that step's own
# switch: the step is stamped after the provider CLI and catalog checks, which
# took up to ~5 s on real switches (Sep 2026).
HANDOVER_MARGIN_SECONDS = 120

# Peer trigger ("Macs like yours are getting work; this one isn't"). Measured on the public
# /v1/stats poll of Sep 27 09:14 - Sep 28 08:34 CDT (10-minute windows, ~1,150 providers,
# dedicated boxes, Andrew's Mac left out): once a provider got nothing while at least 5 same-cell
# peers on its model had a median of >= 60 requests an hour, the silence lasted another 10+
# minutes 47% of the time after 10 minutes (n=171), 66% after 20 (n=73) and 82% after 30 (n=44).
# At a >= 30 req/h bar the same figures were 39/62/82%, at >= 120 req/h 66/80/87%. So: a test
# request after 10 minutes (the own trigger probes at 31%) and a restart after 20 (it restarts at
# 71%). Andrew's own 23 h in that poll never had a 10-minute window without work; his longest
# gap was two 5-minute windows (Sep 28 01:30-01:40) that ended by itself, which at most
# earns a test request. Filtering on the peers' share of empty windows (<= 0.25 or <= 0.10)
# didn't sharpen these figures, so the median bar is the only one.
PEER_MIN_PEERS = 5  # network_evidence.MIN_PROVIDERS
PEER_MIN_REQ_H = 60.0  # peers' median: ~5 requests per 5-minute window, P(none) < 1% at that rate
PEER_SILENCE_SECONDS = 10 * 60  # two 5-minute windows: first step
PEER_RESTART_SILENCE_SECONDS = 20 * 60  # four windows
PEER_FRESH_SECONDS = 15 * 60  # newest window (they close every ~5 min, up to ~6 min late)
PEER_NOTE = "Macs like yours are getting work; this one isn't."
# In flight (b53, Oct 3): requests_served moves only when a request finishes, so peers on long
# requests read idle. 15:00-16:25 the 5 dedicated M5 Pro 48 GB peers on Qwen3.8 had a median of 0
# requests an hour (54-60% of windows without a finished request, a mean of 15) while 2.5-4.4 of
# them were serving a request at every poll; this Mac got nothing for 85 min. So peers working on
# a request at the windows' closing snapshots (network_evidence 'peer_serving') for at least
# PEER_MIN_SERVING_SHARE of the peer-windows in the run, and one of them still now, are busy too.
PEER_MIN_SERVING_SHARE = 0.5
# ... with some finished work at that level in the last PEER_FINISHED_SECONDS of the run: peers
# stuck at 'serving' with nothing finished are no evidence (and would arm restarts forever).
PEER_FINISHED_SECONDS = 30 * 60
# Beta 54 (LADDER-B54.md, Oct 4 17:38 and 19:43 on Andrew's Mac): Macs like this one getting
# finished work at all is demand for this hardware, even when the median isn't at PEER_MIN_REQ_H.
# Gemma's jobs are short and bursty: in 17:30-17:40 the 8 dedicated M5 Pro 48 GB peers' median was
# 12 requests an hour (2 of 8 without one), 132 the ten minutes before; in 19:30-19:50 the median
# was 24 an hour with every peer finishing some (a mean of ~55). The median bar flickered, the
# ladder read "not busy", the pressure gate (0.05-0.12 per warm provider) skipped the restart, and
# the Manager held for good while the peers kept working. 'working': at least PEER_MIN_PEERS
# peers, a mean of PEER_WORK_MIN_REQ_H or more finished requests an hour over the run (P(none in
# 10 minutes) < 1% at a fair share of that), at least PEER_WORK_SHARE of the peer-windows with a
# finished request, and some in the newest window. It is no trigger of its own: it lifts the
# restart's pressure gate and counts as demand held (peers_working), as 'busy' does.
PEER_WORK_MIN_REQ_H = 30.0
PEER_WORK_SHARE = 0.5
# This Mac's own status 'serving' ends a quiet run only this long (serving_now.MAX_REQUEST_SECONDS).
OWN_SERVING_CAP_SECONDS = 90 * 60
# Beta 57 (Oct 7, BK Main): while Darkbloom's request in flight shows no progress
# (serving_now.stuck), the ladder still sends its cheap test request (never its restart) once this
# Mac has had no paid job for STUCK_PROBE_SILENCE and Macs like this one are busy. Its own
# 'serving' windows would end its quiet run (quiet_run), so that peer reading is taken through
# them (peer_stall(through=True)); a finished request still ends the run. It arms nothing else:
# the triggers and the restart read the run as before.
STUCK_PROBE_SILENCE = 10 * 60
SERVING_FIELDS = {
    'peer_rates': 'peer_serving',
    'chip_rates': 'chip_serving',
    'all_rates': 'all_serving',
}
# Wider peers (Oct 1, an M1 Ultra 128 GB: its cell had 2 Macs serving gemma alone, one of them at
# 365-755 requests an hour while this Mac got none from 04:57 to 09:27, and the ladder never armed).
# When this cell has fewer than PEER_MIN_PEERS Macs on the model, the same chip at any memory
# ('chip': M1 Ultra at 64 and 128 GB, as the Macs-like-yours view falls back to 'M1 Ultra|all'),
# then every Mac on the model ('network'), dedicated or mixed as this Mac is, with the same bars.
# The network level only for a Mac that normally gets work on the model: paid in at least
# PEER_USUAL_SHARE of its ready hours (PEER_USUAL_READY_SECONDS of readiness) over PEER_USUAL_DAYS
# (stall_control.usual_shares). A class where the model is starved for everyone (M1 Pro 32 GB and
# M3 Pro 36 GB: no gemma request in any window) never arms on the network's busy Macs.
PEER_LEVELS = (('cell', 'peer_rates'), ('chip', 'chip_rates'), ('network', 'all_rates'))
PEER_USUAL_SHARE = 0.5
PEER_USUAL_DAYS = 7
PEER_USUAL_READY_SECONDS = 30 * 60
# Session trigger: a session that has been warm and counting this long without a single job,
# while its model has network demand, is not being routed to (Sep 29 06:55-08:41: 0 jobs in
# 1.5 h with normal gemma demand; one test request routed to the Mac brought work within a
# minute; Darkbloom routes deadline requests only to Macs measured in the last 2 minutes,
# coordinator first_content_forecast.go, and a new session starts unmeasured). The ladder
# then runs as usual: test request, restart after SESSION_RESTART_SILENCE_SECONDS, escape.
# Timing (Andrew, Sep 29 ~10 PM: act faster after a restart or switch): of the last 53 gemma
# switches most got a paid job within 0-5 minutes, while recent sessions after Darkbloom's
# Sep 28 routing change waited 18-104 minutes. So the test request comes 5 minutes after a
# session with no work began (~5 minutes after B15's one right after BloomGauge's own start).
# A restart costs ~15 minutes of base reward and re-queues the Mac, so it stays the last
# resort, after 15 minutes. The demand and pressure gates and the restart budget (3 a day,
# 1 h apart) are unchanged.
SESSION_SILENCE_SECONDS = 5 * 60
SESSION_RESTART_SILENCE_SECONDS = 15 * 60
SESSION_NOTE = 'This session has had no work since it started while demand for its model held.'
# A test request routed to this Mac reaches it up to its 90 s reply timeout after the step.
PROBE_LAG_SECONDS = 120
# Verdict trigger (Guardian G3, guardian_verdict.stall_signal): Darkbloom pays this Mac the base
# reward, so it counts it eligible, yet no paid job arrived for 15 awake minutes while the
# model's network demand held. It covers what the others miss: work below the steady bar that
# stops in a session that had work before, with no peer evidence. A session that never had a
# job stays the session trigger's (H1): the verdict adds no second chain for it.
VERDICT_SILENCE_SECONDS = 15 * 60
VERDICT_RESTART_SILENCE_SECONDS = 25 * 60
VERDICT_NOTE = 'Darkbloom pays this Mac the base reward but sends it no paid work.'
# Replayed on Andrew's last 7 days it armed on ~1.6 ordinary quiet spells a day, because the
# model's network demand is almost always "held" (Review B1). So, for the Guardian soak
# (Sep 30 - Oct 5): it only ever sends the test request. The step it would take next
# (restart, escape) is recorded as a 'stall-shadow' event (stall_control) instead, to decide
# after the soak. It never arms on battery (the Mac is about to sleep), and it arms only when
# this Mac's own share of the model's demand says a job was due: at its usual rate for the
# load (jobs per unit of network load over the 3 h before the silence), the silence should
# have brought VERDICT_EXPECTED_JOBS jobs (P(none) ~5%). Without that history
# (VERDICT_SHARE_MINUTES warm minutes with VERDICT_SHARE_JOBS jobs), the restart's pressure bar.
VERDICT_PROBE_ONLY = True
VERDICT_EXPECTED_JOBS = 3.0
VERDICT_SHARE_MINUTES = 30
VERDICT_SHARE_JOBS = 5
SHADOW_NOTE = 'Only a test request. '  # + shadow_text(step): the words Andrew OK'd, Oct 13
# B23, lost eligibility (Sep 30 00:02-06:05, LOCKOUT-2026-09-30.md): after Darkbloom's own service
# restart at 00:02 the coordinator had lost the session. Warm, trusted and authorized locally, it
# got no base reward from the 00:00 epoch until 05:46 and no job until 06:05; the test request
# came back model_not_loaded and 5 similar Macs were busy. A fresh session is the fix. So once
# Darkbloom's verdict says not_eligible and BASE_MISSED_EPOCHS epochs in a row went without base
# while this Mac served with its model loaded (guardian_verdict.unpaid_ready_epochs, counted from
# the last base row: ~00:18 that night, not 3 epochs after the first not_eligible reading), with
# evidence that Darkbloom's side lost the Mac (a test request in this session that failed the way
# routing fails, or was served and brought no work in BASE_NO_WORK_SECONDS; or Macs like this one
# busy for BASE_PEER_SECONDS): ONE restart of the same model through the stall restart path,
# where every gate and the restart budget apply. It shares one episode with the ladder (B22's
# peer restart included): one restart while the base stays away, whoever made it. If the base
# isn't back BASE_NOTICE_SECONDS after that restart, a notice (a 'stall-hold'). Until the base
# returns (at most BASE_NIGHT_SECONDS) the ladder adds no restart, escape or hold of its own.
BASE_MISSED_EPOCHS = 3
# Darkbloom 0.9.18 (#1344): base rewards need macOS 27 and App Attest. guardian_verdict.base_outside
# adds one of these to the verdict's reasons when the base stopped on a Mac below macOS 27 or
# without App Attest. A restart can't bring that base back, so B23 stands down for it: no restart,
# no notice, no held steps (always, whatever lib/macos27.ts BASE_REWARD_NOTICE_27 says).
BASE_OUTSIDE_REASONS = frozenset(('base_macos27', 'base_app_attest'))
BASE_PEER_SECONDS = PEER_RESTART_SILENCE_SECONDS
BASE_NO_WORK_SECONDS = 5 * 60
BASE_NOTICE_SECONDS = 25 * 60  # the notice goes out ~25-27 min after the restart
BASE_NIGHT_SECONDS = 12 * 3600
# G3's verdict can be up to 150 s old: it counts only when the model had been loaded this long
# when it was made. A reload after it (the local reading) is fresher than what it says.
BASE_READY_SECONDS = 60
# Jobs in this Mac's own minutes from this long before the verdict: work is arriving and the
# verdict (and the earnings poll behind it) hasn't caught up.
BASE_WORK_SECONDS = 180
# After a Darkbloom outage ends (network_health.after_wait), the silence B23 needs: epochs
# missed during the outage say nothing about this Mac.
BASE_OUTAGE_SECONDS = BASE_MISSED_EPOCHS * 300 + 180
# A restart the switch preflight recorded that brought no new session this long after it never
# went out (a later check refused it): it counts as one that couldn't start.
BASE_RUN_SECONDS = 15 * 60
# B23's restart held back this long by a gate (the restart budget, an update, a drain): it counts
# as one that couldn't start, and the notice goes out (stall_control.tick).
BASE_HELD_SECONDS = BASE_NOTICE_SECONDS
# How B23's restart reason begins: its 'stall-restart' events are told from the ladder's by it.
BASE_RESTART_NOTE = 'Darkbloom has paid this Mac no base reward for '
# Test request replies that say Darkbloom's routing has this Mac wrong (stall_control REPLY_CODES,
# a timeout or a 5xx); a rejected key, a low balance or no connection say nothing about it.
BASE_TEST_CODES = ('model_not_loaded', 'machine_busy', 'no_available_provider', 'timeout')
# B30 (LOCKOUT-2026-09-30.md, "0.9.12 update hypothesis"): Darkbloom updated itself to 0.9.12 at
# 00:02 and many Macs lost routing network-wide until 04:40-04:45 (this one until 05:46) with
# nothing wrong on them. A restart can't fix that. So when Darkbloom's version changed within
# UPDATE_RECENT_SECONDS and the Macs serving this model (all models, when it has few) have been down
# network_health.FLEET_DROP for 15 minutes (fleet_drop, state 'down': for 2 h after the change, the
# worse of this model and all models against the half hour before it, read as FLEET_READING; after
# that, every minute against the same hour on the days before), B23 holds its restart and sends one
# notice naming the update (a 'stall-hold' with UPDATE_HOLD_WORDS). While a dip has begun but not
# been read down yet ('dipping'), B23 waits for it, at most UPDATE_WAIT_EPOCHS epochs past its own
# 3. Once the notice is out it holds until no minute of the last 15 was down that far; then, if this
# Mac still gets no base reward, it is this Mac's own stall: B23's one restart, as before. Without a
# version change, or with a feed that can't tell (stale, days missing): as before.
UPDATE_RECENT_SECONDS = 6 * 3600
UPDATE_WAIT_EPOCHS = 3
# The hold starts the moment other Macs are down, but its one notice waits until the update is
# this old and they still are (BK Main, Oct 1): a short re-verify dip right after an update
# (0.9.0, 0.9.1, 0.9.4, 0.9.6) holds a restart for a few minutes and tells nobody. On BK Strategy
# Lab's 14 updates Sep 6 - Oct 1, 5 got a notice (0.9.3, 0.9.5, 0.9.8, 0.9.11, 0.9.12; Sep 30
# at ~00:34 for an update at 00:03).
UPDATE_NOTICE_DELAY_SECONDS = 30 * 60
# Once the notice is out, a feed that can't tell (a sleep, capacity API errors in the same
# incident) keeps the hold this long, then B23 as before. A 15-minute gap reads unknown for ~27
# minutes: 3 until the newest reading is stale (network_health FLEET_FRESH_SECONDS), the gap,
# then 12 of 15 minutes of readings again (FLEET_MIN_MINUTES). After a sleep it is ~12 minutes.
UPDATE_UNKNOWN_SECONDS = 30 * 60
UPDATE_HOLD_WORDS = 'Restarting won’t help; BloomGauge is waiting for Darkbloom.'
# The steps in words, for notices and pushes (no "probe": Review C N5).
STEP_WORDS = {
    'probe': 'a test request',
    'restart': 'a restart',
    'unstarted': 'a restart that could not start',
    'escape': 'a chance to switch models',
}
SHADOW_WORDS = {
    'restart': 'restart Darkbloom',
    'escape': 'let the Manager try another model',
    'hold': 'stop trying',
}
SHADOW_DOESNT = {'restart': 'restart for this reason', 'escape': 'switch models for this reason'}
# Logging only (Sep 30 lock-out, LOCKOUT-2026-09-30.md §3): while another trigger owns a stall,
# the verdict trigger stands aside, so what Darkbloom's own verdict said went unrecorded. These
# verdict codes are recorded beside that episode instead ('verdictAside', one 'stall-shadow' per
# episode and code: stall_control). It changes no step, trigger, wait or budget.
VERDICT_ASIDE_CODES = ('base_only', 'not_eligible')
# Starved home (Oct 1, a beta 45 trace): with the Manager on, a Mac got the base reward and no paid
# job for ~4 h and BloomGauge said nothing. None of the ladder's triggers armed: no busy peers on
# the model, the verdict trigger only sends a test request, after 3 h quiet is ordinary. So after
# STARVED_SECONDS of awake base-only time (Darkbloom's verdict, guardian_verdict; never without it)
# the Manager sends ONE notice per spell (a 'manager-notice': the problems alerts), unless a stall
# notice ('stall-hold') went out in the spell already. A paid job ends the spell. A notice only:
# no restart, switch or ladder step depends on it.
STARVED_SECONDS = 2 * 3600
STARVED_WORDS = 'idle 2 h, no paid jobs.'
# Beta 55 and earlier said this; a notice from before the update still counts for its spell.
STARVED_WORDS_BEFORE_B56 = 'base reward only for 2 h.'
# "Macs like yours on <other model> are getting work": dedicated Macs of this exact cell, at least
# PEER_MIN_PEERS of them, averaging PEER_MIN_REQ_H over STARVED_MIN_WINDOWS 5-minute windows (an
# hour) or more of the last STARVED_HOURS: gpt-oss is lumpy (67-72% of windows without a request
# network-wide), so never one window. NetworkEvidence.table(hours=STARVED_HOURS).
STARVED_HOURS = 2
STARVED_MIN_WINDOWS = 12
# "Macs like yours get no <home> work": this Mac's same-cell peers on its model had no request in
# STARVED_ZERO_SHARE of their windows over STARVED_HOURS, with STARVED_ZERO_PEERS of them
# (NetworkEvidence.self_percentile). Why not earning? shows it; the notice doesn't need it.
STARVED_ZERO_SHARE = 0.8
STARVED_ZERO_PEERS = 3
# Long requests (b53, Andrew Oct 3 ~15:37: "Base reward only for 36 min ... while Qwen3.8 has
# demand", a false alarm): a model with fewer, longer requests (Qwen3.8: gaps of 11-23 min
# between paid jobs are ordinary, a 32,768-token job takes ~20 min) is quiet longer than gemma.
# So the timings that call a quiet spell a problem scale with the model's normal quiet at the
# current demand (guardian_quiet: this Mac's own quiet spells, else Strategy Lab's table; the
# verdict passes it on as verdict['quiet'] and stall_signal()['quiet']). quiet_seconds() is the
# one place they scale, for the verdict's warning, the ladder and G11 (guardian_shadow), so live
# and shadow agree:
#   probe    the free test request: today's, scaled lightly, to the model's median spell at most
#            QUIET_PROBE_FACTOR x today's
#   restart  its 95th-percentile spell, at most QUIET_RESTART_CAP_SECONDS
#   warn     the verdict's warning ("within normal quiet" ends): its 95th-percentile spell, at
#            most QUIET_WARN_CAP_SECONDS
# Never below today's, and today's exactly while Macs like this one are busy on the model (the
# peer trigger's evidence: then the silence is this Mac's, not the model's), or without a baseline.
# The own trigger (this Mac's steady work of 5+ jobs a minute just stopped) keeps its calibrated
# timings: the model's quiet between requests doesn't describe a flow that steady.
QUIET_PROBE_FACTOR = 2
QUIET_RESTART_CAP_SECONDS = 45 * 60
QUIET_WARN_CAP_SECONDS = 60 * 60
QUIET_RUNGS = ('probe', 'restart', 'warn')
QUIET_SCALED_TRIGGERS = ('session', 'verdict')
# The verdict trigger's free test request inside a spell the verdict calls normal quiet: said as
# a check, not a problem (the screens call it normal too).
QUIET_PROBE_NOTE = (
    'No paid job for a while, which is usual for this model. Sending a free test request to '
    'check that Darkbloom can still reach this Mac.'
)
# Class drought (b53 add-on, Andrew Oct 3 ~16:20: "qwen 3.8 got no jobs for a long time even
# though load/warm provider was ideal and demand was 6x+ above normal ... we should have something
# built in for situations like this"). 15:00:37-16:25 no paid job while Qwen3.8's demand held at
# ~1 request per warm Mac, and the 5 dedicated M5 Pro 48 GB Macs on it got none either (0 req/h
# over 12 windows); the verdict trigger only sent its test request (VERDICT_PROBE_ONLY), so
# nothing moved until the Manager went home at 16:25. When Macs like this one are loaded on the
# model and idle too, while its demand per warm Mac is high, a test request or a restart can't
# help: the work isn't reaching this class at all. So once this Mac's quiet run and its peers'
# idleness span DROUGHT_WINDOWS windows and DROUGHT_SECONDS, with DROUGHT_MIN_PEERS loaded peers
# at the level used (this cell, else the same chip at any memory: never the whole network and
# never zero peers; Strategy Lab's peersLoaded.p10 too when its table states it) and demand held
# at RESTART_MIN_PRESSURE or more, the ladder skips the test request and restart and takes the
# escape (allowed while VERDICT_PROBE_ONLY): the Manager ends an excursion on that model (back
# home), the legacy optimizer may move, and otherwise one notice offers the in-app switch.
DROUGHT_MIN_PEERS = 3
DROUGHT_MAX_REQ_H = 1.0  # the peers' median: ~0 requests an hour
# ... and their mean at most one request per 10 minutes a Mac: with long requests most 5-minute
# windows are empty even for a Mac paid ~20 requests an hour (Qwen3.8's M5 Pro 48 GB peers had a
# median-zero 10-minute bucket in ~40% of hours, Oct 1-3, at a mean of ~46 requests an hour).
DROUGHT_MAX_MEAN_REQ_H = 6.0
DROUGHT_MAX_SERVING_SHARE = 0.2  # ... and at most this share of them in flight at the snapshots
DROUGHT_WINDOWS = 6
DROUGHT_SECONDS = 30 * 60
DROUGHT_LEVELS = (('cell', 'peer_rates'), ('chip', 'chip_rates'))


def shadow_key(step):
    """The words in a verdict-shadow detail that name its step (StallControl dedupes on them)."""
    return 'would %s now' % SHADOW_WORDS.get(step, step)


def shadow_text(step):
    """What a verdict-shadow reason says first: it was a test request only, and what BloomGauge
    would do if the rule were live. "BloomGauge doesn't restart for this reason yet (it is still
    being tested); it would restart Darkbloom now." (Andrew OK'd these words, Oct 13.) Its end
    holds shadow_key(step), which StallControl dedupes on."""
    return "BloomGauge doesn't %s yet (it is still being tested); it %s." % (
        SHADOW_DOESNT.get(step, 'act on this'),
        shadow_key(step),
    )


def aside_key(code):
    """The words in a verdict-aside detail that name its code (StallControl dedupes on them)."""
    return 'Guardian verdict aside: %s.' % code


def aside_text(result):
    """The 'stall-shadow' detail for a verdict code recorded while another trigger owns the
    stall (result: an assess() result with 'verdictAside')."""
    held = " (the verdict's base-reward conditions held)" if result.get('verdictAsideArmed') else ''
    return aside_key(result['verdictAside']) + (
        ' The %s trigger owns this stall%s; the verdict trigger stands aside and nothing more'
        ' happens.' % (result.get('trigger'), held)
    )


def probe_outcome(detail):
    """A test request's outcome from its activity-log sentence (stall_control.describe, also
    inside B15's 'switch-probe' detail): {'served', 'code', 'routed'} ('routed': through
    Darkbloom, not the local engine), or None when the sentence isn't one."""
    text = str(detail or '')
    if 'Test request ' not in text:
        return None
    routed = 'Test request through Darkbloom ' in text
    if ' was served.' in text:
        return {'served': True, 'code': 'served', 'routed': routed}
    if ' failed (' in text:
        code = text.split(' failed (', 1)[1].split(')', 1)[0]
        return {'served': False, 'code': code, 'routed': routed}
    return None


def jobs_since(minutes, model, since, now):
    """This Mac's jobs on `model` in its ready minutes from the one holding `since` to `now`."""
    start = int(since // 60) * 60
    return sum(
        max(0, m['jobs'])
        for m in minutes or ()
        if finite(m.get('at'))
        and start <= m['at'] <= now
        and finite(m.get('jobs'))
        and m.get('model')
        and same_models(m['model'], model)
    )


def base_evidence(tests, peers, minutes, model, since, now):
    """B23: evidence that Darkbloom's side lost this Mac, in words, or None. tests: this Mac's
    test requests since `since` [(at, kind, detail)]; a failed one counts when routing failed
    (BASE_TEST_CODES, a 5xx), a served one when no work followed it for BASE_NO_WORK_SECONDS.
    peers: network_evidence windows: Macs like this one busy for BASE_PEER_SECONDS."""
    tests = sorted(
        (t for t in tests or () if finite(t[0]) and since <= t[0] <= now), key=lambda t: t[0]
    )
    for at, kind, detail in tests:
        outcome = probe_outcome(detail)
        if not outcome:
            continue
        code = outcome['code']
        if not outcome['served']:
            if outcome['routed'] and (code in BASE_TEST_CODES or code.startswith('http-5')):
                return 'a test request came back “%s”' % code.replace('_', ' ')
            continue
        if now - at < BASE_NO_WORK_SECONDS:
            continue
        # The ladder's own test request is a job in this Mac's minutes (B15's is left out).
        own = 1 if kind == 'stall-nudge' else 0
        if jobs_since(minutes, model, at - PROBE_LAG_SECONDS, now) - own < 0.999:
            return 'a test request was served but brought no work in %d min' % ((now - at) // 60)
    peer = peer_stall(peers, model, now, [t[0] for t in tests])
    if peer and peer['busy'] and peer['seconds'] >= BASE_PEER_SECONDS:
        return '%s got a median of %d requests an hour while none reached this one' % (
            peer_words(peer),
            round(peer['peerReqPerHour']),
        )
    return None


def update_words(update):
    """'Darkbloom updated itself to 0.9.12 at 12:02 AM' for a version change (B30). Any version
    change counts, a rollback or downgrade too (every Mac on it restarted); the Why not earning?
    screen names only updates, which it can tie to the spell's start."""
    back = update.get('change') in ('downgrade', 'rollback')
    verb = 'went back to' if back else 'updated itself to'
    return 'Darkbloom %s %s at %s' % (verb, update.get('version') or 'a new version',
                                       clock(update['at']))  # fmt: skip


def fleet_words(fleet):
    """'Macs serving gemma-4-26b-qat-4bit: 380, usually 500' (network_health.fleet_drop)."""
    what = ' '.join(fleet.get('models') or ()) if fleet.get('scope') == 'model' else 'any model'
    return 'Macs serving %s: %s, usually %s' % (
        what,
        '{:,}'.format(int(round(fleet['now']))),
        '{:,}'.format(int(round(fleet['baseline']))),
    )


def update_notice(update, fleet):
    """B30's one notice (a 'stall-hold'): what to know first, the numbers last, so a phone push
    (web_push: 240 characters) keeps the part that matters."""
    return '%s and many Macs lost work too. %s (%s.)' % (
        update_words(update), UPDATE_HOLD_WORDS, fleet_words(fleet)
    )


def update_told(update, attempts, now):
    """When B30's notice for this version change went out: the first 'stall-hold' tagged
    'update' since the change, in the last BASE_NIGHT_SECONDS; None before it. One notice per
    version, whatever the base reward did in between (a paid epoch starts a new spell)."""
    times = [
        a['at']
        for a in attempts
        if a.get('step') == 'hold'
        and a.get('update')
        and finite(a.get('at'))
        and update['at'] <= a['at'] <= now
        and now - a['at'] < BASE_NIGHT_SECONDS
    ]
    return min(times) if times else None


def update_cause(update, fleet, attempts, now):
    """B30's reading when a restart in this spell came first: 'notice' when the update (at most
    UPDATE_RECENT_SECONDS old) left many Macs without work, as update_hold would hold for, and
    is UPDATE_NOTICE_DELAY_SECONDS old ('wait' before that: no notice yet); 'told' when B30's
    notice for it went out already and they are still down; else None."""
    if not isinstance(update, dict) or not finite(update.get('at')) or now < update['at']:
        return None
    if not isinstance(fleet, dict):
        return None
    told = update_told(update, attempts, now) is not None
    if not told and now - update['at'] > UPDATE_RECENT_SECONDS:
        return None
    if network_health.others_affected(fleet, holding=told):
        if told:
            return 'told'
        return 'notice' if now - update['at'] >= UPDATE_NOTICE_DELAY_SECONDS else 'wait'
    return None


def update_hold(update, fleet, attempts, missed, since, now):
    """B30 over B23's restart (UPDATE_RECENT_SECONDS): None to restart as before, or what B23
    does instead: its notice ('hold', update=True), or no step while the ladder's restart waits
    ('blocked'). update: stall_control's Darkbloom version change ({'at', 'version', 'change'})
    or None; fleet: network_health.fleet_drop(), {'state': 'unknown', 'unknownSince'} while the
    feed can't tell (StallControl.fleet), or None; attempts: the ladder's steps of the
    last day (a 'hold' with 'update' is this notice, a 'restart' after it B23's one restart
    once other Macs recovered: no second one that night, even in a new spell). The update must
    be UPDATE_RECENT_SECONDS old at most for a hold, and UPDATE_NOTICE_DELAY_SECONDS old at
    least for its notice (a hold before that has none); once it went out, B30 keeps judging by
    other Macs until the night is over (BASE_NIGHT_SECONDS), whatever the update's age."""
    if not isinstance(update, dict) or not finite(update.get('at')) or now < update['at']:
        return None
    told_at = update_told(update, attempts, now)
    told = told_at is not None
    if (not told and now - update['at'] > UPDATE_RECENT_SECONDS) or not isinstance(fleet, dict):
        return None
    state = fleet.get('state')
    words = update_words(update)
    if network_health.others_affected(fleet, holding=told):
        if told:
            return {
                'step': None,
                'blocked': True,
                'holds': ('restart', 'escape', 'hold'),
                'since': since,
                'update': True,
                'reason': 'No base reward from Darkbloom since %s. %s and many Macs lost work '
                'too (%s). BloomGauge is waiting for Darkbloom; if other Macs recover and this '
                'one doesn’t, it restarts Darkbloom once.'
                % (clock(since), words, fleet_words(fleet)),
            }
        if now - update['at'] < UPDATE_NOTICE_DELAY_SECONDS:
            # Held from the start, told only if it lasts (UPDATE_NOTICE_DELAY_SECONDS).
            return {
                'step': None,
                'blocked': True,
                'holds': ('restart', 'escape', 'hold'),
                'since': since,
                'update': True,
                'reason': 'No base reward from Darkbloom since %s. %s and many Macs lost work '
                'too (%s). BloomGauge is waiting for Darkbloom; if other Macs recover and this '
                'one doesn’t, it restarts Darkbloom once.'
                % (clock(since), words, fleet_words(fleet)),
            }
        notice = update_notice(update, fleet)
        return {'step': 'hold', 'update': True, 'since': since, 'reason': notice}
    gap = fleet.get('unknownSince')
    if told and state == 'unknown' and finite(gap) and 0 <= now - gap < UPDATE_UNKNOWN_SECONDS:
        return {
            'step': None,
            'blocked': True,
            'holds': ('restart', 'escape', 'hold'),
            'since': since,
            'update': True,
            'reason': 'No base reward from Darkbloom since %s. %s and many Macs lost work too. '
            'BloomGauge is waiting for Darkbloom; there are no fresh readings of other Macs '
            'right now.' % (clock(since), words),
        }
    restarted = [
        a['at']
        for a in attempts
        if told and a.get('step') in ('restart', 'unstarted') and told_at <= a['at'] <= now
    ]
    if restarted:
        return {
            'step': None,
            'blocked': True,
            'holds': ('restart', 'escape', 'hold'),
            'since': since,
            'update': True,
            'reason': 'No base reward from Darkbloom since %s. After %s, BloomGauge restarted '
            'Darkbloom once at %s and won’t restart it again tonight.'
            % (clock(since), words, clock(min(restarted))),
        }
    if state == 'dipping' and finite(missed) and missed < BASE_MISSED_EPOCHS + UPDATE_WAIT_EPOCHS:
        # The ladder's escape and hold wait too, so its notice doesn't come before B30's.
        return {
            'step': None,
            'blocked': True,
            'holds': ('restart', 'escape', 'hold'),
            'since': since,
            'update': True,
            'reason': 'No base reward from Darkbloom since %s. %s, and other Macs are losing '
            'work too (%s). BloomGauge waits a few minutes before restarting, to see whether '
            'this is Darkbloom-wide.' % (clock(since), words, fleet_words(fleet)),
        }
    return None


def base_lost(
    signal, attempts, tests, peers, model, loaded, ready_from, minutes, session_start, now,
    switches=(), update=None, fleet=None,
):
    """B23: what Darkbloom's missing base reward calls for now, or None when it doesn't apply
    (the ladder decides as before).

    signal: guardian_verdict.stall_signal() (None without G3, or older than 150 s).
    attempts: the ladder's steps [{'at', 'step', 'model'}] (B23's restart and notice are its
    'restart' and 'hold'). tests: this Mac's test requests [(at, kind, detail)] ('stall-nudge',
    'switch-probe'). peers: network_evidence windows (peer_stall). model: the selection
    Darkbloom serves (one model). loaded: manager.loaded() now. ready_from: when its current
    run of ready minutes began (ready_since). minutes: this Mac's ready minutes (jobs).
    session_start: the provider session's start (daemon-state started_at). switches: when
    BloomGauge started a switch or restart ('switching' events). update, fleet: B30's Darkbloom
    version change and network_health.fleet_drop() (update_hold): a restart after an update that
    left many Macs without work too becomes one notice naming it.

    Returns {'step', 'reason', 'since', ...}: step 'restart' is B23's one restart; 'hold' its
    notice once a restart in this spell (B23's, B22's or the ladder's) didn't bring the base
    back, or B30's notice instead of the restart ('update': True); None with 'blocked': a restart
    in this spell already, or B30 waiting, so the ladder's steps in 'holds' wait (its restart
    always; its escape and hold too once Darkbloom says not eligible, the restart was B23's or
    B30's notice is out, so they don't pre-empt a notice). Its test requests still go."""
    if not isinstance(signal, dict) or not finite(signal.get('at')) or signal.get('accountShared'):
        return None
    if BASE_OUTSIDE_REASONS & set(signal.get('reasons') or ()):
        return None  # macOS < 27 or no App Attest: Darkbloom's rule, not a lost session
    last_base = signal.get('lastBaseAt')
    if not finite(last_base) or not model or len(members(model) or [model]) != 1:
        return None
    if not signal.get('model') or not same_models(signal['model'], model):
        return None
    code = signal.get('code')
    if code in ('earning', 'base_only'):
        return None  # paid work or the base reward is back
    reasons = set(signal.get('reasons') or ())
    # Darkbloom's verdict still says the base is missing (not an outage, stale earnings,
    # BloomGauge's own command or Darkbloom updating, which are 'unknown' for other reasons).
    missing = code == 'not_eligible' or (
        code == 'unknown' and reasons <= {'waiting', 'model_not_loaded'}
    )
    since = signal['baseSince'] if finite(signal.get('baseSince')) else last_base
    # This Mac's own minutes are fresher than the verdict: jobs since just before it was made.
    worked = jobs_since(minutes, model, signal['at'] - BASE_WORK_SECONDS, now) - sum(
        1
        for at, kind, detail in tests or ()
        if kind == 'stall-nudge'
        and finite(at)
        and signal['at'] - BASE_WORK_SECONDS <= at <= now
        and (probe_outcome(detail) or {}).get('served')
    ) >= 0.999
    spell = sorted(
        (a for a in attempts if finite(a.get('at')) and last_base < a['at'] <= now
         and now - a['at'] < BASE_NIGHT_SECONDS),
        key=lambda a: a['at'],
    )  # fmt: skip
    restarts = [a for a in spell if a.get('step') in ('restart', 'unstarted')]
    if restarts:
        if not missing:
            return None  # whether the base is missing can't be told now: the ladder decides
        first = restarts[0]
        at = first['at']
        # Recorded by the switch preflight, yet the session is the one from before it.
        stale = finite(session_start) and session_start < at and now - at >= BASE_RUN_SECONDS
        started = first['step'] == 'restart' and not stale
        told = any(a.get('step') == 'hold' and a['at'] >= at for a in spell)
        # A restart that couldn't start was waited on already: its notice goes out at once.
        due = at + BASE_NOTICE_SECONDS if started else at
        tried = (
            'BloomGauge restarted Darkbloom at %s for a fresh session and won’t restart it '
            'again tonight' % clock(at)
            if started
            else 'BloomGauge’s restart at %s couldn’t start, and it won’t try again tonight'
            % clock(at)
        )
        result = {
            'step': None,
            'blocked': True,
            'holds': ('restart', 'escape', 'hold')
            if code == 'not_eligible' or first.get('base')
            else ('restart',),
            'since': since,
            'restartAt': at,
            'reason': 'No base reward from Darkbloom since %s. %s%s.'
            % (
                clock(since),
                tried,
                '; ask in Darkbloom’s Slack'
                if told or now >= due
                else '; if the base reward isn’t back by %s, it tells you' % clock(due),
            ),
        }
        cause = update_cause(update, fleet, attempts, now)
        if cause in ('told', 'wait') and now >= due:
            # B30's notice for this update went out already (one per version), or goes out once
            # the update is UPDATE_NOTICE_DELAY_SECONDS old: no other one while other Macs are
            # still down; the stall card says why.
            result['reason'] = (
                'No base reward from Darkbloom since %s. %s and many Macs lost work too; %s. '
                'BloomGauge is waiting for Darkbloom.' % (clock(since), update_words(update), tried)
            )
            return result
        notice = (
            not told
            and now >= due
            and signal['at'] >= due
            and signal.get('providerOnline')
            and loaded
            and not worked
        )
        if cause == 'wait':
            return result  # B30's notice, not this one, once the update is old enough
        if notice and cause == 'notice':
            # The ladder (B22, the session trigger) restarted before B23 could hold: the one
            # notice still names the update (B30), not "check Darkbloom".
            result.update(step='hold', update=True, reason=update_notice(update, fleet))
        elif notice:
            result.update(
                step='hold',
                reason=(
                    'Darkbloom still pays this Mac no base reward, %d min after BloomGauge '
                    'restarted it at %s (none since %s).'
                    % ((now - at) // 60, clock(at), clock(since))
                    if started
                    else 'Darkbloom has paid this Mac no base reward since %s, and BloomGauge’s '
                    'restart at %s couldn’t start.' % (clock(since), clock(at))
                )
                + ' BloomGauge won’t restart it again tonight; ask in Darkbloom’s Slack about '
                'a routing or verification problem.',
            )
        return result
    # The restart: Darkbloom judges the Mac not eligible, with nothing visibly broken on this
    # Mac (an unloaded model, trust, memory or heat are other paths' to fix).
    if code != 'not_eligible' or signal.get('link') not in (None, 'unknown'):
        return None
    missed = signal.get('baseMissedEpochs')
    if not finite(missed) or missed < BASE_MISSED_EPOCHS or not signal.get('providerOnline'):
        return None
    day = [a for a in attempts if a.get('step') == 'restart' and now - 86400 < a['at'] <= now]
    if len(day) >= RESTARTS_PER_DAY or any(now - a['at'] < RESTART_SPACING_SECONDS for a in day):
        return None  # the ladder's own caps (3 a day, 1 h apart) hold B23's restart too
    # The model is loaded now and was when the verdict was made (a reload since is fresher
    # than a verdict that may say the model is missing), and no work is arriving.
    if not loaded or not finite(ready_from) or ready_from > signal['at'] - BASE_READY_SECONDS:
        return None
    if worked:
        return None
    # After BloomGauge's own switch or restart the first base payment takes a while (a median
    # 7.9 min after warm and ready, p90 11.8: guardian_budget): only epochs wholly after it
    # count then, Darkbloom's own count (missedEpochs, which starts after BloomGauge's command).
    own = signal.get('missedEpochs')
    if any(finite(t) and last_base < t <= now for t in switches or ()) and not (
        finite(own) and own >= BASE_MISSED_EPOCHS
    ):
        return None
    start = max(since, session_start) if finite(session_start) else since
    evidence = base_evidence(tests, peers, minutes, model, start, now)
    if evidence is None:
        return None
    held = update_hold(update, fleet, attempts, missed, since, now)
    if held:
        return held
    return {
        'step': 'restart',
        'since': since,
        'missedEpochs': missed,
        'reason': BASE_RESTART_NOTE
        + '%d epochs in a row (since %s) while its model was loaded, and %s. Restarting '
        'Darkbloom on the same model once for a fresh session.' % (missed, clock(since), evidence),
    }


# Serving verification (hotfix, Oct 8). After Darkbloom 0.9.18 updated and restarted itself, some
# Macs stayed "Serving verification pending" on Darkbloom's side for 24 h+ with no work: in the
# public /v1/stats row, trust_level self_signed with App Attest not verified (d-inference e3575b9),
# or runtime_verified false. Darkbloom has no re-check command: its "Check serving verification"
# is a button on this Mac's page on Darkbloom's website that only the owner can press (the
# runtime notice's last step, as guardian_release_guard.VERIFY_FIX says); a provider re-checks App Attest on its next coordinator connection, so a
# plain restart of the same model (a fresh session) gets it verified again. verify_due() decides
# that restart; StallControl.verify_check feeds it and Keep this Mac earning's Guardian
# (guardian_modes.Guardian.verify) sends it as `darkbloom restart`, the Autopilot stall restart's
# path, in every mode, through the restart budget (its caps, the update hold, the verifying gate,
# your stop) after the serving-now hold. Never behind the ladder's readiness gates.
# The release guard's reading (guardian_release_guard.STATS_FRESH, RUNTIME_STRIKES), mirrored
# here: this module is public and imports nothing private.
VERIFY_STATS_FRESH = 300
VERIFY_STRIKES = 2  # fresh fetches in a row, same session, still unverified
# The coordinator re-checks a new session at 2-4 and 6-12 min; after 15 its own check is done.
# (The restart budget's own 'verifying' gate holds any restart for 16 min after a start.)
VERIFY_RESTART_AFTER = 15 * 60
VERIFY_PAID_QUIET = 15 * 60  # a paid job this recent: the Mac gets work, nothing to fix
VERIFY_DAY = 24 * 3600  # after the episode's last restart, none for this long
# Restarts per episode by cause (Andrew, Oct 8: the second one 15 min after the first restart's
# new session, same rule as the first): App Attest's call to Apple stalled, or the check ran
# outside the logged-in session, or runtime_verified false: 2. Plain pending with nothing wrong
# here: 4 with a backoff (Oct 11 user report: one restart, then the notice and 11 hours without
# work; a restart by hand 11 hours later verified in 10 minutes). A reconnect forces Darkbloom's
# re-check, so a later try is worth its cost (a Mac that gets no work loses nothing by it); the
# waits keep it from hammering Darkbloom: 1 h after the 1st restart, 2 h after the 2nd, 4 h after
# the 3rd, measured from the previous restart's command. The other causes keep their 15 minutes
# (a restart from BloomGauge's own login session is their cure; waiting would only delay it).
VERIFY_LIMITS = {'stalled': 2, 'session': 2, 'runtime': 2, 'pending': 4}
VERIFY_BACKOFF = {'pending': (3600, 7200, 14400)}
VERIFY_GUI_SESSIONS = ('gui', 'aqua')  # launchd's logged-in session, as daemon-state names it
VERIFY_APP_ATTEST_MACOS = 27  # guardian_release_guard.APP_ATTEST_MACOS
# The fixed start of the restart's activity line ('stall-restart' detail): the ladder, G11 and
# the episode count (StallControl.verify_restarts) tell a verify restart by it.
VERIFY_RESTART_NOTE = "Darkbloom hasn't verified this Mac's session since "
# The give-up notice's fixed part ('manager-notice' detail): one per episode, ordinary (never
# urgent), titled apart by StallControl.send_pending.
VERIFY_NOTICE_WORDS = 'BloomGauge restarted Darkbloom'
VERIFY_NOTICE_TOPIC = 'verif'  # ... with this too (other notices say the first words)
VERIFY_NOTICE = {
    'pending': (  # the count fills in: 'once', '2 times'... (verify_notice_words)
        "Waiting for Darkbloom to approve this Mac's verification (App Attest pending), so it "
        "gets no work for now. BloomGauge restarted Darkbloom %s and will leave it now. Not "
        'BloomGauge.'  # not "Not your Mac.": an old Darkbloom or an unread macOS can be the cause
    ),
    'attest': (
        "Darkbloom still hasn't verified this Mac (App Attest pending), so it gets no work. "
        'BloomGauge restarted Darkbloom and will leave it now; check the status on your '
        'Darkbloom provider page.'
    ),
    'runtime': (
        "Darkbloom still hasn't verified this Mac's session, so it gets no work. BloomGauge "
        'restarted Darkbloom and will leave it for a day now. Press Check serving verification '
        'on your Darkbloom provider page.'
    ),
}
# Apple rejected this Mac's App Attest key (Darkbloom 0.9.22+ daemon-state
# app_attest.last_apple_failure: action 'attestation', result 'apple_invalid_key', DeviceCheck 3).
# Some Macs reject every fresh key; each restart makes Darkbloom generate another one and raises
# Apple's per-device risk metric, and Darkbloom's coordinator already waits 6 h after 3 such
# failures (d-inference docs/reference/app-attest-shadow.md, "Invalid-key enrollment backoff").
# So no restart at all: the notice at once, saying a restart won't help. Its fixed part marks it
# for the notice's lookups (verify_notice_text) as VERIFY_NOTICE_WORDS marks the others.
VERIFY_REJECTED_RESULT = 'apple_invalid_key'
VERIFY_REJECTED_WORDS = "Restarting won't fix it"
VERIFY_REJECTED_NOTICE = (
    "Apple rejected this Mac's App Attest key, so Darkbloom can't verify this Mac and it gets no "
    "work. Restarting won't fix it, so BloomGauge is leaving Darkbloom alone. Contact Darkbloom "
    'support so they can look at this Mac.'
)
VERIFY_CAUSE_WORDS = {
    'stalled': " Apple's App Attest check stalled on this Mac.",
    'session': " Darkbloom's App Attest check ran outside your login session.",
    'runtime': '',
    'pending': '',
}


def verify_notice_words(words, restarts):
    """VERIFY_NOTICE[words] for an episode of `restarts` restarts: only the pending notice counts
    them ('once', '2 times')."""
    text = VERIFY_NOTICE[words]
    if words != 'pending':
        return text
    return text % ('once' if restarts == 1 else '%d times' % restarts)


def verify_notice_text(text):
    """Whether an activity line is the serving-verification give-up notice (VERIFY_NOTICE, or
    VERIFY_REJECTED_NOTICE when Apple rejected the key)."""
    return (
        isinstance(text, str)
        and (VERIFY_NOTICE_WORDS in text or VERIFY_REJECTED_WORDS in text)
        and VERIFY_NOTICE_TOPIC in text
    )


def apple_rejected(attest, started):
    """When Apple rejected this Darkbloom session's App Attest key (VERIFY_REJECTED_RESULT on an
    attestation), from daemon-state's app_attest.last_apple_failure, or None. Darkbloom keeps the
    last failure after a later success, so only one seen since this session started (`started`,
    a minute's slack for clocks) counts; the caller has already found the session unverified."""
    attest = attest if isinstance(attest, dict) else {}
    failure = attest.get('last_apple_failure', attest.get('lastAppleFailure'))
    if not isinstance(failure, dict):
        return None
    if failure.get('action') != 'attestation' or failure.get('result') != VERIFY_REJECTED_RESULT:
        return None
    seen = failure.get('observed_at', failure.get('observedAt'))
    if not finite(seen) or not finite(started) or seen < started - 60:
        return None
    return seen


def verify_cause(seen, attest):
    """Why this Mac's session isn't verified, as the restart decision needs it: 'runtime'
    (runtime_verified false on VERIFY_STRIKES fetches), or for "Serving verification pending"
    (App Attest, VERIFY_STRIKES fetches) 'stalled' (daemon-state app_attest says its call to
    Apple stalled), 'session' (its launch session isn't the logged-in GUI one), 'pending'
    (nothing wrong here), or 'setup': App Attest can't run in this setup (macOS below 27, or
    macOS says it isn't supported: SIP, Startup Security), which a restart can't change and the
    verdict's outside causes (base-macos27, base-app-attest) already name. None: verified.
    `seen`: guardian_release_guard.ReleaseGuard.verify_reading(); `attest`: daemon-state's
    app_attest (snake_case as Darkbloom writes it; the camelCase names are read too)."""
    if not isinstance(seen, dict):
        return None
    if 'untrusted' in (seen.get('status'), seen.get('trustLevel')):
        return 'setup'  # revoked or untrusted keys: a restart can't change it (Fable, Oct 8)
    attest = attest if isinstance(attest, dict) else {}

    def field(snake, camel):
        return attest.get(snake, attest.get(camel))

    # This setup first, whatever else the row says (Fable review, Oct 8): a Mac below macOS 27
    # or with App Attest unsupported is often runtime_verified false too, and restarting it
    # twice a day forever changes nothing.
    macos = seen.get('macos')
    if field('availability_reason', 'availabilityReason') == 'is_supported_false' or (
        finite(macos) and macos < VERIFY_APP_ATTEST_MACOS
    ):
        # Only where App Attest is the Mac's path (self_signed): an MDM ('hardware') Mac on
        # macOS 26 with runtime_verified false still gets its restarts.
        if seen.get('trustLevel') == 'self_signed' or (seen.get('pendingStrikes') or 0) > 0:
            return 'setup'
    if seen.get('runtimeVerified') is False and (seen.get('runtimeStrikes') or 0) >= VERIFY_STRIKES:
        return 'runtime'  # not App Attest: the setup words don't apply
    if (seen.get('pendingStrikes') or 0) < VERIFY_STRIKES:
        return None
    stalled = field('operation_stalled_seconds', 'operationStalledSeconds')
    if finite(stalled) and stalled > 0:
        return 'stalled'
    session = field('launch_session', 'launchSession')
    if isinstance(session, str) and session and session.lower() not in VERIFY_GUI_SESSIONS:
        return 'session'
    return 'pending'


def verify_due(seen, attest, session, started, paid_at, restarts, now):
    """The serving-verification restart (hotfix, Oct 8): {'step': 'restart', 'cause', 'since',
    'reason'}, {'step': 'notice', 'cause', 'since', 'last', 'reason'} once the episode's restarts
    are spent and it is still unverified, or None. Pure.

    seen: this Mac's /v1/stats row (ReleaseGuard.verify_reading: fresh within
    VERIFY_STATS_FRESH, with its strikes and 'since'); attest: daemon-state app_attest; session:
    daemon-state's session id (the row must be this session's); started: daemon-state
    started_at; paid_at: this Mac's last paid job, or None; restarts: the times of earlier verify
    restarts (two days of them). The serving-now hold, the scope (stopped, Keep this Mac earning
    off) and the restart path's own gates are the caller's.

    Gates: the row is fresh and this session's, unverified (verify_cause, not 'setup'), no paid
    job for VERIFY_PAID_QUIET, and this Darkbloom session is VERIFY_RESTART_AFTER old (also after
    our own restart: the second comes 15 min after the first one's new session). An episode is
    the run of restarts each within VERIFY_DAY of the next; once it holds VERIFY_LIMITS[cause]
    restarts, none until VERIFY_DAY after its last, and the notice instead. When Apple rejected
    this session's key (apple_rejected), no restart at all: the notice at once."""
    if not isinstance(seen, dict) or not session or seen.get('id') != session:
        return None
    if not finite(seen.get('at')) or not 0 <= now - seen['at'] <= VERIFY_STATS_FRESH:
        return None
    cause = verify_cause(seen, attest)
    if cause in (None, 'setup'):
        return None
    if finite(paid_at) and now - paid_at < VERIFY_PAID_QUIET:
        return None
    if not finite(started) or started > now + 60 or now - started < VERIFY_RESTART_AFTER:
        return None
    # Our own restart counts from its command too: one that didn't start a new session (it
    # failed, or is still under way) is never followed by the next within VERIFY_RESTART_AFTER.
    if any(finite(t) and 0 <= now - t < VERIFY_RESTART_AFTER for t in restarts or ()):
        return None
    since = seen.get('since') if finite(seen.get('since')) else seen['at']
    since = min(since, started)  # the session's start: unverified all along
    rejected = apple_rejected(attest, started) if cause == 'pending' else None
    if rejected is not None:
        # No restart can help (VERIFY_REJECTED_NOTICE): the notice now, one per rejection.
        return {'step': 'notice', 'cause': 'rejected', 'since': since, 'last': rejected,
                'reason': VERIFY_REJECTED_NOTICE}  # fmt: skip
    times = sorted(t for t in restarts or () if finite(t) and t <= now + 60)
    episode = []
    for t in reversed(times):
        if episode and episode[0] - t >= VERIFY_DAY:
            break
        episode.insert(0, t)
    last = episode[-1] if episode else None
    if last is not None and now - last >= VERIFY_DAY:
        episode, last = [], None  # a day after the last one: a new episode
    if len(episode) >= VERIFY_LIMITS[cause]:
        words = 'pending' if cause == 'pending' else 'runtime' if cause == 'runtime' else 'attest'
        return {'step': 'notice', 'cause': cause, 'since': since, 'last': last,
                'reason': verify_notice_words(words, len(episode))}  # fmt: skip
    backoff = VERIFY_BACKOFF.get(cause)
    if backoff and episode:
        # Waiting between attempts: no restart, no notice (the callers treat any other step as
        # nothing to do); 'next' is when the next try may go.
        gap = backoff[min(len(episode), len(backoff)) - 1]
        if now - last < gap:
            return {'step': 'wait', 'cause': cause, 'since': since, 'last': last,
                    'next': last + gap, 'count': len(episode),
                    'reason': 'BloomGauge restarted Darkbloom %s for this; the next try is at %s.'
                    % ('once' if len(episode) == 1 else '%d times' % len(episode),
                       clock(last + gap))}  # fmt: skip
    return {
        'step': 'restart',
        'cause': cause,
        'since': since,
        'count': len(episode) + 1,
        'reason': VERIFY_RESTART_NOTE
        + "%s, so it gets no work.%s Restarting Darkbloom for a fresh session."
        % (clock(since), VERIFY_CAUSE_WORDS[cause]),
    }


def ready_since(minutes, model, now):
    """When `model`'s current run of ready minutes began, from this Mac's ready minutes
    [{'at', 'model', 'seconds'}] (opt_ready_minutes), or None when it isn't ready now. A minute
    with fewer ready seconds than it had time for holds the run's start (its ready seconds taken
    as its last ones: the latest start the minutes allow)."""
    rows = sorted(
        (m for m in minutes or () if finite(m.get('at')) and m['at'] <= now
         and finite(m.get('seconds')) and m['seconds'] > 0 and m.get('model')
         and same_models(m['model'], model)),
        key=lambda m: -m['at'],
    )  # fmt: skip
    if not rows or now - rows[0]['at'] > 120:
        return None
    start = None
    for i, m in enumerate(rows):
        if start is not None and start - m['at'] > 60:
            break  # a minute without readiness: the run began after it
        end = min(now, m['at'] + 60)
        # The minute in progress lags the readings by a few seconds; a reload takes 30 s or more.
        if m['seconds'] < end - m['at'] - (20 if i == 0 else 2):
            return end - m['seconds']
        start = m['at']
    return start


def clock(at):
    """'12:18 AM' (local time), for status lines and notices."""
    return time.strftime('%I:%M %p', time.localtime(at)).lstrip('0')


def restart_words(at):
    """The waiting ladder's status line (beta 54): 'Restarting Darkbloom at 3:27 PM (one restart
    an hour).' The Manager's clock words (manager.clock), imported here: manager imports the
    ladder's caller."""
    try:
        from manager import clock as words
    except Exception:
        words = clock
    return 'Restarting Darkbloom at %s (one restart an hour).' % words(at)


def steps_text(taken):
    """The steps taken, for notices: 'a test request and a restart'."""
    words = [STEP_WORDS.get(s, s) for s in taken]
    if len(words) < 2:
        return ''.join(words)
    return '%s and %s' % (', '.join(words[:-1]), words[-1])


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def quiet_seconds(today, quiet, rung, peers_busy=False):
    """Seconds of silence before `rung` ('probe', 'restart' or 'warn') for a timing that is
    `today` seconds, scaled with the model's normal quiet (guardian_quiet.baseline: 'p50Min',
    'p95Min', 'horizonMin', 'floorMin'). Never below `today`; `today` while Macs like this one
    are busy or without a baseline (see QUIET_RUNGS above)."""
    if peers_busy or rung not in QUIET_RUNGS or not isinstance(quiet, dict):
        return today
    if rung == 'probe':
        median = quiet.get('p50Min')
        if not finite(median):
            return today
        return max(today, min(QUIET_PROBE_FACTOR * today, 60 * median))
    # The tail: the 95th-percentile spell, Strategy Lab's quiet horizon, and the longest gap seen
    # in a narrower class cell whose 95th percentile wasn't reached (guardian_quiet.table_cell).
    tail = [quiet.get(k) for k in ('p95Min', 'horizonMin', 'floorMin')]
    tail = [v for v in tail if finite(v)]
    if not tail:
        return today
    cap = QUIET_RESTART_CAP_SECONDS if rung == 'restart' else QUIET_WARN_CAP_SECONDS
    return max(today, min(cap, 60 * max(tail)))


def same_models(a, b):
    """Two selections share a model ('a' and 'a+b' do)."""
    return bool(set(members(a) or [a]) & set(members(b) or [b]))


def demand(samples, start, end):
    rows = [
        s
        for s in samples
        if start <= s['at'] < end and all(finite(s.get(k)) for k in ('active', 'queued', 'warm'))
    ]
    if len(rows) < 3:
        return None
    load = sum(s['active'] + s['queued'] for s in rows) / len(rows)
    warm = sum(s['warm'] for s in rows) / len(rows)
    return {'load': load, 'pressure': load / max(1, warm), 'samples': len(rows)}


def demand_held(samples, last, now):
    """(held, baseline, recent): whether the model's network demand held since work stopped at
    `last`. The last 3 minutes' load and pressure against the BASELINE_SECONDS before `last`,
    each at DEMAND_HELD or more. Three states: True/False only with readings on both sides;
    missing readings (a capacity outage, a model absent from the list) are None, unknown, and
    never count as a fall."""
    base = demand(samples, last - BASELINE_SECONDS, last)
    recent = demand(samples, now - 180, now)
    held = (
        None
        if not (base and recent and base['load'] > 0)
        else recent['load'] >= DEMAND_HELD * base['load']
        and recent['pressure'] >= DEMAND_HELD * base['pressure']
    )
    return held, base, recent


def demand_low(recent):
    """The restart's pressure gate: the last 3 minutes' requests per warm provider (demand())
    below RESTART_MIN_PRESSURE, or no fresh readings."""
    return not (recent and recent['pressure'] >= RESTART_MIN_PRESSURE)


def peers_busy(peer):
    """Macs like this one are getting work while this one has had none for PEER_SILENCE_SECONDS
    (peer_stall's reading): demand for this hardware held, whatever the model's readings say."""
    return bool(peer and peer.get('busy') and finite(peer.get('seconds'))
                and peer['seconds'] >= PEER_SILENCE_SECONDS)  # fmt: skip


def peers_working(peer):
    """Macs like this one busy (peers_busy), or getting finished work at all (peer_stall's
    'working', beta 54) while this one has had none for PEER_SILENCE_SECONDS: demand for this
    hardware held. Lifts the restart's pressure gate and the demand-fell escape; no trigger."""
    return bool(peers_busy(peer) or (
        peer and peer.get('working') and finite(peer.get('seconds'))
        and peer['seconds'] >= PEER_SILENCE_SECONDS
    ))  # fmt: skip


def peers_pending(peer):
    """Macs like this one busy or working on the model, but this Mac's quiet run is still shorter
    than PEER_SILENCE_SECONDS (a new session, or the windows after an outage): the reading that
    could lift the pressure gate is minutes away, so the ladder waits for it instead of stopping."""
    return bool(
        peer
        and (peer.get('busy') or peer.get('working'))
        and finite(peer.get('seconds'))
        and peer['seconds'] < PEER_SILENCE_SECONDS
    )


# W8b (Oct 4): G11 asks restart_demand again every 15 s, where the ladder asks once at its restart
# step and then holds for good, so a gate that lifts on one reading lifts on the first one that
# allows it. Sun Oct 4 05:31-05:56 on Andrew's Mac (gemma, 0.07-0.28 requests per warm provider
# throughout) the low gate held G11's restart until 05:50:56, when G3's quiet run reached 10
# minutes with Macs like this one busy (M5 Pro 48 GB, ~120 finished requests an hour each from
# 05:40 after nothing 05:27-05:40 like this Mac); G11 restarted at 05:51:41 and the work came back
# at 05:56 by itself. So for G11 the gate lifts only on sustained evidence: the model's demand at
# RESTART_MIN_PRESSURE in each of the last RELEASE_READINGS readings over RELEASE_SECONDS (and the
# ladder's own 3-minute reading), or Macs like this one busy for PEER_RESTART_SILENCE_SECONDS (the
# peer trigger's own restart point: once similar Macs were busy for 10 minutes the silence ended
# within 10 more 53% of the time, after 20 only 34%). Live's ladder is unchanged.
RESTART_DEMAND_RELEASE_SECONDS = 10 * 60
RESTART_DEMAND_RELEASE_READINGS = 2


def demand_sustained(samples, now):
    """The model's requests per warm provider (demand()) at RESTART_MIN_PRESSURE or more in each
    of the RESTART_DEMAND_RELEASE_READINGS back-to-back readings over the last
    RESTART_DEMAND_RELEASE_SECONDS (two 5-minute readings). A reading without samples is not."""
    span = RESTART_DEMAND_RELEASE_SECONDS / RESTART_DEMAND_RELEASE_READINGS
    for i in range(RESTART_DEMAND_RELEASE_READINGS):
        found = demand(samples, now - (i + 1) * span, now - i * span)
        if not (found and found['pressure'] >= RESTART_MIN_PRESSURE):
            return False
    return True


def peers_busy_long(peer):
    """Macs like this one busy, or getting finished work (peers_working, beta 54), while this one
    has had no work for PEER_RESTART_SILENCE_SECONDS: the peer trigger's restart point (W8b's
    sustained evidence: G11 asks every step, so one reading must never be enough)."""
    return bool(peers_working(peer) and peer['seconds'] >= PEER_RESTART_SILENCE_SECONDS)


def restart_demand(samples, last, now, peer=None):
    """The ladder's demand reading for a stall whose work stopped at `last`, for a reader outside
    it (Guardian G11's shadow plan, W8): {'held', 'pressure', 'gate'}. gate 'fell': demand fell
    (demand_held False), where the ladder escapes and the manager takes no step; 'low': the
    restart's pressure gate (demand_low), where the ladder skips the restart; None: demand
    allows a restart. The ladder's precedence, with W8b's hysteresis for a reader that asks every
    step: 'low' also while the bar wasn't met over the last 10 minutes (demand_sustained), and
    Macs like this one overrule both only once busy for 20 minutes (peers_busy_long)."""
    held, _, recent = demand_held(samples, last, now)
    gate = (
        None
        if peers_busy_long(peer)
        else 'fell'
        if held is False
        else 'low'
        if demand_low(recent) or not demand_sustained(samples, now)
        else None
    )
    return {
        'held': held,
        'pressure': None if recent is None else recent['pressure'],
        'gate': gate,
    }


def load_by_minute(samples):
    """{minute start: mean active + queued requests} from the model's network samples."""
    grouped = {}
    for s in samples or ():
        if finite(s.get('at')) and finite(s.get('active')) and finite(s.get('queued')):
            grouped.setdefault(int(s['at'] // 60) * 60, []).append(s['active'] + s['queued'])
    return {m: sum(v) / len(v) for m, v in grouped.items()}


def due_jobs(minutes, samples, model, last, now):
    """Jobs this Mac should have had on `model` since `last` at its own usual share of the
    model's network load: (its jobs / the load, over its warm minutes in the EPISODE_LIMIT
    before `last`) x the load over its warm minutes since. None without enough history
    (VERDICT_SHARE_MINUTES minutes with a load reading and VERDICT_SHARE_JOBS jobs)."""
    loads = load_by_minute(samples)

    def load(at):
        m = int(at // 60) * 60
        for offset in (0, -60, 60, -120, 120):
            if m + offset in loads:
                return loads[m + offset]
        return None

    jobs = weight = seen = 0
    for m in minutes:
        if (
            m.get('model') == model
            and last - EPISODE_LIMIT_SECONDS <= m['at'] < last
            and m.get('seconds', 0) >= 59
            and finite(m.get('jobs'))
        ):
            at = load(m['at'])
            if at is not None and at > 0:
                jobs, weight, seen = jobs + max(0, m['jobs']), weight + at, seen + 1
    if seen < VERDICT_SHARE_MINUTES or jobs < VERDICT_SHARE_JOBS or weight <= 0:
        return None
    share = jobs / weight
    due = 0.0
    for m in minutes:
        if m.get('model') == model and m['at'] >= last and m['at'] + 60 <= now:
            at = load(m['at'])
            if at is not None:
                due += share * at * max(0, min(60, m.get('seconds', 0))) / 60
    return due


def peer_stall(windows, model, now, probes=(), usual=None, through=False):
    """The latest unbroken run of this Mac's public-counter windows on `model` with no work,
    and what its same-level peers got meanwhile; None without such a run.

    windows: network_evidence.own_windows() [{'at', 'start', 'model', 'requests', 'trusted',
    'peers', 'peer_rates', 'chip_rates', 'all_rates'}]; a window exists only while this Mac was
    live with `model` loaded in both snapshots. probes: times of this episode's test requests,
    whose own request is not network work. usual: this Mac's paid share of its ready hours on the
    model (PEER_USUAL_DAYS), or None: the network level needs PEER_USUAL_SHARE. 'level': the
    peers used (PEER_LEVELS: this cell, else the first with PEER_MIN_PEERS Macs); 'guarded': the
    network level had them but this Mac doesn't usually get work on the model. 'busy' is the
    trigger: enough peers, clearly getting work, still now. through: this Mac's own 'serving'
    windows don't end the run (quiet_run), for the test request through a stuck request only."""
    run = quiet_run(windows, model, now, probes, through)
    if not run:
        return None
    count = lambda field: level_count(run, field)  # noqa: E731

    level, field, guarded = 'cell', 'peer_rates', False
    for name, key in PEER_LEVELS:
        if count(key) >= PEER_MIN_PEERS:
            if name == 'network' and not (finite(usual) and usual >= PEER_USUAL_SHARE):
                guarded = True
                break
            level, field = name, key
            break
    rates = [r for w in run for r in w.get(field) or ()]
    latest = run[0].get(field) or ()
    peers = count(field)
    median = statistics.median(rates) if rates else 0.0
    share = serving_share(run, field)
    finished = any(
        r > 0 for w in run if w['at'] >= now - PEER_FINISHED_SECONDS for r in w.get(field) or ()
    )
    in_flight = bool(
        share is not None
        and share >= PEER_MIN_SERVING_SHARE
        and (run[0].get(SERVING_FIELDS[field]) or 0) > 0
        and finished
    )
    mean = sum(rates) / len(rates) if rates else 0.0
    working = bool(
        peers >= PEER_MIN_PEERS
        and rates
        and mean >= PEER_WORK_MIN_REQ_H
        and sum(1 for r in rates if r > 0) >= PEER_WORK_SHARE * len(rates)
        and any(r > 0 for r in latest)
    )
    return {
        'since': run[-1]['start'],
        'seconds': run[0]['at'] - run[-1]['start'],
        'windows': len(run),
        'peers': peers,
        'peerReqPerHour': median,
        'peerMeanReqPerHour': mean,
        'peerZeroShare': sum(1 for r in rates if r == 0) / len(rates) if rates else None,
        'cell': run[0].get('cell'),
        'dedicated': run[0].get('dedicated'),
        'level': level,
        'usual': usual if finite(usual) else None,
        'guarded': guarded,
        'servingShare': None if share is None else round(share, 3),
        'busy': bool(
            peers >= PEER_MIN_PEERS
            and (
                (median >= PEER_MIN_REQ_H and latest and statistics.median(latest) > 0)
                or in_flight
            )
        ),
        'working': working,
    }


def quiet_run(windows, model, now, probes=(), through=False):
    """This Mac's latest unbroken run of public-counter windows on `model` with no work (newest
    first), fresh within PEER_FRESH_SECONDS, or []. peer_stall's and class_drought's. A window
    where this Mac itself was serving a request ends the run, unless its status has said serving
    for OWN_SERVING_CAP_SECONDS or more without a finished request (stuck, serving_now's cap).
    through (beta 57, STUCK_PROBE_SILENCE): its own 'serving' windows never end the run; a
    finished request still does."""
    names = set(members(model)) or {model}
    ordered = sorted(windows or (), key=lambda w: -w['at'])
    streak = [w for w in itertools.takewhile(lambda w: w.get('serving') is True, ordered)]
    stuck = through or (
        bool(streak) and streak[0]['at'] - streak[-1]['start'] >= OWN_SERVING_CAP_SECONDS
    )
    run = []
    for w in ordered:
        allowed = sum(1 for t in probes if w['start'] - PROBE_LAG_SECONDS <= t <= w['at'])
        if (
            w.get('model') not in names
            or not finite(w.get('requests'))
            or w['requests'] > allowed
            or w.get('trusted') is False  # not authorized to serve; None: the field is missing
            or (w.get('serving') is True and not stuck)  # working on a request: not quiet
            or (run and abs(run[-1]['start'] - w['at']) > 1)  # a gap: the run ends there
        ):
            break
        run.append(w)
    if not run or not 0 <= now - run[0]['at'] <= PEER_FRESH_SECONDS:
        return []
    return run


def level_count(run, field):
    """A typical window's count of Macs at a level (the median over the run)."""
    return int(statistics.median(
        (w.get('peers') or 0) if field == 'peer_rates' else len(w.get(field) or ())
        for w in run
    ))  # fmt: skip


def serving_share(run, field):
    """The share of peer-windows at a level (`field`: 'peer_rates', ...) in which the peer was
    working on a request at the closing snapshot; None when the windows don't say (older ones)."""
    key = SERVING_FIELDS.get(field)
    known = [w for w in run if finite(w.get(key))]
    seats = sum(len(w.get(field) or ()) for w in known)
    return sum(w[key] for w in known) / seats if seats else None


def class_drought(windows, model, now, probes=(), table_peers=None):
    """Macs like this one loaded on `model` and idle with it (see DROUGHT_MIN_PEERS above):
    {'level', 'peers', 'peerReqPerHour', 'windows', 'seconds', 'since', 'cell'}, or None. Only
    the peer evidence; the demand half is drought_demand(). `table_peers`: Strategy Lab's
    peersLoaded.p10 for this model and class, when its table states it (< DROUGHT_MIN_PEERS
    blocks). Works the same for every chip and memory cell: a thin cell widens to its chip."""
    if finite(table_peers) and table_peers < DROUGHT_MIN_PEERS:
        return None
    run = quiet_run(windows, model, now, probes)
    seconds = run[0]['at'] - run[-1]['start'] if run else 0
    if len(run) < DROUGHT_WINDOWS or seconds < DROUGHT_SECONDS:
        return None
    for level, field in DROUGHT_LEVELS:
        peers = level_count(run, field)
        if peers >= DROUGHT_MIN_PEERS:
            break
    else:
        return None  # too few loaded peers even on this chip: no drought is called
    if level_count(run[:1], field) < DROUGHT_MIN_PEERS:
        return None  # the newest window must have them too
    rates = [r for w in run for r in w.get(field) or ()]
    median = statistics.median(rates) if rates else None
    if median is None or median > DROUGHT_MAX_REQ_H or any(run[0].get(field) or ()):
        return None
    if sum(rates) / len(rates) > DROUGHT_MAX_MEAN_REQ_H:
        return None
    share = serving_share(run, field)
    if share is not None and share > DROUGHT_MAX_SERVING_SHARE:
        return None  # they are working on requests (long ones finish after many windows)
    return {
        'level': level,
        'peers': peers,
        'peerReqPerHour': median,
        'windows': len(run),
        'seconds': seconds,
        'since': run[-1]['start'],
        'cell': run[0].get('cell'),
    }


def drought_demand(held, pressure):
    """The demand half of a class drought: the model's demand didn't fall (held True, or no
    reading to compare) and its requests per warm Mac are at the restart's bar or more."""
    return held is not False and finite(pressure) and pressure >= RESTART_MIN_PRESSURE


def drought_text(model, drought):
    """The drought in plain words (the decision log, the notice)."""
    return (
        'Macs like yours on %s are getting no work either (%s, none in %d min) while its '
        'load is high.'
        % (
            model_words(model),
            peer_words({**drought, 'level': drought.get('level')}).replace(
                ' (any memory)', ' at any memory'
            ),
            max(1, round(drought['seconds'] / 60)),
        )
    )


def stuck_grounds(result):
    """Beta 57: the ladder's own grounds for a test request through a request in flight that
    shows no progress (serving_now.stuck decides that part): no paid job for STUCK_PROBE_SILENCE
    and Macs like this one busy through this Mac's own request (peersBusyThrough). Never for the
    restart you asked for, a class drought (Macs like this one idle too) or a stall the ladder
    stopped trying on (hold)."""
    r = result if isinstance(result, dict) else {}
    return bool(
        r.get('trigger') not in ('user', 'drought')
        and r.get('model')
        and finite(r.get('silenceSeconds'))
        and r['silenceSeconds'] >= STUCK_PROBE_SILENCE
        and r.get('peersBusyThrough') is True
        and 'hold' not in (r.get('taken') or ())
    )


def stuck_probe_due(result, now):
    """stuck_grounds, and the test requests' spacing allows one now (NUDGE_REPEAT_CAP per
    NUDGE_REPEAT_SECONDS, any model's)."""
    last = (result or {}).get('recentProbeAt')
    return stuck_grounds(result) and (not finite(last) or now - last >= NUDGE_REPEAT_SECONDS)


def peer_words(peer):
    """The peers by the level used (peer_stall): '6 similar Macs', '7 M1 Ultra Macs (any
    memory)', or '240 Macs on this model across the network (this Mac was paid on it in 80% of
    its ready hours over 7 days)'."""
    level = peer.get('level')
    if level == 'chip':
        chip = str(peer.get('cell') or '').rpartition('|')[0] or 'same-chip'
        return '%d %s Macs (any memory)' % (peer['peers'], chip)
    if level == 'network':
        return (
            '%d Macs on this model across the network (this Mac was paid on it in %d%% of its '
            'ready hours over %d days)'
            % (peer['peers'], round(100 * (peer.get('usual') or 0)), PEER_USUAL_DAYS)
        )
    return '%d similar Macs' % peer['peers']


def usual_share(usual, model):
    """This Mac's paid share of ready hours on `model` from {model: share}
    (stall_control.usual_shares; a pair: its best member), or None."""
    if not isinstance(usual, dict) or not model:
        return None
    found = [usual[m] for m in members(model) or [model] if finite(usual.get(m))]
    return max(found) if found else None


def model_words(model):
    """A model in a notice, by its display name (beta 57: serving_health.label, the app's
    model-label): 'gemma-4-26b-qat-4bit' -> 'Gemma 4 26B', 'gpt-oss-20b' -> 'GPT-OSS 20B'."""
    try:
        from serving_health import label  # lazy: never a cycle at import

        return label(str(model or '')) or str(model or '')
    except Exception:  # never fails a notice over a name
        return str(model or '').split('/')[-1]


def class_work(table, bench, home=None):
    """What Macs like this one (its cell: chip, tier and memory) get, for the starved-home notice
    and Why not earning?, or None without a home model. table: NetworkEvidence.table(hours=
    STARVED_HOURS); bench: NetworkEvidence.self_percentile(hours=STARVED_HOURS); home: this Mac's
    model (default: the bench's).

    {'model': home, 'zeroShare', 'peers', 'starved'}: the home's same-cell peers' share of windows
    without a request, and whether it clears STARVED_ZERO_SHARE with STARVED_ZERO_PEERS (None
    without STARVED_MIN_WINDOWS of this Mac's windows on it); 'other': the other single model
    whose dedicated Macs of this cell average the most requests an hour, {'model', 'reqPerHour',
    'macs'}, when it clears PEER_MIN_PEERS, PEER_MIN_REQ_H and STARVED_MIN_WINDOWS; else None."""
    bench = bench if isinstance(bench, dict) else {}
    home = home or bench.get('model')
    if not home:
        return None
    out = {'model': home, 'zeroShare': None, 'peers': None, 'starved': False, 'other': None}
    if (
        bench.get('model')
        and same_models(bench['model'], home)
        and (bench.get('windows') or 0) >= STARVED_MIN_WINDOWS
        and finite(bench.get('peer_p_zero'))
    ):
        out.update(zeroShare=bench['peer_p_zero'], peers=bench.get('peers'))
        out['starved'] = bool(
            bench['peer_p_zero'] >= STARVED_ZERO_SHARE
            and (bench.get('peers') or 0) >= STARVED_ZERO_PEERS
        )
    rows = (table or {}).get('models') if isinstance(table, dict) else None
    best = None
    for e in rows if isinstance(rows, list) else ():
        model = e.get('model') if isinstance(e, dict) else None
        if (
            not model
            or len(members(model) or [model]) != 1
            or same_models(model, home)
            or e.get('source') != 'cell'
            or e.get('dedicated_only') is not True
            or (e.get('providers') or 0) < PEER_MIN_PEERS
            or (e.get('windows') or 0) < STARVED_MIN_WINDOWS
            or not finite(e.get('req_h'))
            or e['req_h'] < PEER_MIN_REQ_H
        ):
            continue
        if best is None or e['req_h'] > best['req_h']:
            best = e
    if best:
        out['other'] = {
            'model': best['model'],
            'reqPerHour': best['req_h'],
            'macs': best['providers'],
        }
    return out


def starved_spell(signal, model, seconds=STARVED_SECONDS):
    """When the starved-home notice's spell began (the verdict's base-only spell: since the last
    paid job), once it has lasted `seconds` (STARVED_SECONDS) of awake time on `model` (one
    model) with the base reward paid to this Mac; else None."""
    if not isinstance(signal, dict) or signal.get('code') != 'base_only':
        return None
    if not signal.get('basePaid') or signal.get('accountShared'):
        return None
    if not model or len(members(model) or [model]) != 1:
        return None
    if not signal.get('model') or not same_models(signal['model'], model):
        return None
    silence = signal.get('silenceSeconds')
    if not finite(silence) or silence < seconds or not finite(signal.get('since')):
        return None
    return signal['since']


def starved_text(model, work):
    """The starved-home notice: another model when dedicated Macs like this one are getting work
    on it (class_work 'other'), else that a restart often helps (Why not earning?'s Restart)."""
    other = (work or {}).get('other') if isinstance(work, dict) else None
    head = '%s: %s' % (model_words(model), STARVED_WORDS)
    if other:
        return (
            '%s Macs like yours running %s are getting work. To try it, open Why not earning? '
            'in BloomGauge.' % (head, model_words(other['model']))
        )
    return '%s Restarting Darkbloom often fixes this. You can restart it from Why not earning?' % head


def peer_sentence(peer, silence):
    """The peer trigger in plain words, for the stall card and the decision log."""
    minutes = max(1, round(silence / 60))
    share = peer.get('servingShare')
    if peer['peerReqPerHour'] < PEER_MIN_REQ_H and finite(share):
        # Busy by requests in flight (long requests finish after many windows).
        return PEER_NOTE + ' %s were working on requests %d%% of the time; none reached this ' \
            'one in %d min.' % (peer_words(peer), round(100 * share), minutes)  # fmt: skip
    return (
        PEER_NOTE
        + ' %s got a median of %d requests an hour; none reached this one in %d min.'
        % (peer_words(peer), round(peer['peerReqPerHour']), minutes)
    )


def assess(
    minutes,
    network,
    attempts,
    switches,
    session_start,
    now,
    probe_available=True,
    peers=None,
    verdict=None,
    usual=None,
    own_tests=(),
):
    """Next recovery step for the current episode, or none.

    minutes: this Mac's warm minutes [{'at', 'model', 'seconds', 'jobs'}], any model.
    network: {model: [{'at', 'active', 'queued', 'warm'}]} network capacity samples.
    attempts: recovery steps already taken [{'at', 'step', 'model'}].
    switches: times BloomGauge started a model switch (any reason).
    peers: this Mac's recent public-counter windows with its peers' rates (see peer_stall),
    or None (no evidence, or a network-wide outage: the peer trigger stays quiet).
    verdict: guardian_verdict.stall_signal() (Darkbloom's base reward and paid jobs), or None.
    usual: {model: this Mac's paid share of its ready hours} (the peer trigger's network level).
    own_tests: times of BloomGauge's other test requests ('switch-probe': B15's). Darkbloom's public request counter counts a served one, so the peer trigger
    allows for them as for its own probe; without that a test request right after a start
    restarted the peer trigger's silence (a burst of them could delay its restart by a window or
    two). Recorded jobs already leave them out (Optimizer.expect_test_job).
    """
    probes = {int(a['at'] // 60) * 60 for a in attempts if a.get('step') == 'probe'}
    # A probe's own one-token job is not network work.
    worked = [
        m
        for m in minutes
        if finite(m.get('jobs'))
        and m['jobs'] >= (2 if m['at'] in probes or m['at'] - 60 in probes else 1)
        and m['at'] + 60 <= now
    ]
    result = {
        'step': None,
        'status': 'ok',
        'reason': None,
        'silenceSeconds': None,
        'requiredSeconds': None,
        'baselineJobsPerMinute': None,
        'demandHeld': None,
        'model': None,
        'episodeStart': None,
        'taken': [],
        'trigger': None,
        'peers': None,
        'shadow': None,  # the verdict trigger's next step while it is probe-only
        # Beta 54, for the stall card (LADDER-B54.md): when the next restart is due (epoch s, or
        # None), when the next test request may go and when the last went (this episode's), and
        # the test requests' cap. 'waiting': 'restart' while the ladder waits for the spacing,
        # 'peers' while it waits for the peer reading, else None.
        'restartAt': None,
        'nextProbeAt': None,
        'lastProbeAt': None,
        'probeCap': {'count': NUDGE_REPEAT_CAP, 'seconds': NUDGE_REPEAT_SECONDS},
        'waiting': None,
        # Beta 57 (stuck_grounds): the latest test request on any model (the spacing), and Macs
        # like this one busy read through this Mac's own request in flight.
        'recentProbeAt': max(
            (a['at'] for a in attempts if a.get('step') == 'probe' and finite(a.get('at'))),
            default=None,
        ),
        'peersBusyThrough': False,
    }
    # A session that never got a job has no steady work to compare against: the session
    # trigger judges it by its model's demand instead. An episode of the own or peer trigger
    # (recent work, then this ladder's restart or escape) keeps its trigger.
    ended = max(m['at'] for m in worked) + 60 if worked else None
    recent_work = ended is not None and now - ended <= EPISODE_LIMIT_SECONDS
    # This session continues that work's episode when the ladder's latest step before it, since
    # the work ended, was that episode's restart or escape (on the model that worked). After a
    # test request or a hold, or a restart of another model's session-trigger chain, the session
    # was started by something else (a pick, the manager's return home): its own episode.
    worked_model = max(worked, key=lambda m: m['at'])['model'] if worked else None
    handover = (
        max(
            (a for a in attempts if finite(session_start) and ended <= a['at'] <= session_start),
            key=lambda a: a['at'],
            default=None,
        )
        if recent_work
        else None
    )
    handed = bool(
        handover
        and handover.get('step') in ('restart', 'escape')
        and (not handover.get('model') or same_models(handover['model'], worked_model))
    )
    fresh = finite(session_start) and (
        not recent_work
        # Minutes are whole: the old session's last job can share the minute this one
        # started in (a switch mid-minute), so that minute's end may pass the start.
        or (ended <= session_start + 60 and not handed)
    )
    own = sorted(
        (m for m in minutes if fresh and m['at'] >= session_start and m['at'] + 60 <= now),
        key=lambda m: m['at'],
    )
    if own:
        # Jobs are spread over the minutes a sample spans (0.4 + 0.6 is one job): count the
        # session's jobs, less the test requests' own.
        tests = sum(1 for a in attempts if a.get('step') == 'probe' and a['at'] >= session_start)
        jobs = sum(m['jobs'] for m in own if finite(m.get('jobs')) and m['jobs'] > 0)
        if jobs - tests >= 0.999:
            own = []
    if not worked and not own:
        result.update(status='quiet', reason='No recent steady work to compare against.')
        return result
    if own:
        # One episode across the sessions this ladder's restarts and escapes start: it began
        # with the first of its steps (or this session), so its steps and hold carry over. The
        # steps on another model belong to another episode (a test request on the old model,
        # then a pick or the manager's return home: Guardian replay, Sep 29), unless an escape
        # from that model started this session. A session something else started (after a
        # test request, a hold or a restart that couldn't start: you, Darkbloom, a pick) is a
        # new episode, so a hold ends with its episode (BK Main, Sep 29); old steps otherwise
        # age out after EPISODE_LIMIT_SECONDS.
        since = ended if recent_work else now - EPISODE_LIMIT_SECONDS
        model = own[-1]['model']
        steps = [a for a in attempts if a['at'] >= since]
        before = max(
            (a for a in steps if a['at'] <= session_start), key=lambda a: a['at'], default=None
        )
        escaped = bool(before and before.get('step') == 'escape')
        carried = bool(
            before
            and before.get('step') in ('restart', 'escape')
            and (escaped or not before.get('model') or same_models(before['model'], model))
        )
        last = min(
            [session_start]
            + [
                a['at']
                for a in steps
                if carried and (escaped or not a.get('model') or same_models(a['model'], model))
            ]
        )
    else:
        last = max(m['at'] for m in worked) + 60
        model = next(m['model'] for m in worked if m['at'] + 60 == last)
    # Silence is observed warm time since the last job, not wall time: a Mac that
    # slept, or a BloomGauge that was closed, saw nothing and must not count it.
    silence = sum(
        max(0, m.get('seconds', 0))
        for m in minutes
        if m['at'] >= last and m['at'] + 60 <= now and (not own or m['model'] == model)
    )
    before = [
        m
        for m in minutes
        if m['model'] == model
        and last - BASELINE_SECONDS <= m['at'] < last
        and m.get('seconds', 0) >= 59
    ]
    jobs = sum(max(0, m['jobs']) for m in before if finite(m.get('jobs')))
    active = sum(1 for m in before if finite(m.get('jobs')) and m['jobs'] >= 1)
    rate = jobs / (BASELINE_SECONDS / 60)
    result.update(
        model=model, silenceSeconds=silence, baselineJobsPerMinute=rate, episodeStart=last
    )
    tested = [a['at'] for a in attempts if a.get('step') == 'probe' and a['at'] >= last] + [
        t for t in own_tests or () if finite(t) and t >= last - PROBE_LAG_SECONDS
    ]
    peer = peer_stall(peers, model, now, tested, usual_share(usual, model))
    if peer:
        result['peers'] = {k: v for k, v in peer.items() if k != 'since'}
    # Beta 57: Macs like this one busy while this Mac finished nothing, read through its own
    # request in flight (STUCK_PROBE_SILENCE); for the test request through a stuck request only.
    result['peersBusyThrough'] = peers_busy(
        peer_stall(peers, model, now, tested, usual_share(usual, model), through=True)
    )
    steady = bool(not own and active >= MIN_ACTIVE_MINUTES and rate >= MIN_JOBS_PER_MINUTE)
    # Macs like this one are getting work: this Mac's silence isn't the network's quiet time.
    by_peers = peers_busy(peer)
    # Beta 54: Macs like this one getting finished work at all (peers_working) is demand held
    # for the restart's gates, though only 'busy' is a trigger.
    working = peers_working(peer)
    wanted = demand(network.get(model, []), now - 600, now)
    by_session = bool(own and wanted and wanted['load'] > 0)
    verdict_ready = bool(
        isinstance(verdict, dict)
        and verdict.get('basePaid')
        and verdict.get('demandHeld')
        and not verdict.get('onBattery')  # the Mac is about to sleep: a restart can't help
        and verdict.get('model')
        and same_models(verdict['model'], model)
        and finite(verdict.get('silenceSeconds'))
        and verdict['silenceSeconds'] >= VERDICT_SILENCE_SECONDS
    )
    by_verdict = not own and verdict_ready
    # b53: the model's normal quiet (the verdict's reading, for this model only), which scales
    # the session and verdict triggers' timings (quiet_seconds); Macs like this one busy: today's.
    quiet = (
        verdict.get('quiet')
        if isinstance(verdict, dict)
        and verdict.get('model')
        and same_models(verdict['model'], model)
        else None
    )
    if by_verdict:
        by_verdict = verdict['silenceSeconds'] >= quiet_seconds(
            VERDICT_SILENCE_SECONDS, quiet, 'probe', by_peers
        )
    if by_verdict and not steady and not by_peers:
        # A job was due at this Mac's own share of the demand (Review B1); without that
        # history, the model's demand per warm Mac must clear the restart's bar.
        due = due_jobs(minutes, network.get(model, []), model, last, now)
        result['verdictDueJobs'] = None if due is None else round(due, 2)
        if due is None:
            pressure = demand(network.get(model, []), now - 180, now)
            by_verdict = bool(pressure and pressure['pressure'] >= RESTART_MIN_PRESSURE)
        else:
            by_verdict = due >= VERDICT_EXPECTED_JOBS
    # b53 add-on: a class drought (class_drought, drought_demand): Macs like this one loaded on
    # the model and idle too while its demand is high. It owns the episode: no test request or
    # restart can help, so the escape comes first.
    drought = None
    if not by_peers:
        drought = class_drought(
            peers,
            model,
            now,
            [a['at'] for a in attempts if a.get('step') == 'probe' and a['at'] >= last]
            + [t for t in own_tests or () if finite(t) and t >= last - PROBE_LAG_SECONDS],
            (quiet or {}).get('peersLoadedP10'),
        )
        if drought:
            dheld, _, drecent = demand_held(network.get(model, []), last, now)
            if not drought_demand(dheld, drecent['pressure'] if drecent else None):
                drought = None
    if drought:
        result['drought'] = drought
    if not steady and not by_peers and not by_session and not by_verdict and not drought:
        result.update(
            status='quiet',
            reason='Work before this idle spell was not steady enough to call it a stall.',
        )
        return result
    trigger = (
        'drought'
        if drought
        else 'own'
        if steady
        else 'peers'
        if by_peers
        else 'session'
        if by_session
        else 'verdict'
    )
    result['trigger'] = trigger
    if (
        trigger != 'verdict'
        and isinstance(verdict, dict)
        and verdict.get('code') in VERDICT_ASIDE_CODES
    ):
        # Logging only: another trigger owns this episode; record what the verdict said.
        result.update(verdictAside=verdict['code'], verdictAsideArmed=verdict_ready)
    required = {
        'own': SILENCE_SECONDS,
        'peers': PEER_SILENCE_SECONDS,
        'session': SESSION_SILENCE_SECONDS,
        'verdict': VERDICT_SILENCE_SECONDS,
        'drought': DROUGHT_SECONDS,
    }[trigger]
    if trigger in QUIET_SCALED_TRIGGERS:
        required = quiet_seconds(required, quiet, 'probe', by_peers)
    result['requiredSeconds'] = required
    if silence < required:
        return result
    # A session trigger counts loaded silence, not clock time since the session began:
    # a model unloaded for hours (Autopilot, a manual pick) must not age the episode out.
    if (silence if trigger == 'session' else now - last) > EPISODE_LIMIT_SECONDS:
        result.update(
            status='quiet', reason='Work stopped hours ago; ordinary idle handling applies.'
        )
        return result
    # Three states (demand_held): missing readings never count as a demand collapse.
    held, base, recent = demand_held(network.get(model, []), last, now)
    if own:
        held = None  # the session trigger already requires demand; a dip is no reason to escape
    result.update(status='stalled', demandHeld=held, baselineDemand=base, recentDemand=recent)
    episode = sorted((a for a in attempts if a['at'] >= last), key=lambda a: a['at'])
    taken = [a['step'] for a in episode]
    latest = episode[-1] if episode else None
    result['taken'] = taken
    # A trial or manual switch owns its own no-traffic handling. Only switches
    # this episode asked for (restart, escape) keep the episode going.
    handover = min(
        (a['at'] for a in episode if a['step'] in ('restart', 'escape')), default=math.inf
    )
    if any(last <= t < handover - HANDOVER_MARGIN_SECONDS for t in switches):
        result.update(
            status='switching',
            reason='BloomGauge switched models after work stopped; that run handles its own idle time.',
        )
        return result
    if 'hold' in taken:
        result.update(
            reason='BloomGauge stopped trying for this stall; waiting for work to resume.'
        )
        return result
    # The restart you asked for counts neither in the day's cap nor in the spacing; another
    # model's restart before this session's switch counts in the cap only (beta 54). Nor does a
    # serving-verification restart (hotfix, Oct 8: 'verify', verify_due's own limits).
    day = [
        a
        for a in attempts
        if a.get('step') == 'restart'
        and not a.get('user')
        and not a.get('verify')
        and now - 86400 < a['at'] <= now
    ]
    spaced = [
        a
        for a in day
        if not (
            a.get('model')
            and not same_models(a['model'], model)
            and finite(session_start)
            and a['at'] < session_start
        )
    ]
    cap_left = len(day) < RESTARTS_PER_DAY
    spacing_at = max((a['at'] for a in spaced), default=-math.inf) + RESTART_SPACING_SECONDS
    restart_allowed = cap_left and now >= spacing_at
    probes_here = [a['at'] for a in episode if a['step'] == 'probe']
    last_probe = max(probes_here, default=None)
    result['lastProbeAt'] = last_probe
    # Waiting rather than stopping (beta 54): only the spacing holds this episode's one restart,
    # and Macs like this one are getting work (or will show it within minutes).
    wait_spacing = bool(
        cap_left
        and not restart_allowed
        and (working or peers_pending(peer))
        and not any(s in taken for s in ('restart', 'unstarted', 'escape'))
        and probe_available
        and trigger != 'drought'
        # A probe-only trigger (the verdict's soak) never waits for a restart nor repeats.
        and not (trigger == 'verdict' and VERDICT_PROBE_ONLY)
    )
    # The restart's own silence point (the quiet-scaled timing below), computed once here so the
    # time shown while waiting is never earlier than the real restart.
    restart_need = {
        'own': RESTART_SILENCE_SECONDS,
        'peers': PEER_RESTART_SILENCE_SECONDS,
        'session': SESSION_RESTART_SILENCE_SECONDS,
        'verdict': VERDICT_RESTART_SILENCE_SECONDS,
        'drought': DROUGHT_SECONDS,
    }[trigger]
    if trigger in QUIET_SCALED_TRIGGERS:
        restart_need = quiet_seconds(restart_need, quiet, 'restart', by_peers)
    restart_at = max(spacing_at, now + max(0, restart_need - silence))
    if wait_spacing and latest and latest['step'] == 'probe':
        result.update(
            waiting='restart',
            restartAt=restart_at,
            nextProbeAt=max(last_probe + NUDGE_REPEAT_SECONDS, latest['at'] + STEP_WAIT_SECONDS['probe']),
        )
    # Each step gets time to work. A restart or switch waits from the moment
    # the new session started, so loading time is not counted as silence.
    if latest:
        started = (
            max(latest['at'], session_start or 0)
            if latest['step'] in ('restart', 'escape')
            else latest['at']
        )
        wait = STEP_WAIT_SECONDS[latest['step']]
        if latest['step'] == 'escape' and not any(t >= latest['at'] for t in switches):
            wait = ESCAPE_UNMOVED_SECONDS
        if now - started < wait:
            result.update(
                reason=PEER_NOTE + ' ' + restart_words(restart_at)
                if result['waiting'] == 'restart'
                else 'Waiting to see whether work resumes after the ' + latest['step'] + '.'
            )
            return result
    # Peers on this model still getting work overrule a fall in its demand readings: demand
    # for Macs like this one held.
    if trigger == 'drought' and 'escape' not in taken:
        # Allowed while VERDICT_PROBE_ONLY: an escape sends no command of its own (the Manager
        # or the optimizer decides the move; stall_control gives a notice where neither may).
        step, reason = (
            'escape',
            drought_text(model, drought)
            + ' A test request or a restart can’t help; trying another model now.',
        )
    elif held is False and not working and 'escape' not in taken:
        step, reason = (
            'escape',
            "Work stopped and this model's network demand fell as well. Moving on without waiting for the usual idle time.",
        )
    elif (
        'probe' not in taken
        and 'restart' not in taken
        and 'unstarted' not in taken
        and 'escape' not in taken
        and probe_available
    ):
        step, reason = (
            'probe',
            peer_sentence(peer, silence) + ' Sending a test request to nudge routing.'
            if by_peers
            else SESSION_NOTE + ' Sending a test request to nudge routing.'
            if trigger == 'session'
            else QUIET_PROBE_NOTE
            if trigger == 'verdict' and (quiet or {}).get('normal') is True
            else VERDICT_NOTE + ' Sending a test request to nudge routing.'
            if trigger == 'verdict'
            else 'Work stopped abruptly while network demand held. Sending a test request to nudge routing.',
        )
    elif (
        'restart' not in taken
        and 'unstarted' not in taken
        and 'escape' not in taken
        and restart_allowed
    ):
        step, reason = (
            'restart',
            peer_sentence(peer, silence)
            + ' Restarting the provider on the same model for a fresh session.'
            if by_peers
            else 'Still no work while network demand held. Restarting the provider on the same model for a fresh session.',
        )
    elif wait_spacing:
        step, reason = 'wait', ''  # beta 54: below, once the restart's silence is known
    elif 'escape' not in taken:
        step, reason = (
            'escape',
            'Still no work after '
            + (steps_text(taken) if taken else 'waiting')
            + '. Letting the Manager try another model now.',
        )
    else:
        # The escape only lets the optimizer move; say whether it actually did.
        escaped = max((a['at'] for a in attempts if a.get('step') == 'escape'), default=None)
        moved = escaped is not None and any(t >= escaped for t in switches)
        step, reason = (
            'hold',
            (
                'No work after a test request, a restart and '
                + ('a switch to another model' if moved else 'a chance to switch models')
                + '. BloomGauge has stopped trying; '
                'ask in Darkbloom’s Slack about a routing or verification problem.'
                if 'restart' in taken
                else 'No work after '
                + steps_text(taken)
                + '. BloomGauge has stopped trying; check Darkbloom for a routing problem.'
            ),
        )
    restart_silence = {
        'own': RESTART_SILENCE_SECONDS,
        'peers': PEER_RESTART_SILENCE_SECONDS,
        'session': SESSION_RESTART_SILENCE_SECONDS,
        'verdict': VERDICT_RESTART_SILENCE_SECONDS,
        'drought': DROUGHT_SECONDS,
    }[trigger]
    if trigger in QUIET_SCALED_TRIGGERS:
        restart_silence = quiet_seconds(restart_silence, quiet, 'restart', by_peers)
        if restart_silence > {'session': SESSION_RESTART_SILENCE_SECONDS,
                              'verdict': VERDICT_RESTART_SILENCE_SECONDS}[trigger]:
            result['quietScaled'] = {'restartSeconds': restart_silence,
                                     'source': (quiet or {}).get('source')}  # fmt: skip
    if step == 'restart' and silence < restart_silence:
        result.update(
            restartAt=now + restart_silence - silence,
            reason='Waiting for %d minutes of silence before restarting.' % (restart_silence // 60),
        )
        return result
    if step == 'wait':
        # Beta 54: only the spacing holds the restart while Macs like this one get work. A test
        # request at most once per NUDGE_REPEAT_SECONDS meanwhile, then the restart when due.
        due = now if last_probe is None else last_probe + NUDGE_REPEAT_SECONDS
        words = restart_words(restart_at)
        if now >= due:
            result.update(
                step='probe',
                status='stalled',
                waiting='restart',
                restartAt=restart_at,
                nextProbeAt=now + NUDGE_REPEAT_SECONDS,
                reason=PEER_NOTE + ' ' + REPEAT_PROBE_WORDS + ' ' + words,
            )
        else:
            result.update(
                waiting='restart', restartAt=restart_at, nextProbeAt=due, reason=PEER_NOTE + ' ' + words
            )
        return result
    low = demand_low(recent)
    if (
        step == 'restart'
        and low
        and not working
        and peers_pending(peer)
        and silence < restart_silence + PEER_SILENCE_SECONDS
    ):
        # Beta 54 (Oct 4 14:41, 19:43): Macs like this one are getting work, but this Mac's run of
        # public-counter windows is still too short to say so (a new session, the windows after
        # an outage). The reading that lifts the gate is minutes away: wait for it, not the hold
        # (at most PEER_SILENCE_SECONDS past the restart's own point: windows that keep breaking
        # never hold the ladder open).
        result.update(
            waiting='peers',
            reason=PEER_NOTE + ' BloomGauge checks for a few more minutes before restarting Darkbloom.',
        )
        return result
    if step == 'restart' and low and working:
        # Macs like this one getting work right now is demand for this hardware, measured
        # directly; the model's pressure per warm provider is an average over all of them. So the
        # pressure gate doesn't skip this restart (B22, Sep 30 00:24: 5 similar Macs at a median
        # of 336 requests an hour, gemma at 0.28, and the restart was skipped for the hold). The
        # restart budget, the daily cap and the spacing still apply (restart_allowed).
        reason += (
            ' Load for this model is low (%.2f requests per warm provider), but Macs like yours are serving.'
            % recent['pressure']
            if recent
            else ' There are no fresh load readings for this model, but Macs like yours are serving.'
        )
        if not by_peers:
            reason = reason.replace('are serving.', 'are getting work.')
    elif step == 'restart' and low:
        # The gate skips the restart, not the ladder: the escape (then hold) still follows.
        step, reason = (
            'escape',
            (
                'Not restarting: load for this model is low (%.2f requests per warm provider), so a restart does no better than waiting.'
                % recent['pressure']
                if recent
                else 'Not restarting: there are no fresh load readings for this model.'
            )
            + ' Still no work after '
            + (steps_text(taken) if taken else 'waiting')
            + '. Letting the Manager try another model now.',
        )
    if by_peers and not reason.startswith(PEER_NOTE):
        reason = PEER_NOTE + ' ' + reason
    if trigger == 'verdict' and VERDICT_PROBE_ONLY and step != 'probe':
        # The soak: the verdict trigger sends test requests only. What it would do now is
        # recorded (stall_control: a 'stall-shadow' event) and nothing more happens.
        result.update(
            shadow=step,
            reason='%s%s %s' % (SHADOW_NOTE, shadow_text(step), reason),
        )
        return result
    result.update(step=step, reason=reason)
    return result
