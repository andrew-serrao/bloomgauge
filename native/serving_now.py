"""Serving now: Darkbloom is working on a request, so BloomGauge doesn't restart or switch it.

Why (Oct 2). Darkbloom credits a request only when it finishes, and its own counters
(stats.requests_served, stats.tokens_generated) move only then too (ProviderLoop+
InferenceHandler.swift incrementRequestsServed / addTokensGenerated, 0.9.9 through 0.9.17). A
long request therefore looks like silence: an M6 32 GB on 0.9.14 was 13.7K of 33.2K tokens into
one request when the stall ladder's local test request failed (the engine was busy) and, ten
minutes later, the ladder restarted Darkbloom on the same model, killing the paid request. benb's
dedicated Mac showed $0 for ~20 minutes of one request the same way.

The signal. daemon-state.json's `inference_active` (rewritten every ~2 s; the collector already
reads it): Darkbloom's engines hold at least one active request, prefill or decode
(ProviderLoop+Capacity.swift `state.inferenceActive = totalActive > 0`). It is a required field
of daemon-state schema 1, written the same way by 0.9.9 through 0.9.17. Without that field
(a daemon-state that doesn't say), Darkbloom's own process (daemon-state `pid`; it runs its
models in-process) keeping the GPU busy stands in for it; another app on the GPU never counts.

Progress. A held connection is not enough: the hold needs signs that work is moving, and ends
NO_PROGRESS_SECONDS after the last one, so a hung engine still gets its restart. Signs: the
request starting (unless BloomGauge's own test or warm-up request is what runs), Darkbloom's own
process using the GPU (PROGRESS_GPU_PERCENT of GPU time or more, from the telemetry helper's
per-process GPU time; never while our own request runs), or its counters rising (another
request finished meanwhile). A failed test request is no sign either way. However much progress
it shows, one request holds nothing after MAX_REQUEST_SECONDS (an engine that hangs while
spinning the GPU, or a flag stuck true), logged once as CAP_CODE. The tick's daemon-state must
be fresh (provider_reporting.state_fresh), and a Darkbloom whose process is gone holds nothing
(the collector's session probe then reads it as offline, and the tracker sees no request).

What holds (hold): every automatic restart, restore and repair while a request runs
(Optimizer.guardian_check's 'recovery' kind, and the stall ladder's steps); a voluntary move (a
Manager or optimizer switch, an excursion, a pair return) once no request has finished for
VOLUNTARY_LONG_SECONDS, so a busy Mac's stream of short requests, which a switch's drain lets
finish, still moves as before. Your own Stop, start or model pick is never held, nor the
restart you ask for in Why not earning? (BK Guardian and BK Main, Oct 2).

Leaving Qwen (Oct 24). A Qwen 3.5 9B request can run 15 to 25 minutes for a few cents, and one
that began beside short requests never looks old (track() restarts the clock whenever any request
finishes while admission is open), so the rules above let a Manager switch start, and its drain
sat behind that request with admission shut. A demand move that leaves a Qwen model while a
request runs on it therefore waits first (quiet_wait), whatever the request's age: until Darkbloom
has been seen idle since the wait began (the requests it began for are done, whatever arrives
after). After QUIET_WAIT_SECONDS it keeps skipping the move, asked again every tick, while a
request still runs, and goes anyway once the wait has lasted QUIET_GIVE_UP_SECONDS (Andrew, Oct 24:
"B with a cap"), as it did before. Darkbloom keeps taking work meanwhile.
"""

import logging
import math
import threading
import time

import bloom_events
from model_combinations import members
from provider_reporting import admission_closed, admission_failed, state_fresh

log = logging.getLogger('bloom.serving_now')

