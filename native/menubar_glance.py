"""The menu bar glance (beta 49): the flower icon's state at a glance, and two lines for its menu.

Cost. The Swift app already polls POST /api/notifications/native every 15 s (alerts.poll's
pollSeconds) for queued Mac notifications; that reply carries the glance too, so the icon adds
no timer, no request and no network traffic of its own. Everything here reads what the
collector already holds: Guardian's latest verdict (guardian_verdict.latest(), which never
computes or waits) and the one-second snapshot's steady pace (pulse.windows['1800'], the
number Overview's summary line and the Pulse meter show). Nothing here writes, locks or runs a
command.

Words (beta 56): the glossary's state words (work/onboarding-2026-09-30/TRIM-UI.md GLOSSARY),
"Serving", "Idle 23 min", "Stopped · by you", "Not earning · not counted": a reason after " · "
is one or two words, the sentence stays in Why not earning?.

States, and the mark on the icon (App.swift draws it; BloomMark.swift's BloomMenuBarBadge):

  state    icon     when (Guardian's verdict, guardian_verdict.verdict)
  earning  plain    'earning': paid jobs arriving
  idle     plain    'unknown'/'waiting': ready, too early to judge (a new session, no job yet)
  idle     plain    ready, no paid job for IDLE_ALERT_MINUTES awake minutes, but nothing says
                    work is passing this Mac by: a quiet network ('base_only' whose model's
                    demand fell and whose peers are idle too), or no base reward to judge by
                    ('no_base_reward': Macs under 24 GB; 'no_paid_jobs': an account shared with
                    other Macs). The menu still says "Idle 23 min".
  idle     alert    missing work it should be getting: 'base_only' (base reward paid, so
                    Darkbloom counts this Mac eligible) with Guardian's high-confidence signal,
                    'demand_held' (the model's network demand is there) or 'peers_busy' (Macs
                    like this one get work)
  problem  problem  not earning for a known reason: 'not_eligible' (its first broken link,
                    e.g. not connected to Darkbloom, memory too full), 'offline' (Darkbloom
                    isn't running and nobody stopped it), a Darkbloom network outage, or
                    earnings that stopped updating while the collector can't reach Darkbloom
  paused   paused   'paused': the user stopped Darkbloom (or its schedule), or a pause on
                    purpose holds it (Pause on battery: "Paused for power"). Deliberate quiet
                    is never an alarm, as on Overview (lib/guardian-why.ts overviewCallout)
  serving  plain    instead of any idle state: Darkbloom is working on a request right now
                    (serving_now.py, the snapshot's provider.servingNow). A long request pays
                    only when it finishes, so "no paid job for 18 min" read as stuck (benb,
                    Oct 2): the menu says "Serving · request running" (beta 56 glossary)
  unknown  plain    asleep, switching models, Darkbloom updating itself, Autopilot changing
                    models, no Darkbloom account yet, or no verdict yet

Darkbloom 0.9.18 (macos27.py, off until BASE_REWARD_NOTICE_27): when Guardian's verdict.outside
says base rewards are missing because of macOS ('base-macos27') or App Attest, the Mac keeps
serving and a restart can't fix it, so the line is the state with that reason: "Serving · no
base reward below macOS 27" while paid jobs arrive, "Idle · no base reward below macOS 27" (plain,
never the problem mark) when a quiet spell left the verdict 'not_eligible' with no broken link.

The idle "!" threshold is Guardian's own: BASE_ONLY_MINUTES (15 awake minutes, three 5-minute
settlement epochs), the quiet spell after which its verdict leaves 'earning' for 'base_only'.
Before that, a gap between jobs is still 'earning' (and the stall ladder reads the same
verdict), so the icon never flags a quiet spell Guardian itself calls normal. After it, the "!"
needs Guardian's evidence that the work is out there (BK Main, Oct 2): a slow night on a
low-demand model is no alarm, and neither is a spell within the model's normal quiet (b53: the
verdict's quiet.normal, e.g. Qwen3.8's long requests).

Without Guardian (the public build) the glance falls back to the snapshot alone: earning when
the last five minutes paid, idle (never "!") while Darkbloom runs, problem when it doesn't.

Today (1.62): the glance also carries Overview's "Today" as money text ("$1.84"), for the
optional earnings text beside the icon (menubar_panel.py draws the panel's own). It is read
from the same one-second snapshot, so it adds no request either.
"""

import logging
import math
import time
from decimal import ROUND_HALF_UP, Decimal

import daily_earnings
import macos27
import serving_now

try:  # Guardian is private (native/guardian_*.py): the public build has no verdict to judge by.
    from guardian_verdict import BASE_ONLY_MINUTES as IDLE_ALERT_MINUTES
except Exception:  # absent, or present but broken: the collector logs it as left out
    IDLE_ALERT_MINUTES = None

log = logging.getLogger('bloom.menubar_glance')

STATES = ('earning', 'idle', 'problem', 'paused', 'unknown', 'serving')
ICONS = ('plain', 'alert', 'problem', 'paused')
SNAPSHOT_FRESH_SECONDS = 15  # as machines.local_summary: the one-second snapshot is current
TEXT_LIMIT = 80  # App.swift's BloomGlance keeps at most this many characters per line

# The verdict's quiet reasons: ready, no paid job for at least IDLE_ALERT_MINUTES awake minutes.
QUIET_REASONS = ('no_paid_jobs', 'no_base_reward')
# A base_only verdict's high-confidence signals: work this Mac should be getting is out there.
MISSED_WORK_REASONS = ('demand_held', 'peers_busy')
# Reasons the verdict adds for context before its own (lib/guardian-why.ts CONTEXT_REASONS).
CONTEXT_REASONS = ('model_not_loaded', 'demand_held', 'peers_busy', 'demand_fell', 'account_shared')
# The first broken link as a reason word after "Not earning · " (beta 56 glossary: one or two
# words, never a sentence; the sentence lives in Why not earning?, lib/guardian-why.ts).
LINK_SHORT = {
    'provider_offline': 'not running',
    'drained': 'Darkbloom paused',
    'coordinator_offline': 'not connected',
    'trust': 'not verified',
    'model_not_loaded': 'no model',
    'memory_pressure': 'memory full',
    'thermal': 'too hot',
    'unknown': 'not counted',
}
# 'unknown' verdicts that are no alarm, as a state word (and reason).
UNKNOWN_WORDS = {
    'switching': 'Switching',
    'autopilot_changing': 'Switching · Autopilot',
    'darkbloom_updating': 'Stopped · update',
    'no_account': 'Darkbloom isn’t set up yet',
}
# 'paused' verdicts of a pause on purpose (guardian_verdict.PAUSE_REASONS; guardian_pause.py):
# Paused, then who or what holds Darkbloom (Andrew, Oct 27: "paused for power"; lib/glossary.ts
# pauseLine says the same). Your own Stop stays "Stopped · by you".
PAUSE_WORDS = {
    'guardian_paused_battery': 'Paused for power',
    'guardian_paused_user': 'Paused by you',
    'guardian_paused_addon': 'Paused by an add-on',
}
CHECKING = 'Checking…'
IDLE_WORDS = 'Waiting for paid jobs'  # lib/glossary.ts IDLE_WORD (Andrew, Oct 21)


def finite(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def money(value):
    """The dashboard's one money format (components/dashboard/shared.tsx money): cents from
    $0.10 up, two significant digits below ($0.061, $0.0034), so a small pace never reads as
    $0.00. Halves round up and a minus sign leads, as Intl.NumberFormat writes them (it rounds the
    shortest decimal a number prints as, so $6.385 is $6.39; Python's % formatting said $6.38)."""
    amount = Decimal(repr(float(value)))
    sign = '-' if amount < 0 else ''
    amount = abs(amount)
    if amount == 0 or amount >= Decimal('0.1'):
        text = '{:,.2f}'.format(amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))
    else:
        exponent = amount.adjusted()
        digits = 1 - exponent
        rounded = amount.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
        if rounded.adjusted() > exponent:
            digits -= 1  # 0.0999 rounds up to 0.10: still two significant digits
            rounded = rounded.quantize(Decimal(1).scaleb(-digits))
        text = '{:.{}f}'.format(rounded, digits)
    return '%s$%s' % (sign, text)


def cents_per_hour(rate):
    """A $/hour rate as the glossary's Now unit, two decimals as the Pulse writes it
    (lib/earnings-pulse.ts paceCents: small paces never read as zero): 0.061 -> '6.10¢/h',
    0.0004 -> '0.04¢/h', 0 -> '0.00¢/h'."""
    return '{:,.2f}¢/h'.format(rate * 100)