# The hold ends this long after the last sign of progress. A 33K-token request on a 27B model at
# 15-25 tokens a second runs 25-35 minutes, all of it progress; a hung engine shows none.
NO_PROGRESS_SECONDS = 45 * 60
# ...and in any case this long after the request began (or the last one finished), whatever the
# GPU says: an engine that hangs while spinning the GPU, or an inference_active stuck true,
# must not hold the ladder for ever. The longest legitimate request seen is ~35 min (33K tokens
# at 15 tokens a second, ~37 min); 90 min leaves it 2.5x. Darkbloom itself sets no overall
# limit on a streamed request (its coordinator restarts a 600 s timer on every chunk). A Mac
# that keeps finishing requests is unaffected: each finish starts the clock again.
MAX_REQUEST_SECONDS = 90 * 60
# Darkbloom's own process at this share of GPU time or more: its work is moving.
PROGRESS_GPU_PERCENT = 5.0
# A voluntary move waits only for a long request: in flight with no request finished this long.
VOLUNTARY_LONG_SECONDS = 2 * 60
# A live `darkbloom switch` (live_switch_wait) starts only when Darkbloom is idle or the request
# in flight is this young (no request finished for this long): its drain then ends in seconds.
LIVE_SWITCH_YOUNG_SECONDS = 30
# ...but not for ever (Nov 4, Andrew's M5 Pro: GPT-OSS 20B always had a request in flight, so the
# Manager's switch to Gemma waited behind it from 3:41 PM on). A live switch held by
# live_switch_wait waits at most this long from its first hold, the cap a move off Qwen has
# (QUIET_GIVE_UP_SECONDS), then goes: `darkbloom switch` drains, so the requests in flight finish
# and are paid; only new ones wait for the drain (its own timeout and repair are the Manager's).
LIVE_SWITCH_GIVE_UP_SECONDS = 30 * 60
# A held switch nobody asked about for this long went or was called off: the next hold starts
# afresh. A deferred move retries after 1, 2, 4, 8 and then every 15 minutes.
LIVE_SWITCH_GAP_SECONDS = 20 * 60
# A demand move that leaves one of these models (matched on the lower-case model name) waits for the
# request in flight on it, of any age (quiet_wait). Qwen 3.5 9B's long requests run 15 to 25
# minutes (the longest paid one seen ~20), and Darkbloom takes new work meanwhile, which a drain
# behind the request does not (Oct 24: two live switches in one day timed out behind one).
QUIET_MODELS = ('qwen',)
# The first stretch of that hold is a wait for the request...
QUIET_WAIT_SECONDS = 10 * 60
# ...and after it each ask skips the move while a request still runs, up to this long in all from
# the first ask: the one cap on the hold. The move then goes anyway, as it did before, and the
# retries of it (a deferred live switch asks again after 1, 2, 4, 8 and then every 15 minutes)
# don't wait again: a hold that ended here is kept this long between asks. A Qwen that is never
# idle must not keep the Mac on it for hours.
QUIET_GIVE_UP_SECONDS = 30 * 60
# Any other hold that nobody asked about for this long was dropped (the move went or was called
# off): the next one starts afresh. The optimizer asks every 15 seconds.
QUIET_GAP_SECONDS = 2 * 60
# Proxy (no inference_active field): Darkbloom's process at this share of GPU time or more...
PROXY_GPU_PERCENT = 50.0
# ...for this long, with dips shorter than PROXY_GAP_SECONDS.
PROXY_MIN_SECONDS = 60
PROXY_GAP_SECONDS = 10
# A per-process GPU reading this old is no reading.
GPU_FRESH_SECONDS = 15
# latest(): the collector's last observation counts this long (it observes every second; a
# heavily loaded Mac can lag).
LATEST_SECONDS = 120
HOLD_CODE = 'busy'
CAP_CODE = 'busy-cap'  # logged once when MAX_REQUEST_SECONDS releases a hold
SKIP_CODE = 'busy-skip'  # a move off Qwen skipped after QUIET_WAIT_SECONDS: a request still runs
GIVE_UP_CODE = 'busy-give-up'  # logged once when QUIET_GIVE_UP_SECONDS lets that move go
QUIET_WAIT, QUIET_SKIP = 'wait', 'skip'  # where quiet_hold() has a move that leaves Qwen
FORCE_CODE = 'force-restart'  # logged when a person's Force restart goes (force_ok)
# Beta 57 (Oct 7): a held request that has shown no progress this long, with a fresh GPU reading
# of Darkbloom's process under PROGRESS_GPU_PERCENT saying so, may look stuck: the stall ladder
# may then send its test request (stuck(), stall_control.stuck_probe), never its restart. A
# request with GPU or counter progress is never "stuck" (Oct 7 15:58-16:09 on Andrew's Mac: one
# legitimate 32,768-token gemma request, busy every second, paid when it finished; Darkbloom
# sends a Mac nothing else meanwhile, so a test request then is pointless). Without a GPU
# reading progress can't be told, so nothing is stuck; the GPU proxy (no inference_active) needs
# the GPU busy, so it never is either. The daemon's busy seconds (opt_ready_minutes.busy) are
# inference_active itself, full for a hung engine too, so they are no separate sign.
STUCK_SECONDS = 10 * 60
# Beta 57 (Fable review, Oct 7): a counter move this soon after our own test request ended is
# that request's (the collector reads every ~15 s), never progress of the request in flight.
OWN_GRACE_SECONDS = 30


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def duration_text(seconds):
    """'18 min', '1 h 5 min', '2 h' (whole minutes so far, never rounded up)."""
    m = max(0, int(seconds // 60))
    if m < 60:
        return '%d min' % m
    h, rest = divmod(m, 60)
    return '%d h %d min' % (h, rest) if rest else '%d h' % h


def darkbloom_gpu(raw, gpu_by_pid):
    """Darkbloom's own process share of GPU time (daemon-state `pid`), or None. Another app
    using the GPU never counts."""
    pid = raw.get('pid') if isinstance(raw, dict) else None
    if type(pid) is not int or pid <= 0 or not isinstance(gpu_by_pid, dict):
        return None
    share = gpu_by_pid.get(pid)
    return share if finite(share) and share >= 0 else None


def admission_shut(raw):
    """Darkbloom's drain or model switch is waiting out its requests (daemon-state lifecycle or
    model_switch draining) or gave up (timedOut): it starts no new request."""
    for key in ('lifecycle', 'model_switch'):
        value = raw.get(key) if isinstance(raw, dict) else None
        outcome = value.get('outcome') if isinstance(value, dict) else None
        if isinstance(outcome, str) and outcome.lower() in ('draining', 'timedout'):
            return True
    return False


def counters(raw):
    stats = raw.get('stats') if isinstance(raw.get('stats'), dict) else {}
    values = tuple(stats.get(k) for k in ('requests_served', 'tokens_generated'))
    return values if all(finite(v) for v in values) else None


def admission_word(raw, now):
    """open, draining (a drain or switch waits out its requests), closed (it gave up) or unknown
    (daemon-state is not fresh): the event log's word for Darkbloom's admission."""
    if not state_fresh(raw, now):
        return 'unknown'
    if admission_closed(raw):
        return 'closed'
    return 'draining' if admission_shut(raw) else 'open'


def busiest(raw):
    """(model, running, waiting) of the model with the most requests running in daemon-state
    capacity.model_activity, else (current_model, None, None)."""
    capacity = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
    activity = capacity.get('model_activity')
    best = None
    for entry in activity if isinstance(activity, list) else ():
        if not isinstance(entry, dict) or not isinstance(entry.get('model'), str):
            continue
        running, waiting = entry.get('running'), entry.get('waiting')
        if finite(running) and running > 0 and (best is None or running > best[1]):
            best = (entry['model'], running, waiting if finite(waiting) else None)
    return best or (raw.get('current_model'), None, None)


def note_service(raw, now):
    """service.state when Darkbloom's admission or its model changes (once per tick)."""
    try:
        admission = admission_word(raw, now)
        model = raw.get('current_model') if admission != 'unknown' else None
        bloom_events.emit_changed('service', 'service.state', admission=admission, model=model)
    except Exception:
        pass


def note_watch(tracker, raw, spell, now):
    """request.watch (every five minutes) for the request in flight, from this tick's reading."""
    try:
        model, running, waiting = busiest(raw)
        since, gpu = spell.get('since'), spell.get('gpu')
        served, start = counters(raw), getattr(tracker, 'served_at_start', None)
        bloom_events.emit_throttled(
            'watch',
            300,
            'request.watch',
            model=model,
            running=running,
            waiting=waiting,
            oldest=max(0, now - since) if finite(since) else None,
            gpu=gpu if finite(gpu) else None,
            finished=served[0] - start if served is not None and finite(start) else None,
            admission=admission_word(raw, now),
        )
    except Exception:
        pass


class ServingNow:
    """One per collector: observe() every collector tick; latest() for the restart guards."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset(None)
        self.spell_at = None
        self.watch_from = None  # the start of the unbroken run of readings up to spell_at
        self.saved = None  # a spell kept across an app restart (restore), used once

    def reset(self, session):
        self.session = session  # (pid, started_at)
        self.since = None  # in flight since (or since the last request finished meanwhile)
        self.progress_at = None  # the last sign of progress in this spell
        self.counters = None  # (requests_served, tokens_generated) at the last reading
        self.busy_since = self.busy_at = None  # the proxy: Darkbloom's process busy on the GPU
        self.gpu_at = None  # the last fresh GPU reading of Darkbloom's process
        self.spell = None
        self.own_at = None  # the last reading while BloomGauge's own request was in flight
        self.idle_at = None  # the last reading in which Darkbloom itself said nothing is in flight
        self.hold = None  # the hold quiet_hold() keeps for a move that leaves Qwen
        self.live_hold = None  # the hold live_switch_wait keeps: {'target', 'began', 'last'}
        self.served_at_start = None  # requests_served when this spell began (the event log's count)

    def observe(self, raw, gpu_by_pid, now, own=False, own_ended_at=None):
        """The request spell now ({'basis', 'since', 'progressAt', 'gpu'}) or None.

        raw: daemon-state.json as read this tick ({} when Darkbloom isn't online); gpu_by_pid: a
        fresh telemetry reading's share of GPU time per process ({pid: percent or None}, None
        without one); own: BloomGauge's own test or warm-up request is in flight, which is never
        a sign of progress."""
        raw = raw if isinstance(raw, dict) else {}
        gpu = darkbloom_gpu(raw, gpu_by_pid)
        with self.lock:
            session = (raw.get('pid'), raw.get('started_at'))
            if session != self.session:
                self.reset(session)
            if finite(own_ended_at) and (self.own_at is None or own_ended_at > self.own_at):
                self.own_at = own_ended_at  # only its counter move is discounted, nothing else
            if self.spell_at is None or not 0 <= now - self.spell_at <= LATEST_SECONDS:
                self.watch_from = now  # the first reading, or a break (asleep, paused, just started)
            self.spell, self.spell_at = self.track(raw, gpu, now, own), now
            return dict(self.spell) if self.spell else None

    def track(self, raw, gpu, now, own):
        if gpu is not None:
            self.gpu_at = now
            if gpu >= PROXY_GPU_PERCENT:
                if self.busy_at is None or now - self.busy_at > PROXY_GAP_SECONDS:
                    self.busy_since = now
                self.busy_at = now
        online = state_fresh(raw, now)
        flag = raw.get('inference_active') if online else None
        seen = counters(raw) if online else None
        moved = seen is not None and self.counters is not None and seen != self.counters
        self.counters = seen
        if own:
            self.own_at = now
        elif moved and self.own_at is not None and 0 <= now - self.own_at <= OWN_GRACE_SECONDS:
            own = True  # our own request's counter move can land a reading after it ends
        if isinstance(flag, bool):
            basis = 'exact'
            active = flag
        else:
            basis = 'proxy'
            active = (
                online
                and self.busy_since is not None
                and now - self.busy_at <= PROXY_GAP_SECONDS
                and now - self.busy_since >= PROXY_MIN_SECONDS
            )
        if not active:
            if basis == 'exact':
                self.idle_at = now  # Darkbloom's own flag, fresh: nothing is in flight
            self.since = self.progress_at = self.served_at_start = None
            return None
        if self.since is None:
            self.since = now
            self.served_at_start = seen[0] if seen is not None else None
            self.progress_at = None if own else now  # BloomGauge's own request isn't progress
            kept, self.saved = self.saved, None
            if (
                kept
                and basis == 'exact'
                and not own
                and seen is not None
                and kept['session'] == self.session
                and kept['counters'] == seen
                and kept['since'] <= now
            ):
                # The app restarted (an install, a quit) while this request ran: the same Darkbloom
                # session, no request has finished since (the counters are the same), so it is the
                # same request. Its clock goes on (Oct 21: an install hid Force restart 12 minutes).
                self.since = kept['since']
        elif moved and not own:
            # A request finished while work goes on; never our own test request (beta 57: a
            # served stuck probe renewed the hold and the restart never came).
            self.progress_at = now
            # Not while a drain or switch holds Darkbloom's admission shut (Oct 21: paid jobs
            # finishing beside one looping request kept restarting this clock, so May be stuck
            # and the auto restart never came). Nothing new starts then, so what still runs is
            # no younger than the clock, and a request that finishes is an older one.
            if not admission_shut(raw):
                self.since = now
        if gpu is not None and gpu >= PROGRESS_GPU_PERCENT and not own:
            self.progress_at = now  # never our own test or warm-up request's GPU work
        return {
            'basis': basis,
            'since': self.since,
            'progressAt': self.progress_at,
            'gpu': round(gpu, 1) if gpu is not None else None,
        }

    def export(self):
        """What restore() needs to keep this spell across an app restart, or None: the exact spell's
        start, Darkbloom's session and its counters. Saved by the collector (state 'servingSpell')."""
        with self.lock:
            if self.spell is None or self.spell.get('basis') != 'exact' or self.since is None:
                return None
            if self.counters is None or self.session is None:
                return None
            return {
                'session': list(self.session),
                'since': self.since,
                'counters': list(self.counters),
            }

    def restore(self, saved):
        """The spell kept by export() before the app last quit; used by the first reading that finds
        the same Darkbloom session with the same counters (nothing finished in between)."""
        try:
            session = tuple(saved['session'])
            counters_ = tuple(saved['counters'])
            since = float(saved['since'])
        except (KeyError, TypeError, ValueError):
            return
        if len(session) != 2 or len(counters_) != 2 or not math.isfinite(since):
            return
        with self.lock:
            self.saved = {'session': session, 'counters': counters_, 'since': since}

    def latest(self, now):
        """The request spell as the collector last saw it, or None when there is none or the
        reading isn't current."""
        with self.lock:
            at = self.spell_at
            if self.spell is None or at is None or not -5 <= now - at <= LATEST_SECONDS:
                return None
            return dict(self.spell)

    def watched_since(self, now):
        """When the readings up to now began without a break (one gap of more than LATEST_SECONDS,
        the Mac asleep or the app paused or just started, starts the run again), or None when the
        last reading isn't current (as latest()). What a spell's clock can't tell: it keeps
        counting through a sleep, when nothing could finish."""
        with self.lock:
            at = self.spell_at
            if self.watch_from is None or at is None or not -5 <= now - at <= LATEST_SECONDS:
                return None
            return self.watch_from

    def quiet_hold(self, now, busy):
        """(stage, gave_up) for a move that leaves Qwen (quiet_wait), asked every tick it is ready
        to go: QUIET_WAIT for the first QUIET_WAIT_SECONDS from the first ask made while `busy` (a
        request is in flight), QUIET_SKIP after that (the move is skipped, asked again next tick),
        None once it goes. It goes when Darkbloom has been seen idle since the first ask
        (`idle_at`: the requests it began for are done, so what arrives after is not waited for), a
        reading finds nothing in flight, or QUIET_GIVE_UP_SECONDS have passed since the first ask;
        `gave_up` is True on the one ask that finds them used up. Once over it stays over. A hold
        nobody asked about for QUIET_GAP_SECONDS was dropped (the move went, or was called off):
        the next starts afresh. One that ended at its cap is kept for QUIET_GIVE_UP_SECONDS, the
        tries of a deferred switch coming up to 15 minutes apart, unless Darkbloom was seen idle
        since it began."""
        with self.lock:
            hold = self.hold
            if hold is not None and self.quiet_dropped(hold, now):
                hold = self.hold = None
            if hold is None:
                if not busy:
                    return None, False
                hold = self.hold = {'began': now, 'last': now, 'over': None}
            hold['last'] = now
            gave_up = False
            if hold['over'] is None:
                if not busy or (self.idle_at is not None and self.idle_at > hold['began']):
                    hold['over'] = 'idle'
                elif now - hold['began'] >= QUIET_GIVE_UP_SECONDS:
                    hold['over'] = 'cap'
                    gave_up = True
            if hold['over'] is not None:
                return None, gave_up
            return (QUIET_WAIT if now - hold['began'] < QUIET_WAIT_SECONDS else QUIET_SKIP), False

    def live_wait_began(self, target, now):
        """When the live switch to `target` was first held (live_switch_wait asks on each try): a new
        hold for another target, or once nobody asked for LIVE_SWITCH_GAP_SECONDS."""
        with self.lock:
            hold = self.live_hold
            if (
                hold is None
                or hold['target'] != target
                or not 0 <= now - hold['last'] <= LIVE_SWITCH_GAP_SECONDS
            ):
                hold = self.live_hold = {'target': target, 'began': now, 'last': now}
            hold['last'] = now
            return hold['began']

    def live_wait_end(self):
        """The live switch goes (or was not held): a later one waits afresh."""
        with self.lock:
            self.live_hold = None

    def quiet_dropped(self, hold, now):
        """True when a later ask is a new move, not another try at the hold's (caller holds the
        lock): nobody asked for QUIET_GAP_SECONDS, or the clock went back. A hold that ended at its
        cap is kept for QUIET_GIVE_UP_SECONDS instead, as the Manager tries a deferred switch again
        after 1, 2, 4, 8 and then every 15 minutes (manager.switch_deferred), and each try must go
        at once; it is dropped when Darkbloom was seen idle since it began, the requests it was for
        being done."""
        gap = now - hold['last']
        if hold['over'] != 'cap':
            return not 0 <= gap <= QUIET_GAP_SECONDS
        idle = self.idle_at is not None and self.idle_at > hold['began']
        return idle or not 0 <= gap <= QUIET_GIVE_UP_SECONDS

    def quiet_end(self):
        """The move went (quiet_release). A later try at it (a deferred switch retries in a minute
        or more) waits afresh, for the request that is running then; unless the hold ended at its
        cap: those tries go at once (quiet_dropped), as the QUIET_GIVE_UP_SECONDS are used up (a
        Qwen that is never idle must not keep the Mac for hours across the retries)."""
        with self.lock:
            if self.hold is not None and self.hold['over'] != 'cap':
                self.hold = None


def check(raw, spell, now, voluntary=False):
    """(spell, HOLD_CODE) when the request in flight holds an automatic action now, (spell,
    CAP_CODE) when only MAX_REQUEST_SECONDS let it go, else (None, None). It holds while this
    reading of daemon-state (fresh: provider_reporting.state_fresh) agrees a request is in
    flight, it showed progress within NO_PROGRESS_SECONDS, and for a voluntary move no request
    has finished for VOLUNTARY_LONG_SECONDS."""
    if not isinstance(spell, dict) or not isinstance(raw, dict):
        return None, None
    since, progress = spell.get('since'), spell.get('progressAt')
    if not finite(since) or not finite(progress) or now - progress >= NO_PROGRESS_SECONDS:
        return None, None
    if not state_fresh(raw, now):
        return None, None
    flag = raw.get('inference_active')
    if spell.get('basis') == 'exact' and flag is not True:
        return None, None
    if spell.get('basis') == 'proxy' and isinstance(flag, bool):
        return None, None  # Darkbloom says outright whether it works
    if spell.get('basis') not in ('exact', 'proxy'):
        return None, None
    if voluntary and now - since < VOLUNTARY_LONG_SECONDS:
        return None, None
    if now - since >= MAX_REQUEST_SECONDS:
        return spell, CAP_CODE
    return spell, HOLD_CODE


def reading(raw, spell, now):
    """check()'s codes for a repair ('hold') and a voluntary move ('voluntary'), with the spell's
    since and basis: what G11 (guardian_shadow) logs and its plan holds on (gate.busy), so the
    shadow reads a long request exactly as live's guards do. Codes and times only."""
    _, hold = check(raw, spell, now)
    _, voluntary = check(raw, spell, now, voluntary=True)
    spell = spell if isinstance(spell, dict) else {}
    return {
        'hold': hold,
        'voluntary': voluntary,
        'since': spell.get('since') if finite(spell.get('since')) else None,
        'basis': spell.get('basis') if spell.get('basis') in ('exact', 'proxy') else None,
    }


def busy(raw, spell, now, voluntary=False):
    """The request spell when it holds an automatic action now (check), else None."""
    spell, code = check(raw, spell, now, voluntary)
    return spell if code == HOLD_CODE else None


# A Join (Autopilot) starts only when no request is in flight, or the one in flight began this
# recently (a stream of short requests drains in seconds). Same rule as the Manager's live switch.
JOIN_YOUNG_SECONDS = 30


def join_wait(o, raw=None, now=None):
    """The request spell a Join (`start --autopilot`: a drain, then minutes of checking and a
    restart) waits for now, else None: a request in flight for JOIN_YOUNG_SECONDS or more, held
    or let go by MAX_REQUEST_SECONDS alike (a long request is never cut off by a join; the
    stuck-request repair is the one that ends it). Never held without the collector's reading
    (`o.serving_now`). Oct 24: a join drained under a request that outran Darkbloom's 10-minute
    wait, and the Mac took no work for 12 minutes."""
    tracker = getattr(o, 'serving_now', None)
    if tracker is None:
        return None
    now = time.time() if now is None else now
    try:
        raw = raw if isinstance(raw, dict) and raw else getattr(o, 'raw', None)
        spell, code = check(raw, tracker.latest(now), now)
        if code in (HOLD_CODE, CAP_CODE) and now - spell['since'] >= JOIN_YOUNG_SECONDS:
            return spell
    except Exception:
        log.exception('Busy check unavailable')  # never in the way of a join
    return None


def stuck(spell, now):
    """The request spell has shown no progress for STUCK_SECONDS and a fresh GPU reading says
    Darkbloom's process is idle (under PROGRESS_GPU_PERCENT): exact basis only."""
    if not isinstance(spell, dict) or spell.get('basis') != 'exact':
        return False
    gpu, progress = spell.get('gpu'), spell.get('progressAt')
    return bool(
        finite(gpu)
        and gpu < PROGRESS_GPU_PERCENT
        and finite(progress)
        and now - progress >= STUCK_SECONDS
    )


def stuck_text(spell, now, silence, repeat=False):
    """The status line and the 'stall-probe' detail when the ladder sends its test request
    through the hold (stall_control.stuck_probe). `repeat`: the episode already had one, so its
    words carry stall_recovery's REPEAT_PROBE_WORDS (G11 excludes those)."""
    seconds = max(0, now - spell['since'])
    idle = max(0, now - spell['progressAt'])
    head = (
        'Darkbloom is working on a request (%s so far) but has shown no progress for %s, and '
        'no paid job has come in for %s while Macs like yours are busy'
        % (duration_text(seconds), duration_text(idle), duration_text(silence))
    )
    if repeat:
        return '%s. Sending another test request while waiting for the restart. %s' % (
            head, STUCK_WAITS
        )
    return '%s: sending one test request. %s' % (head, STUCK_WAITS)


STUCK_WAITS = 'BloomGauge waits for the request before restarting.'


def reason(spell, now):
    """The status-line sentence for a held action."""
    likely = ' likely' if spell.get('basis') == 'proxy' else ''
    seconds = max(0, now - spell['since'])
    so_far = ' (%s so far)' % duration_text(seconds) if seconds >= 60 else ''
    return (
        'Darkbloom is%s working on a request%s. It pays when the request finishes, so '
        'BloomGauge waits for it before restarting or switching.' % (likely, so_far)
    )


def evidence(spell, now):
    """Numbers and codes only, for the decision log (guardian_decisions)."""
    return {
        'busy': {
            'basis': spell.get('basis'),
            'seconds': int(max(0, now - spell['since'])),
            'sinceProgress': int(max(0, now - spell['progressAt'])),
            'gpu': spell.get('gpu'),
        }
    }


def hold_command(
    o, who, kind, why='', target=None, raw=None, action='restart', now=None, plain=None
):
    """Optimizer.guardian_check's first gate: why an automatic command waits for the request
    Darkbloom is working on, else None (check: a restart or repair while one runs; a voluntary
    move while a long one runs). Never your own commands: 'manual' ones (Stop, start, a pick)
    or the restart you ask for in Why not earning? (`plain` 'user', or the stall ladder's
    person_restart). Logged as a held decision (log_hold); the cap's release once. Without the
    collector's reading (`o.serving_now`), as before."""
    tracker = getattr(o, 'serving_now', None)
    if kind == 'manual' or tracker is None or plain == 'user':
        return None
    now = time.time() if now is None else now
    try:
        person = getattr(getattr(o, 'stall', None), 'person_restart', None)
        if callable(person) and person(now, target, why):
            return None
        raw = raw if isinstance(raw, dict) and raw else getattr(o, 'raw', None)
        spell, code = check(raw, tracker.latest(now), now, voluntary=kind == 'voluntary')
        if code == CAP_CODE:
            log_cap(o, who, kind, action, target, why, spell, now)
        if code != HOLD_CODE:
            return None
        text = reason(spell, now)
        log_hold(o, who, kind, action, target, why, text, spell, now)
        return text
    except Exception:
        log.exception('Busy check unavailable')  # never in the way of a repair
        return None


def live_switch_wait(o, raw, now=None, target=None, who='optimizer.switch:demand', why=''):
    """The status-line sentence while a live `darkbloom switch` to `target` should wait for the
    next try, else None: a request is in flight (check, as a repair sees it) and no request has
    finished for LIVE_SWITCH_YOUNG_SECONDS, so the switch's drain would hold admission closed
    behind it. Idle, or a request just begun or just after a finish, goes ahead. So does a switch
    held LIVE_SWITCH_GIVE_UP_SECONDS since its first hold (one 'busy-give-up' row): a Mac that is
    never idle must not keep the old model for hours. None without the collector's reading
    (`o.serving_now`), as before. Waiting is free: nothing was sent."""
    tracker = getattr(o, 'serving_now', None)
    if tracker is None:
        return None
    now = time.time() if now is None else now
    try:
        raw = raw if isinstance(raw, dict) and raw else getattr(o, 'raw', None)
        spell, code = check(raw, tracker.latest(now), now)
        if code != HOLD_CODE or now - spell['since'] < LIVE_SWITCH_YOUNG_SECONDS:
            tracker.live_wait_end()
            return None
        began = tracker.live_wait_began(target, now)
        if now - began >= LIVE_SWITCH_GIVE_UP_SECONDS:
            tracker.live_wait_end()
            text = (
                'Darkbloom was still working on a request after %s of waiting, so BloomGauge '
                'switches anyway. The request finishes first and is paid.'
                % duration_text(LIVE_SWITCH_GIVE_UP_SECONDS)
            )
            log.info('Live switch: %s', text)
            log_hold(
                o, who, 'voluntary', 'switch', target, why, text, spell, now,
                code=GIVE_UP_CODE, allowed=True,
            )
            return None
        return (
            'Darkbloom is working on a request. BloomGauge waits for it to finish before '
            'switching models without a restart, until %s at the latest.'
            % clock_text(began + LIVE_SWITCH_GIVE_UP_SECONDS)
        )
    except Exception:
        log.exception('Busy check unavailable')  # never in the way of a move
        return None


def dropped_cold(raw, target):
    """Models Darkbloom advertises but has not loaded (not in warm_models) that the pick `target`
    leaves out, sorted; [] without a target or a readable list. A request in flight then may be
    one waiting for a model this Mac can't load (Nov 7, an M4 Max 64 GB: Gemma 4 26B 8-bit next to
    Qwen 3.6 35B A3B, 54 GB for 41 GB free): nothing finishes, so a pick that drops that model is
    the repair, not something to wait behind."""
    if not isinstance(raw, dict) or not target:
        return []
    advertised = raw.get('advertised_models')
    warm = raw.get('warm_models')
    if not isinstance(advertised, list) or not isinstance(warm, list):
        return []
    kept = set(members(target))
    return sorted(
        {m for m in advertised if isinstance(m, str) and m and m not in warm and m not in kept}
    )


def manual_switch_wait(o, raw, now=None, target=None):
    """(sentence, forced_after) for your pick that goes by `darkbloom switch`: the sentence while
    the pick should wait for a quiet moment, else None; `forced_after` (seconds the request has
    run) when the wait ended only because that request outran the models' long-request line, else
    None. Same quiet moment as live_switch_wait (a request in flight and nothing finished for
    LIVE_SWITCH_YOUNG_SECONDS holds it), but not for ever: the line is long_request_seconds, what
    is out of the ordinary for the models running now (12 minutes, 18 on Qwen 3.5 9B, 24 on Qwen
    3.8 27B; a request that stuck() proves hung gets 12 on every model). An ordinary request ends
    before it, so a pick still waiting there is waiting behind one that is not, and the switch
    goes anyway: its drain, timeout repair and restore are the Manager's. Nothing waits while
    Darkbloom's admission is shut or closed (no request starts: the pick is the repair) or
    without the collector's reading (`o.serving_now`), nor when the pick `target` drops a model
    Darkbloom advertises but never loaded (dropped_cold): the request may be waiting on that load,
    and the pick goes at once with the request's age, so request_hung picks a restart if it hung.
    Waiting is free: nothing was sent."""
    tracker = getattr(o, 'serving_now', None)
    if tracker is None:
        return None, None
    now = time.time() if now is None else now
    try:
        raw = raw if isinstance(raw, dict) and raw else getattr(o, 'raw', None)
        if admission_shut(raw) or admission_closed(raw):
            return None, None
        spell, code = check(raw, tracker.latest(now), now)
        if code != HOLD_CODE or now - spell['since'] < LIVE_SWITCH_YOUNG_SECONDS:
            return None, None
        line = long_request_seconds(raw, spell, now)
        age = now - spell['since']
        if dropped_cold(raw, target):
            return None, age
        if age >= line:
            return None, age
        until = spell['since'] + line
        return (
            'Darkbloom is working on a request. BloomGauge waits for it to finish before it '
            'switches models without a restart, until %s at the latest.' % clock_text(until)
        ), None
    except Exception:
        log.exception('Busy check unavailable')  # never in the way of a pick
        return None, None


def request_hung(o, raw, now=None):
    """stuck() proves the request in flight hung (nothing finished, the graphics chip quiet): a
    live switch's 5-minute drain behind it can only time out, so a pick restarts instead. False
    without the collector's reading or on any error."""
    tracker = getattr(o, 'serving_now', None)
    if tracker is None:
        return False
    now = time.time() if now is None else now
    try:
        raw = raw if isinstance(raw, dict) and raw else getattr(o, 'raw', None)
        spell, code = check(raw, tracker.latest(now), now)
        return code == HOLD_CODE and stuck(spell, now)
    except Exception:
        log.exception('Hung check unavailable')
        return False


def clock_text(at):
    """'9:41 AM', as the Manager's status lines tell a time (manager.clock)."""
    return time.strftime('%I:%M %p', time.localtime(at)).lstrip('0')


def leaves(name, kept):
    """The move leaves the model `name` (as Darkbloom names it) and it is one of QUIET_MODELS: none
    of `kept` (the lower-case names the move keeps) is it. Names match when they are the same after
    the organisation ("org/Qwen3.5-9B"); another build of the model ("-4bit") is another model."""
    low = name.lower()
    base = low.rsplit('/', 1)[-1]
    return any(part in base for part in QUIET_MODELS) and all(
        base != k.rsplit('/', 1)[-1] for k in kept
    )


def quiet_release(o):
    """The move that was waiting went (Optimizer.dispatch_demand): see ServingNow.quiet_end."""
    tracker = getattr(o, 'serving_now', None)
    if tracker is not None:
        tracker.quiet_end()


def quiet_wait(o, who, raw, target, why='', person=False, now=None):
    """The status-line sentence while a move that leaves a Qwen model (QUIET_MODELS) for `target`
    holds off for the request in flight on it, else None. The tracker keeps the hold
    (quiet_hold): a wait for QUIET_WAIT_SECONDS, then each ask skips the move while a request
    still runs; it ends when Darkbloom has been seen idle since it began, or once
    QUIET_GIVE_UP_SECONDS have passed (one 'busy-give-up' row, and the move goes as it did
    before). The request's age doesn't matter: a long one beside short ones never looks old
    (track), so the rules above let a switch start and its drain sit behind it. Waiting is free:
    nothing was sent, and Darkbloom keeps taking work. Your own picks (`person`) are never held,
    nor is anything while Darkbloom's admission is shut or closed (a drain or switch under way or
    given up: it starts no new request, so the move is a repair and goes at once). Logged as a
    held decision (log_hold): HOLD_CODE for the wait, SKIP_CODE for each skip. None without the
    collector's reading (`o.serving_now`)."""
    tracker = getattr(o, 'serving_now', None)
    if tracker is None or person:
        return None
    now = time.time() if now is None else now
    try:
        kept = [m.lower() for m in members(target)]
        raw = raw if isinstance(raw, dict) and raw else getattr(o, 'raw', None)
        if admission_shut(raw) or admission_closed(raw):
            return None  # no new request starts: nothing to wait for, and a repair never waits
        if not kept or not any(leaves(name, kept) for name in running_models(raw)):
            return None
        spell, code = check(raw, tracker.latest(now), now)
        stage, gave_up = tracker.quiet_hold(now, code == HOLD_CODE)
        if gave_up and isinstance(spell, dict):
            text = (
                'Darkbloom was still working on a request after %s of waiting, so BloomGauge stops '
                'waiting and switches anyway.' % duration_text(QUIET_GIVE_UP_SECONDS)
            )
            log.info('Leaving Qwen: %s', text)
            log_hold(
                o, who, 'voluntary', 'switch', target, why, text, spell, now,
                code=GIVE_UP_CODE, allowed=True,
            )
        if stage is None:
            return None
        if stage == QUIET_WAIT:
            text = (
                'Darkbloom is working on a request. BloomGauge waits for it to finish before '
                'leaving Qwen, up to %s, so the switch is not stuck behind it. Darkbloom keeps '
                'taking work meanwhile.' % duration_text(QUIET_GIVE_UP_SECONDS)
            )
        else:
            text = (
                'Darkbloom is still working on a request. BloomGauge keeps holding off leaving '
                'Qwen and tries again in a moment, so the switch is not stuck behind it; after '
                '%s of waiting it switches anyway. Darkbloom keeps taking work meanwhile.'
                % duration_text(QUIET_GIVE_UP_SECONDS)
            )
        log_hold(
            o, who, 'voluntary', 'switch', target, why, text, spell, now,
            code=HOLD_CODE if stage == QUIET_WAIT else SKIP_CODE,
        )
        return text
    except Exception:
        log.exception('Busy check unavailable')  # never in the way of a move
        return None


def log_hold(o, who, kind, action, target, why, text, spell, now, code=HOLD_CODE, allowed=False):
    """One row in the restart budget's decision log (guardian_decisions, numbers only) per held
    action; a repeated refusal within 10 minutes updates it. None without the budget."""
    budget = getattr(o, 'guardian_budget', None)
    if budget is None:
        return
    try:
        budget.log(
            {
                'who': who,
                'kind': kind,
                'action': action,
                'target': target,
                'allowed': allowed,
                'code': code,
                'reason': text,
                'why': why or '',
                'evidence': evidence(spell, now),
            },
            now,
        )
    except Exception:
        log.exception('Could not log a busy hold')


_capped = {}  # (who, the request's start) -> logged: one 'busy-cap' row per request and action
_capped_lock = threading.Lock()


def log_cap(o, who, kind, action, target, why, spell, now):
    """MAX_REQUEST_SECONDS let an action go while a request still runs: one row (CAP_CODE)."""
    key = (who, spell.get('since'))
    with _capped_lock:
        if key in _capped:
            return
        if len(_capped) > 256:
            _capped.clear()
        _capped[key] = now
    text = (
        'Darkbloom has worked on one request for %s, longer than any normal request, so '
        'BloomGauge stops waiting for it.' % duration_text(now - spell['since'])
    )
    log_hold(o, who, kind, action, target, why, text, spell, now, code=CAP_CODE, allowed=True)


# ---- what the person sees (Overview, Why not earning?, the menu bar) -------------------------
#
# The same signal as the hold: a request BloomGauge waits for is the one it says is running.
# benb (#bloomgauge, Oct 2) saw $0 and "no paid job" for ~20 minutes of one request and thought
# his Mac had stalled. The snapshot's provider.servingNow carries view(); lib/serving-now.ts
# says it in the same words (native/serving_now_words.json is the table both are tested on).

# A request in flight this long shows; shorter ones are paid within seconds, and a busy Mac's
# back-to-back requests shouldn't flicker the line.
EXACT_MIN_SECONDS = 15
# From here the words say how long ("for 18 min").
LONG_SECONDS = 5 * 60
PAID_WHEN_DONE = 'paid when it finishes'
# Oct 20 (TheSilverSmurfer, #bloomgauge): Qwen 3.5 9B looped for 10-16 minutes, GPU full, $0 and 0
# tokens, and a plain `darkbloom stop` would not drain it. Darkbloom samples greedily by default,
# has no loop guard, and a request runs to its output cap: 65,536 tokens for Qwen 3.5 9B in the
# Oct 9 catalog snapshot, about 20 minutes at 55 tokens a second and longer when requests share
# the Mac (Qwen 3.8 27B: 32,768 tokens at about 26 a second, so about 21 minutes). From here the
# Overview says the request may be stuck and offers a Force restart (force_ok), which only the
# person starts.
MAY_BE_STUCK_SECONDS = 12 * 60  # the default: MAY_BE_STUCK_MODEL_SECONDS lists the models that differ
# Oct 21 (Andrew's own Mac): a Manager switch to Gemma waited its 10 minutes for a Qwen 3.5 9B
# request, timed out, and Darkbloom took no work for the 30+ minutes the request looped on (GPU
# 94-97%, so not wedged). Same day, 11:13 CT, right after an install: again. A 65,536-token loop
# is done in about 20 minutes at full speed, and a request cut off at 20 costs cents, so 45
# minutes (first draft) became 20. With the drain timed out (nothing is admitted, nothing is earned), BloomGauge's own drain, and
# one request this long, nothing legitimate is left to wait for: BloomGauge sends the same
# `darkbloom restart --force` a person's tap sends, once. Never for a Stop (see Optimizer.auto_force_tick).
AUTO_FORCE_SECONDS = 20 * 60  # the default: AUTO_FORCE_MODEL_SECONDS lists the models that differ
AUTO_FORCE_CODE = 'force-auto'
# Per model (Andrew, Oct 25: "this should adjust per model running based on how long we expect
# their longest requests to be"). 20 is the default and the floor. It suits a model whose slowest
# full-length answer ends well before it: the output cap over the 10th-percentile writing speed on
# long replies is 14 minutes for Gemma, 12 for gpt-oss 20B, 16 for Qwen 3.5 9B and 8 for Qwen 3.6
# 35B VL (Oct 24 token-timing page). Qwen 3.8 27B writes about 26 tokens a second, so its
# 32,768-token cap takes 21 minutes (17 to 21 by speed; rough, from 11 long replies; the longest
# stretch of any 27B in the 45.7 days below was 23). A restart at 20 would cut off a normal answer,
# so it gets 26, a quarter past the slowest, still under RUNAWAY_FORCE_SECONDS and the Manager's
# repair cap (test_the_times_stay_in_order_and_inside_the_repair_cap). A request stuck() proves hung keeps 20
# on every model (auto_force_seconds), as the long-request line does. Matched like
# RUNAWAY_MODEL_SECONDS.
AUTO_FORCE_MODEL_SECONDS = (('qwen3.8-27b', 26 * 60),)
# Oct 23 (Andrew's own Mac, 10:44 to 11:16 PM CDT): Qwen 3.5 9B looped for 30+ minutes with no
# drain at all. Four requests ran at once, none finished, no paid job landed, the Overview said
# "May be stuck" and nothing fired, so a restart was typed by hand: the automatic one above needs
# Darkbloom's drain to have timed out, and with admission open there is no drain. Andrew: "There
# should be no scenario where DB stops." With admission open the clock still means something:
# track() restarts it whenever a request finishes, so its age is the time since anything last
# finished, and a Mac earning on its other requests never gets near it. One that has gone this
# long with work in flight and nothing finished has earned nothing for that long, and BloomGauge
# sends the same `darkbloom restart --force`, once. Longer than the drain case's 20 minutes because
# Darkbloom still takes work here, and a request that is only slow (a 27B model at 15 to 25 tokens
# a second, or Qwen 3.5 9B four-wide) ends by itself, paid; this is past the time a loop needs to
# reach its output cap on a Mac that is not busy with anything else. 30 from 45.7 days of that
# Mac's logs (1,147 stretches of Darkbloom busy with nothing finishing): the longest was 29 min
# (Qwen 3.5 9B; a 27B 23, gpt-oss-20b 23, Gemma 12), ten ran past 20 and three past 25, none
# reached 30; the Oct 23 loop had run 33 when it was restarted by hand. Only time BloomGauge
# watched counts (watched_since): a Mac asleep with a request flagged in flight keeps the flag and
# the clock, and would otherwise be restarted the moment it woke.
RUNAWAY_FORCE_SECONDS = 30 * 60
RUNAWAY_FORCE_CODE = 'force-runaway'
# Per model (Andrew, Oct 24: "yes" to a limit for each). The longest stretch of Darkbloom busy with
# nothing finishing in those 45.7 days, by model: Gemma 12 min, gpt-oss-20b 23, a 27B 23, Qwen 3.5
# 9B 29. Gemma's replies seldom pass about 500 tokens (1 in 100 passes about 1,100, and the few that
# reach the 32,768-token cap take 8 to 14 minutes), so what runs past 20 minutes on it is not a
# slow request: 20. Every other model keeps the 30 above, Qwen 3.5 9B included (29 is too close to
# shorten). Matched on the lower-case model name; the first fragment found wins.
RUNAWAY_MODEL_SECONDS = (('gemma', 20 * 60),)
# Per model, the line where a request counts as long (MAY_BE_STUCK_SECONDS is the default; Andrew,
# Oct 25: "per-model yes"; timings from the Oct 24 token-timing page: one Mac, Sep 5 to Oct 24).
# Qwen 3.5 9B writes up to its 65,536-token cap (3.3% of its jobs carry 71% of its tokens), which
# takes about 12 minutes alone (11 to 16 by writing speed; four requests of ~64,000 tokens took 15
# to 16). The 12-minute line called that normal answer "long" and offered a Force restart that
# would throw it away unpaid, so it gets 18: two minutes over the slowest seen. Qwen 3.8 27B (Oct
# 25, Andrew: "adjust the looks stuck message and logic for longer requests from larger models like
# 3.8") writes about 26 tokens a second, so its 32,768-token cap takes 21 minutes (17 to 21 by
# speed; rough, from 11 long replies) and the 12-minute line called a normal long answer "long": 24,
# three minutes over. Every other model keeps 12: Gemma, 94% of the paid jobs, never ran a timed
# request past 5.3 minutes (its slowest full-length answer, about 14, is rare); the full-length
# estimates for gpt-oss 20B (about 10) and Qwen 3.6 35B VL (about 5) sit under 12. A line holds
# back only the long-request notice and a person's Force restart, and only while the request may
# still be writing: one that stuck() proves hung (nothing finished, graphics chip quiet) keeps
# MAY_BE_STUCK_SECONDS and "Looks stuck" (long_request_seconds), and the automatic restarts wait for
# their own times (auto_force_seconds, runaway_seconds) and pass MAY_BE_STUCK_SECONDS as force_ok's
# floor, so no line here can delay one (test_automatic_restarts_ignore_the_models_line). Matched
# like RUNAWAY_MODEL_SECONDS.
MAY_BE_STUCK_MODEL_SECONDS = (('qwen3.5-9b', 18 * 60), ('qwen3.8-27b', 24 * 60))


def title(view, now):
    """'Working on a request now', 'Working on a request for 18 min'; 'Likely working ...'
    when only the GPU says so. Mirrored in lib/serving-now.ts servingTitle."""
    seconds = max(0, now - view['since'])
    span = 'for %s' % duration_text(seconds) if seconds >= LONG_SECONDS else 'now'
    if view.get('basis') == 'proxy':
        return 'Likely working on a request %s' % span
    return 'Working on a request %s' % span


def line(view, now):
    """'Working on a request for 18 min · paid when it finishes'."""
    return '%s · %s' % (title(view, now), PAID_WHEN_DONE)


def auto_force_at(raw, spell, now, repairable):
    """When BloomGauge restarts Darkbloom by itself (epoch seconds), or None while it won't. All of:
    Darkbloom's flag says one request is in flight (exact, fresh), its drain or switch timed out
    (no work is admitted), and the closed admission is BloomGauge's to repair (`repairable`:
    manager.repairable; a Stop of yours or a Terminal `darkbloom stop` is not). The time is
    auto_force_seconds after the request began (or the last one finished)."""
    ok, _ = force_ok(raw, spell, now, MAY_BE_STUCK_SECONDS)
    if not ok or not repairable or not admission_failed(raw):
        return None
    return spell['since'] + auto_force_seconds(raw, spell, now)


def auto_force_text(spell, now):
    """The decision log's words for the automatic Force restart."""
    return (
        'Darkbloom took no new work and had worked on one request for %s, so BloomGauge force '
        'restarted it. The request was cancelled and not paid.' % duration_text(now - spell['since'])
    )


def running_models(raw):
    """The model names Darkbloom is running now: capacity.model_activity entries that are running
    (or have work waiting), else `current_model`; [] when neither is known."""
    names = []
    capacity = raw.get('capacity') if isinstance(raw, dict) else None
    activity = capacity.get('model_activity') if isinstance(capacity, dict) else None
    if isinstance(activity, list):
        for entry in activity:
            if not isinstance(entry, dict) or not isinstance(entry.get('model'), str):
                continue
            counts = [n for n in (entry.get('running'), entry.get('waiting')) if isinstance(n, (int, float))]
            if any(n > 0 for n in counts):
                names.append(entry['model'])
    if not names and isinstance(raw, dict) and isinstance(raw.get('current_model'), str):
        names.append(raw['current_model'])
    return names


def model_seconds(raw, table, default):
    """The limit in `table` ((name fragment, seconds) pairs; the first fragment found in the
    lower-case name wins) for the models Darkbloom is running now (running_models). With two models
    at once the longest of their limits, so neither is cut short for the other's sake. `default` for
    a model not in the table, and when no model name is known."""
    limits = []
    for name in running_models(raw):
        low = name.lower()
        limits.append(next((sec for part, sec in table if part in low), default))
    return max(limits) if limits else default


def runaway_seconds(raw):
    """How long a runaway request may go with nothing finishing, for the models Darkbloom is
    running now (model_seconds over RUNAWAY_MODEL_SECONDS): RUNAWAY_FORCE_SECONDS by default."""
    return model_seconds(raw, RUNAWAY_MODEL_SECONDS, RUNAWAY_FORCE_SECONDS)


def may_be_stuck_seconds(raw):
    """How long one request runs before it counts as long, for the models Darkbloom is running now
    (model_seconds over MAY_BE_STUCK_MODEL_SECONDS): MAY_BE_STUCK_SECONDS by default."""
    return model_seconds(raw, MAY_BE_STUCK_MODEL_SECONDS, MAY_BE_STUCK_SECONDS)


def long_request_seconds(raw, spell, now):
    """Where the Overview calls this request long and a person may Force restart it:
    may_be_stuck_seconds(raw), except that a request stuck() proves hung (nothing finished, the
    graphics chip quiet) keeps MAY_BE_STUCK_SECONDS. A model's longer line is for a request that
    may still be writing its answer; a quiet chip says it is not."""
    line = may_be_stuck_seconds(raw)
    return min(line, MAY_BE_STUCK_SECONDS) if stuck(spell, now) else line


def auto_force_seconds(raw, spell, now):
    """How long one request runs, with a drain timed out, before BloomGauge restarts Darkbloom by
    itself: the models' own time (model_seconds over AUTO_FORCE_MODEL_SECONDS, AUTO_FORCE_SECONDS
    by default), except that a request stuck() proves hung keeps AUTO_FORCE_SECONDS. A bigger
    model's later time is for a request that may still be writing its answer; a quiet chip says
    it is not, and the Mac takes no work meanwhile."""
    limit = model_seconds(raw, AUTO_FORCE_MODEL_SECONDS, AUTO_FORCE_SECONDS)
    return min(limit, AUTO_FORCE_SECONDS) if stuck(spell, now) else limit


def runaway_force_at(raw, spell, now, repairable, watched=None):
    """When BloomGauge restarts Darkbloom by itself because a request runs on and nothing finishes
    (epoch seconds), or None while it won't. The other case from auto_force_at: Darkbloom's
    admission is open (no drain, switch or Stop, shut or timed out: that is auto_force_at's, or
    the person's), its flag says work is in flight (exact, fresh), and BloomGauge may restart it
    (`repairable`). The time is runaway_seconds(raw) after the last request finished (or
    the work began): track() moves the clock on every finish while admission is open. Only time
    BloomGauge watched counts: `watched` (ServingNow.watched_since) is when its readings last
    began without a break, so a sleep or a restart of the app doesn't age a request."""
    ok, _ = force_ok(raw, spell, now, MAY_BE_STUCK_SECONDS)
    if not ok or not repairable or admission_shut(raw) or admission_closed(raw):
        return None
    start = spell['since']
    if finite(watched):
        start = max(start, watched)
    return start + runaway_seconds(raw)


def runaway_force_text(began, now):
    """The decision log's words for the automatic Force restart of a runaway request; `began`: when
    the time it waited for began (runaway_force_at's time minus runaway_seconds(raw))."""
    return (
        'Darkbloom had work in flight for %s and no request finished in that time, so BloomGauge '
        'force restarted it. The requests in flight were cancelled.' % duration_text(now - began)
    )


def view(raw, spell, now, watts=None, auto=None):
    """The snapshot's provider.servingNow, or None: the request the hold waits for (busy), shown
    once it has run EXACT_MIN_SECONDS (the proxy already needs a minute)."""
    held = busy(raw, spell, now)
    if held is None and force_ok(raw, spell, now)[0]:
        # Past the hold's limits (no progress for NO_PROGRESS_SECONDS, or MAX_REQUEST_SECONDS) the
        # request still runs: keep saying so, with the Force restart, the longer it goes. `held`
        # false: the menu bar's Idle alert is not hidden for it (menubar_glance).
        shown = spell
    else:
        shown = held
    spell = shown
    if spell is None or (spell['basis'] == 'exact' and now - spell['since'] < EXACT_MIN_SECONDS):
        return None
    model = raw.get('current_model')
    # Darkbloom's drain (a stop, a restart or a model switch): "draining, N left" in daemon-state.
    lifecycle = raw.get('lifecycle') if isinstance(raw.get('lifecycle'), dict) else {}
    outcome = lifecycle.get('outcome')
    draining = isinstance(outcome, str) and outcome.lower() == 'draining'
    left = lifecycle.get('remaining')
    out = {
        'basis': spell['basis'],
        'since': spell['since'],
        'seconds': int(max(0, now - spell['since'])),
        'model': model if isinstance(model, str) and model else None,
        'gpuPercent': round(spell['gpu']) if finite(spell.get('gpu')) else None,
        'watts': round(watts, 1) if finite(watts) and watts > 0 else None,
        'mayBeStuck': spell['basis'] == 'exact'
        and now - spell['since'] >= long_request_seconds(raw, spell, now),
        # Seconds with nothing finished and the graphics chip quiet, once that is STUCK_SECONDS or
        # more (stuck()): the one reading that lets the page say "Looks stuck" and not "long request".
        'stuckFor': int(now - spell['progressAt']) if stuck(spell, now) else None,
        'held': held is not None,
        # When BloomGauge restarts Darkbloom by itself (Optimizer.auto_force_tick), for this request.
        'autoForceAt': auto['at']
        if isinstance(auto, dict) and auto.get('since') == spell['since'] and finite(auto.get('at'))
        else None,
        'draining': draining,
        'remaining': int(left) if draining and finite(left) and left >= 0 else None,
        # Darkbloom takes no new work while this request runs (a drain, or one that timed out).
        'closed': admission_shut(raw),
    }
    out['text'] = line(out, now)
    return out


FORCE_NOT_WORKING = 'Darkbloom is not working on a request right now.'
FORCE_TOO_SOON = 'That request has not run long enough to call it stuck. Give it a few more minutes.'


def force_ok(raw, spell, now, floor=None):
    """(True, None) when a Force restart may go: Darkbloom's own flag says a request has run
    `floor` or longer, else (False, the reason in plain words). `floor` is
    long_request_seconds(raw, spell, now) unless given: the same line the Overview's notice uses.
    The automatic restarts pass MAY_BE_STUCK_SECONDS, since they wait for their own, longer times.
    Not check(): that lets go after NO_PROGRESS_SECONDS and MAX_REQUEST_SECONDS so the automatic
    restarts may act, and those are the requests a person most needs this for. `exact` basis
    only, and only on a fresh daemon-state."""
    if not isinstance(spell, dict) or not isinstance(raw, dict):
        return False, FORCE_NOT_WORKING
    since = spell.get('since')
    if (
        spell.get('basis') != 'exact'
        or not finite(since)
        or not state_fresh(raw, now)
        or raw.get('inference_active') is not True
    ):
        return False, FORCE_NOT_WORKING
    if now - since < (long_request_seconds(raw, spell, now) if floor is None else floor):
        return False, FORCE_TOO_SOON
    return True, None


def force_text(spell, now):
    """The decision log's words for a Force restart."""
    return (
        'Force restart: Darkbloom had worked on one request for %s. The request is cancelled and '
        'not paid.' % duration_text(now - spell['since'])
    )


def from_snapshot(snapshot, now, fresh=15):
    """The collector snapshot's servingNow view while the snapshot is current, else None."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    at = snapshot.get('at')
    if not finite(at) or not -10 <= now - at <= fresh:
        return None
    provider = snapshot.get('provider') if isinstance(snapshot.get('provider'), dict) else {}
    value = provider.get('servingNow')
    if not isinstance(value, dict) or value.get('basis') not in ('exact', 'proxy'):
        return None
    return value if finite(value.get('since')) else None