def duration_text(minutes):
    """lib/guardian-why.ts durationText: 'under 1 min', '23 min', '2 h 5 min', '3 d 4 h'."""
    m = max(0, int(round(minutes)))
    if m < 1:
        return 'under 1 min'
    if m < 60:
        return '%d min' % m
    if m < 48 * 60:
        h, rest = divmod(m, 60)
        return '%d h %d min' % (h, rest) if rest else '%d h' % h
    d, h = m // 1440, (m % 1440) // 60
    return '%d d %d h' % (d, h) if h else '%d d' % d


def ago_text(at, now):
    """lib/guardian-why.ts agoText: 'just now', '12 min ago', '5 h ago', '3 days ago'."""
    s = max(0, now - at)
    if s < 90:
        return 'just now'
    if s < 3600:
        return '%d min ago' % int(round(s / 60))
    if s < 48 * 3600:
        return '%d h ago' % int(s // 3600)
    return '%d days ago' % int(s // 86400)


def main_reason(verdict):
    """The reason for the verdict's code: the last one it added that isn't context."""
    own = [r for r in verdict.get('reasons') or () if r not in CONTEXT_REASONS]
    return own[-1] if own else None


def live_pace(snapshot, now, window='1800'):
    """This Mac's live inference pace in $/hour while the pulse is live (base rewards excluded),
    else None. By default the steady pace Overview's summary and the Pulse meter show: the last
    30 minutes of the current session (live_earnings.STEADY_PACE_WINDOW). A request pays when it
    finishes, so five minutes jumps when a few long ones finish together (JMe, Oct 3)."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    at = snapshot.get('at')
    if not finite(at) or not -10 <= now - at <= SNAPSHOT_FRESH_SECONDS:
        return None
    pulse = snapshot.get('pulse') if isinstance(snapshot.get('pulse'), dict) else {}
    if pulse.get('status') != 'live':
        return None
    windows = pulse.get('windows') if isinstance(pulse.get('windows'), dict) else {}
    reading = windows.get(window) if isinstance(windows.get(window), dict) else {}
    rate = reading.get('ratePerHour')
    return rate if finite(rate) and rate >= 0 else None


def pace_line(rate, last_job, now):
    """'Now 6.10¢/h · last job 2 min ago', either half alone, or None (glossary: Now is always
    ¢/h with two decimals, as the Pulse and My Macs write it; Onboarding, Oct 6)."""
    parts = []
    if rate is not None:
        parts.append('Now %s' % cents_per_hour(rate))
    if finite(last_job) and last_job <= now + 60:
        parts.append('last job %s' % ago_text(last_job, now))
    return ' · '.join(parts) or None


def local_midnight(at):
    """The Mac's midnight before `at` (lib/overview-summary.ts todayTotal: setHours(0, 0, 0, 0))."""
    moment = time.localtime(at)
    return time.mktime((moment.tm_year, moment.tm_mon, moment.tm_mday, 0, 0, 0, 0, 0, -1))


def snapshot_fresh(snapshot, now):
    """The collector's one-second snapshot is current (the same test live_pace makes)."""
    at = snapshot.get('at') if isinstance(snapshot, dict) else None
    return finite(at) and -10 <= now - at <= SNAPSHOT_FRESH_SECONDS


LEGACY = object()  # "no figure was given": add the monitor's hourly totals (today_usd)


def today_for(collector, snapshot, now):
    """Today as Overview reads it (daily_earnings.today_usd: this Mac's inference plus base
    rewards, covered days only) while the snapshot is current, None when it isn't; LEGACY when the
    daily report can't be asked (the older account-wide hourly sum then stands)."""
    asked, value = daily_earnings.today_for_collector(collector, now)
    if not asked:
        return LEGACY
    return value if snapshot_fresh(snapshot, now) else None


def today_usd(snapshot, now):
    """The older Today: confirmed earnings since local midnight, base rewards included, added from
    the monitor's hourly totals, which are the whole account's. Overview reads
    daily_earnings.today_usd (this Mac's) and the glance, panel and private link ask that
    (today_for); this stands only when it can't be asked. None without a current snapshot or
    hourly ledger: an unknown figure is never $0."""
    if not snapshot_fresh(snapshot, now):
        return None
    monitor = snapshot.get('monitor') if isinstance(snapshot.get('monitor'), dict) else {}
    hours = monitor.get('hours')
    if not isinstance(hours, list):
        return None
    at = snapshot['at']
    start = local_midnight(at)
    return sum(
        h['usd']
        for h in hours
        if isinstance(h, dict)
        and finite(h.get('at'))
        and finite(h.get('usd'))
        and start <= h['at'] <= at
    )


# A quiet 'not_eligible' verdict whose missing base reward Guardian puts down to macOS or App
# Attest: the links that say nothing else is broken here (lib/guardian-why.ts baseNoticeLink).
# "Not verified" belongs to App Attest only: a Mac below 27 Darkbloom never verified gets no work.
BASE_NOTICE_LINKS = (None, 'unknown')
APP_ATTEST_LINKS = BASE_NOTICE_LINKS + ('trust',)


RECENT_JOBS_SECONDS = 600  # machines.RECENT_JOBS_SECONDS: the glossary's Serving vs Idle test


def from_verdict(verdict, earnings_ok, idle_minutes=IDLE_ALERT_MINUTES, notices27=None):
    """(state, icon, words) for Guardian's verdict. `earnings_ok`: the collector's own earnings
    poll is current (a 'credits_stale' verdict is then only behind, not a lost connection).
    `notices27`: macos27.BASE_REWARD_NOTICE_27 when None (tests pass it)."""
    code = verdict.get('code')
    reason = main_reason(verdict)
    minutes = verdict.get('minutes')
    minutes = minutes if finite(minutes) and minutes >= 0 else None
    base = macos27.status_reason(verdict, notices27)
    if base and code == 'earning':
        return 'earning', 'plain', 'Serving · %s' % base
    links = APP_ATTEST_LINKS if base == macos27.APP_ATTEST_REASON else BASE_NOTICE_LINKS
    if base and code == 'not_eligible' and verdict.get('link') in links:
        return 'idle', 'plain', 'Waiting for paid jobs · %s' % base
    if code == 'earning':
        return 'earning', 'plain', 'Serving'
    if code == 'base_only' or (code == 'unknown' and reason in QUIET_REASONS):
        if minutes is not None and idle_minutes is not None and minutes < idle_minutes:
            return 'idle', 'plain', IDLE_WORDS
        words = '%s %s' % (IDLE_WORDS, duration_text(minutes)) if minutes is not None else IDLE_WORDS
        # The "!" only when Guardian says work is passing this Mac by; a quiet network isn't.
        reasons = verdict.get('reasons') or ()
        missed = code == 'base_only' and any(r in reasons for r in MISSED_WORK_REASONS)
        # b53: within the model's normal quiet (Guardian's verdict['quiet'], long requests): no "!".
        quiet = verdict.get('quiet') if isinstance(verdict.get('quiet'), dict) else {}
        missed = missed and quiet.get('normal') is not True
        return 'idle', 'alert' if missed else 'plain', words
    if code == 'not_eligible':
        link = verdict.get('link') or 'unknown'
        why = LINK_SHORT.get(link, LINK_SHORT['unknown'])
        return 'problem', 'problem', 'Not earning · %s' % why
    if code == 'offline':
        return 'problem', 'problem', 'Not earning · %s' % LINK_SHORT['provider_offline']
    if code == 'paused':
        if reason in PAUSE_WORDS:
            return 'paused', 'paused', PAUSE_WORDS[reason]
        if reason in ('user_stopped', 'guardian_scope_stopped'):
            return 'paused', 'paused', 'Stopped · by you'
        return 'paused', 'paused', 'Stopped'
    if code == 'unknown':
        if reason == 'network_outage':
            return 'problem', 'problem', 'Not earning · Darkbloom side'
        if reason == 'credits_stale':
            if earnings_ok:
                return 'unknown', 'plain', CHECKING
            return 'problem', 'problem', 'Not earning · Darkbloom side'
        if reason in UNKNOWN_WORDS:
            return 'unknown', 'plain', UNKNOWN_WORDS[reason]
        if reason == 'waiting':
            if 'model_not_loaded' in (verdict.get('reasons') or ()):
                return 'idle', 'plain', 'Loading'
            return 'idle', 'plain', IDLE_WORDS
    return 'unknown', 'plain', CHECKING  # asleep, or a code this build doesn't know


def from_snapshot(snapshot, rate, now):
    """(state, icon, words) without Guardian (the public build): the snapshot alone."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    at = snapshot.get('at')
    if not finite(at) or not -10 <= now - at <= SNAPSHOT_FRESH_SECONDS:
        return 'unknown', 'plain', CHECKING
    provider = snapshot.get('provider') if isinstance(snapshot.get('provider'), dict) else {}
    if not provider.get('online'):
        return 'problem', 'problem', 'Not earning · %s' % LINK_SHORT['provider_offline']
    if rate:
        return 'earning', 'plain', 'Serving'
    return 'idle', 'plain', IDLE_WORDS


def working_of(snapshot, now):
    """The few fields of provider.servingNow the panel's header line says a request with, or None
    (lib/working-line.ts). Not in glance(): that key set also goes to the native menu."""
    serving = serving_now.from_snapshot(snapshot, now, SNAPSHOT_FRESH_SECONDS)
    if not serving:
        return None
    left = serving.get('remaining')
    return {
        'basis': serving.get('basis'),
        'since': serving.get('since'),
        'draining': serving.get('draining') is True,
        'closed': serving.get('closed') is True,  # Oct 24: the page's 'Waiting for a request to finish'
        'remaining': left if finite(left) else None,
        'mayBeStuck': serving.get('mayBeStuck') is True,
        'stuckFor': serving.get('stuckFor') if finite(serving.get('stuckFor')) else None,
        'gpuPercent': serving.get('gpuPercent') if finite(serving.get('gpuPercent')) else None,
        'autoForceAt': serving.get('autoForceAt') if finite(serving.get('autoForceAt')) else None,
    }


def glance(verdict, snapshot, now, guardian=True, idle_minutes=IDLE_ALERT_MINUTES, today=LEGACY):
    """The glance the menu bar shows. `verdict`: Guardian's latest verdict (a dict as
    guardian_verdict.verdict returns it) or None; `guardian`: this build has Guardian (False in
    the public build), so a missing verdict means "not judged yet" rather than "no Guardian"."""
    rate = live_pace(snapshot, now)
    verdict = verdict if isinstance(verdict, dict) else None
    if verdict is not None:
        earnings = (snapshot or {}).get('earnings') if isinstance(snapshot, dict) else None
        earnings_ok = isinstance(earnings, dict) and earnings.get('status') == 'ok'
        state, icon, words = from_verdict(verdict, earnings_ok, idle_minutes)
        last_job = verdict.get('lastJobAt')
        # Guardian keeps 'earning' until idle_minutes of awake silence, but Serving vs Idle is
        # one test everywhere (lib/glossary.ts macStateFromPace, machines.RECENT_JOBS_SECONDS):
        # no paid job in the last 10 minutes is Idle. Home, My Macs and the phone say Idle at 10;
        # the flower said Serving until 15 (the 1.63 consistency audit).
        if (
            state == 'earning'
            and finite(last_job)
            and 0 <= now - last_job > RECENT_JOBS_SECONDS
            and ' · ' not in words
        ):
            state, words = 'idle', IDLE_WORDS
    elif guardian:
        state, icon, words = 'unknown', 'plain', CHECKING
        last_job = None
    else:
        # Earning means paid in the last five minutes, not within the steady half hour.
        state, icon, words = from_snapshot(snapshot, live_pace(snapshot, now, '300'), now)
        last_job = None
    serving = serving_now.from_snapshot(snapshot, now, SNAPSHOT_FRESH_SECONDS)
    if serving and serving.get('held', True) and state == 'idle':
        # The state word; the sentence ("Working on a request for 18 min · paid when it finishes")
        # stays on the dashboard (serving_now.line).
        state, icon, words = 'serving', 'plain', 'Serving · request running'
    today = today_usd(snapshot, now) if today is LEGACY else today
    return {
        'state': state,
        'icon': icon,
        'title': words[:TEXT_LIMIT],
        'pace': (pace_line(rate, last_job, now) or '')[:TEXT_LIMIT] or None,
        'today': None if today is None else money(today),
        'at': now,
    }


_failed = False


def for_collector(collector, now):
    """The glance from the running collector, or None. Never raises and never computes a
    verdict: it reads GuardianVerdict.latest() (at most 150 s old) and the last snapshot."""
    global _failed
    try:
        guardian = getattr(collector, 'guardian_verdict', None)
        latest = guardian.latest(now) if guardian is not None else None
        verdict = latest.get('verdict') if isinstance(latest, dict) else None
        snapshot = getattr(collector, 'snapshot', None)
        return glance(
            verdict,
            snapshot,
            now,
            guardian is not None,
            today=today_for(collector, snapshot, now),
        )
    except Exception:
        if not _failed:  # once: the relay asks every 15 s
            _failed = True
            log.exception('Menu bar glance unavailable')
        return None
