"""Anonymous feature counts (Andrew, Oct 2 2026, through BK SEO and BK Main;
work/feature-counts-2026-10-02/SPEC.md): which screens and key buttons get used, which go
unused, and how many clicks a few tasks take. In the app they are only "anonymous usage data",
with a link to the privacy notice for the details (Andrew, Oct 2 23:05).

The page (lib/feature-counts.ts) counts names from a fixed list (EVENTS, the same as
lib/feature-events.ts) and posts small batches to POST /api/feature-counts, on the Mac and from
the phone alike. This module adds them to today's tally, per US Central day, capped at 50 per
name, kept next to the history in FILE (atomic writes). After midnight Central the day before
becomes the report, sent once from the collector's own thread (loop), never in a request, on its
own: never with the usage report or its random reporting ID.

    POST ENDPOINT  {"version": "<CFBundleShortVersionString>", "counts": {"<name>": 1..50, ...}}

Nothing else: no install, device or reporting ID, no timestamps or dates, no hardware, earnings,
model names or free text. At most 4 KB. At most one report goes out per Central day; a newer
day's report replaces one that is still waiting. Answers as for setup counts (site_post.outcome):
2xx counted it; 400 (or another 4xx) drops it; 404, 408, 429, 5xx, a redirect or no answer keep
it, tried again at most once a day, and dropped a week after its first try.

Consent (Andrew, Oct 2 23:05), nothing counted before it:
- A new install: part of the setup screen's privacy agreement. Its consent line says BloomGauge
  also shares anonymous usage data; pressing Agree (/api/setup's complete, collector.py) is
  `agree`: on. No checkbox. The setup preview never records it.
- An install updated from an older build, which never agreed to that line: off, unless optional
  usage sharing is on (`sharing`: its saved consent, enabled) or the person turns the switch on.
  No card, no prompt. The first beta 50 build's card and setup line answers (a schema 1 FILE)
  are not consent and its counts are never sent; only its "off" is kept.
- An updated install is asked once, quietly (Andrew, Oct 2: "soften it... Don't make a scene
  out of it"): `Ask`, a small line in Overview's one-time cards (ahead of the star and Add
  another Mac cards since Oct 7), which also asks about pay summaries (pay_sharing.py) while they
  have no answer and aren't on through these counts (Andrew, Oct 3 11:48 and Oct 7). Sure is
  on, No thanks off; ignored, it stays off and may show again.
- The switch in More → Help ("Share anonymous usage data", `set_on`; the page turns
  pay summaries on or off with it and shows it on while either is on, lib/usage-data.ts). The
  person's own choice wins; an explicit off wins over usage sharing too. The phone may turn it
  off, never on.
Off clears today's tally and any report waiting, and nothing more is counted or sent: at once
for the switch and for usage sharing turned off (usage_integration calls sync), else at the next
batch or minute. The setup preview (enabled=False) and a test build (installation.test_build)
keep and send nothing, and have no switch or ask.
"""

import datetime
import json
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from urllib.parse import urlsplit

import installation
import one_time_cards
import site_post

log = logging.getLogger('bloom.feature_counts')

ENDPOINT = 'https://bloomformac.com/api/features/v1'  # SPEC.md; the storefront helper's route
PATH = '/api/feature-counts'
ACTION = 'feature-counts'
FILE = 'feature-counts-v1.json'
USER_AGENT = 'BloomFeatureCounts/1.0'
TIMEOUT = 10
MAX_BODY = 4096
MAX_REQUEST = 8192  # a batch from the page: every name at most once
CAP = 50  # per name and Central day
LOOP_SECONDS = 60
NAME = re.compile(r'(?:screen|action|task)(?:\.[a-z0-9_]{1,40}){1,3}')
SCHEMA = 2  # 1: the first beta 50 build's file, with its card and setup line answers
# usage_integration.INVITATION_KEY: the usage-sharing invitation ("We won't ask again").
USAGE_INVITATION_KEY = 'usage-invitation-v1'
# When the quiet ask (Ask) was last answered, kept so the cards behind it wait for the next local
# day even across a restart: {'schema': 1, 'answeredAt': time.time()}.
ASK_KEY = 'usage-data-ask-v1'
MAC_ONLY = {'status': 'mac_only', 'error': 'Turn this on in BloomGauge on your Mac.'}

# Every name the page may count: lib/feature-events.ts, in the same order
# (test_feature_counts.py compares the two). Screens, key actions, then each task's start,
# done and clicks-it-took buckets.
SCREENS = (
    'screen.earnings.overview',
    'screen.earnings.charts',
    'screen.earnings.reliability',
    'screen.models.now',
    'screen.optimizer.demand',
    'screen.optimizer.history',
    'screen.models.rule',
    'screen.macs',
    'screen.more',
    'screen.more.this_mac',
    'screen.more.activity',
    'screen.more.network',
    'screen.more.why_not_earning',
    'screen.more.help',
    'screen.more.settings',
    'screen.optimizer.diagnostics',
    'screen.more.processes',
    'screen.more.sources',
    'screen.more.network_fleet',
    'screen.more.advanced',
)
ACTIONS = (
    'action.model_switch',
    'action.model_trial',
    'action.manager_on',
    'action.manager_off',
    'action.autopilot_on',
    'action.autopilot_off',
    'action.keep_earning_on',
    'action.keep_earning_off',
    'action.keep_loaded_on',
    'action.keep_loaded_off',
    'action.update_check',
    'action.report_problem_sent',
    'action.layout_saved',
    'action.widget_added',
    'action.power_widget_added',
    'action.add_mac_opened',
    'action.test_my_mac',
    'action.nudge_key_saved',
    'action.temperature_unit_changed',
    'action.phone_pairing_started',
    'action.whats_changed_opened',
    'action.switch_rules_saved',
    'action.switch_rules_mode',
)
TASKS = (
    'switch_model',
    'why_not_earning',
    'add_mac',
    'report_problem',
    'change_home_model',
    'pin_model',
)
STEPS = ('1', '2', '3_4', '5_plus')
EVENTS = (
    SCREENS
    + ACTIONS
    + tuple(
        name
        for task in TASKS
        for name in (
            'task.%s.start' % task,
            'task.%s.done' % task,
            *('task.%s.steps_%s' % (task, b) for b in STEPS),
        )
    )
)
KNOWN = frozenset(EVENTS)

try:
    from zoneinfo import ZoneInfo

    # US Central days, as the owner page counts them (usage_reporting.REPORT_ZONE).
    ZONE = ZoneInfo('America/Chicago')
except Exception:
    ZONE = datetime.timezone.utc


def central_day(at):
    """The US Central calendar day of a time.time() value, as YYYY-MM-DD."""
    return datetime.datetime.fromtimestamp(at, ZONE).date().isoformat()


def payload(version, counts):
    """The request body exactly as the contract has it: only "version" and "counts", known names
    only, each 1..50, at most 4 KB (should a longer list ever not fit, the smallest counts are
    left out). ValueError when there is nothing to send or the version is unreadable."""
    if not isinstance(version, str) or not site_post.VERSION.fullmatch(version):
        raise ValueError('The app version is unreadable.')
    items = {
        name: min(CAP, value)
        for name, value in (counts or {}).items()
        if name in KNOWN and type(value) is int and value >= 1
    }
    order = sorted(items, key=lambda name: (-items[name], name))  # biggest kept first
    while order:
        body = json.dumps(
            {'version': version, 'counts': {name: items[name] for name in sorted(order)}},
            separators=(',', ':'),
            allow_nan=False,
        ).encode('utf-8')
        if len(body) <= MAX_BODY:
            return body
        order.pop()
    raise ValueError('Nothing to send.')


def _transport(url, body, headers, timeout):
    """One POST to ENDPOINT (site_post.post: no proxy, no redirects, only the status read)."""
    if url != ENDPOINT or not isinstance(body, bytes) or len(body) > MAX_BODY:
        raise ValueError('Invalid feature counts request.')
    return site_post.post(url, body, headers, timeout, USER_AGENT)


def _time(value):
    return value if type(value) in (int, float) and 0 <= value < 1e11 else None


def _day(value):
    """A YYYY-MM-DD day, or None."""
    if not isinstance(value, str):
        return None
    try:
        return value if datetime.date.fromisoformat(value).isoformat() == value else None
    except ValueError:
        return None


def _tally(value):
    """Known names with counts 1..50 (anything else in a saved tally is left out)."""
    if type(value) is not dict:
        return {}
    return {
        name: min(CAP, n)
        for name, n in value.items()
        if name in KNOWN and type(n) is int and n >= 1
    }


CHOICES = (None, 'on', 'off')


def fresh(choice=None):
    """Nothing counted and nothing waiting. `choice`: the person's own, None until they make one
    (then usage sharing decides)."""
    return {
        'schema': SCHEMA,
        'choice': choice,  # 'on': setup's Agree or the switch; 'off': the switch (always wins)
        'day': None,  # the Central day of `today`
        'today': {},
        'report': None,  # {'day', 'counts', 'firstTry'}: the day before, waiting to be sent
        'retryAt': None,
        'sentOn': None,  # the Central day a report last went out (one a day)
    }


def clean(value):
    """The saved state, checked. The first beta 50 build's file (schema 1) is not consent: its
    card, setup line and switch answers start over as no choice, its counts are never sent, and
    only its "off" is kept. ValueError when it can't be trusted."""
    if type(value) is dict and value.get('schema') == 1:
        return fresh('off' if value.get('on') is False else None)
    if (
        type(value) is not dict
        or value.get('schema') != SCHEMA
        or 'choice' not in value
        or value['choice'] not in CHOICES
    ):
        raise ValueError('Invalid feature counts state.')
    state = fresh(value['choice'])
    if state['choice'] == 'off':
        return state  # off keeps nothing
    state['day'] = _day(value.get('day'))
    state['today'] = _tally(value.get('today')) if state['day'] else {}
    report = value.get('report')
    if type(report) is dict and _day(report.get('day')) and _tally(report.get('counts')):
        state['report'] = {
            'day': report['day'],
            'counts': _tally(report['counts']),
            'firstTry': _time(report.get('firstTry')),
        }
        state['retryAt'] = _time(value.get('retryAt'))
    state['sentOn'] = _day(value.get('sentOn'))
    return state


class FeatureCounts:
    """One per collector. `directory`: where FILE lives (None: memory only, as in tests).
    `sharing`: () -> True while optional usage sharing is on (anything else, or an error: off).
    `enabled` False (the setup preview), or a test build (installation.test_build): nothing is
    kept or sent and there is no switch or ask.
    `network_enabled` False: counts may be kept, nothing is sent. Tests inject `transport`
    (url, body, headers, timeout) -> status, `now` and `version`. `on_change`: called after the
    switch changes (set_on), outside the lock: the daily reliability counts follow it
    (reliability_counts.ReliabilityCounts.sync)."""

    def __init__(
        self,
        directory,
        sharing=None,
        enabled=True,
        network_enabled=True,
        transport=None,
        now=None,
        version=None,
    ):
        self.path = Path(directory) / FILE if directory else None
        self.sharing = sharing
        self.enabled = enabled is True and not installation.test_build()
        self.network_enabled = network_enabled is True
        self.transport = transport or _transport
        self.now = now or time.time
        self.version = site_post.app_version() if version is None else version
        self.on_change = None
        self.lock = threading.RLock()
        self.sending = threading.Lock()
        self.wake = threading.Event()
        self.closed = False
        self.save_failed = False
        self.discard_failed = False
        self.state = fresh()
        if not self.enabled or self.path is None:
            return
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return
        except OSError:
            raw = None
        try:
            self.state = clean(json.loads(raw))
        except (ValueError, TypeError, UnicodeError):
            # Never turned on by a damaged file: off until the person turns it on again.
            log.warning('Feature counts are off for this launch: their file could not be read')
            self.state = fresh('off')

    # -- state --------------------------------------------------------------------------

    def sharing_on(self):
        """Optional usage sharing is on (its saved consent, enabled). Fails closed."""
        try:
            return self.sharing is not None and self.sharing() is True
        except Exception:
            return False

    def on(self):
        """The effective choice: the person's own ("off" always wins), else usage sharing's."""
        with self.lock:
            choice = self.state['choice']
            return self.enabled and (
                choice == 'on' or (choice is None and self.sharing_on())
            )

    def counting(self):
        with self.lock:
            return not self.closed and self.on()

    def view(self):
        """GET /api/feature-counts: the switch (available, on) and whether the page counts."""
        with self.lock:
            return {'available': self.enabled, 'on': self.on(), 'counting': self.counting()}

    def _save(self):
        """FILE, replaced atomically (a temporary file, flushed, then renamed over it)."""
        if self.path is None:
            return
        data = json.dumps(self.state, separators=(',', ':'), allow_nan=False).encode()
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            handle, temporary = tempfile.mkstemp(prefix='.feature-counts-', dir=self.path.parent)
            with os.fdopen(handle, 'wb') as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temporary, self.path)
            temporary = None
            self.save_failed = False
        except OSError:
            if not self.save_failed:  # once, not every minute
                log.warning('Feature counts could not be saved; they stay in memory')
            self.save_failed = True
        finally:
            if temporary is not None:
                try:
                    os.unlink(temporary)
                except OSError:
                    pass

    def _discard(self):
        """Under the lock, while off: nothing counted is kept. Today's tally and any report
        waiting are dropped; the person's choice stays (with none, FILE is deleted). Not while
        quitting (closed): a late batch then is only ignored."""
        if self.closed or not self.enabled:
            return
        choice = self.state['choice']
        if self.state == fresh(choice) and (choice is not None or self.path is None):
            return  # nothing kept (with a choice, FILE already says so)
        self.state = fresh(choice)
        if self.path is None:
            return
        if choice is not None:
            self._save()
            return
        try:
            self.path.unlink()
            self.discard_failed = False
        except FileNotFoundError:
            self.discard_failed = False
        except OSError:
            if not self.discard_failed:  # once, not every minute
                log.warning('Feature counts could not be deleted; they are not sent')
            self.discard_failed = True

    def sync(self):
        """Usage sharing may have changed (usage_integration, after its choice): off, with no
        choice of the person's own, deletes what isn't sent. Returns the view."""
        with self.lock:
            if not self.counting():
                self._discard()
            return self.view()

    def _roll(self, now):
        """Under the lock: a new Central day turns today's tally into the report (replacing one
        still waiting: at most one report per day goes out). True when something changed."""
        state, day = self.state, central_day(now)
        if state['day'] == day:
            return False
        if state['day'] is not None and state['day'] < day and state['today']:
            state['report'] = {'day': state['day'], 'counts': state['today'], 'firstTry': None}
            state['today'] = {}
        # A clock set back keeps today's tally for the day it now is.
        state['day'] = day
        return True

    def record(self, counts, now=None):
        """A batch from the page: {name: 1..50}. Dropped (and anything kept deleted) unless on;
        names this build doesn't know are left out. ValueError for anything malformed."""
        if (
            type(counts) is not dict
            or not 1 <= len(counts) <= 2 * len(EVENTS)
            or any(type(k) is not str or not NAME.fullmatch(k) for k in counts)
            or any(type(v) is not int or not 1 <= v <= CAP for v in counts.values())
        ):
            raise ValueError('Invalid feature counts.')
        now = self.now() if now is None else now
        with self.lock:
            if not self.counting():
                self._discard()
                return self.view()
            rolled = self._roll(now)
            today, changed = self.state['today'], rolled
            for name, n in counts.items():
                if name not in KNOWN:
                    continue
                total = min(CAP, today.get(name, 0) + n)
                if total != today.get(name, 0):
                    today[name] = total
                    changed = True
            if changed:
                self._save()
            due = rolled and self.state['report'] is not None
            view = self.view()
        if due:
            self.wake.set()
        return view

    def set_on(self, on):
        """The switch in More → Help, the person's own choice either way. Off always
        wins (over usage sharing too): today's tally and the report waiting are deleted and
        nothing more is sent."""
        if type(on) is not bool:
            raise ValueError('Choose on or off.')
        with self.lock:
            if not self.enabled:
                return self.view()
            self.state['choice'] = 'on' if on else 'off'
            if on:
                self._save()
            else:
                self.state = fresh('off')
                self._save()
            view = self.view()
        if self.on_change is not None:
            try:
                self.on_change()  # outside the lock: it reads the switch (on) itself
            except Exception:
                log.exception('A follower of the usage data switch failed')
        return view

    def agree(self):
        """A new install's Agree on the setup screen (its consent line says BloomGauge shares
        anonymous usage data): on, unless the person already turned it off."""
        with self.lock:
            if self.enabled and self.state['choice'] != 'off':
                self.state['choice'] = 'on'
                self._save()
            return self.view()

    def action(self, data, remote=False):
        """POST /api/feature-counts: {'action': 'count', 'counts'} or {'action': 'set', 'on'}.
        The phone may count and turn it off, never on (PermissionError)."""
        if type(data) is not dict:
            raise ValueError('Choose a feature counts action.')
        kind = data.get('action')
        if kind == 'count' and set(data) == {'action', 'counts'}:
            return self.record(data['counts'])
        if kind == 'set' and set(data) == {'action', 'on'} and type(data['on']) is bool:
            if remote and data['on']:
                raise PermissionError('Turn this on in BloomGauge on your Mac.')
            return self.set_on(data['on'])
        raise ValueError('Choose a feature counts action.')

    # -- the collector's thread -------------------------------------------------------------

    def tick(self, now=None):
        """Send the report if one is due: at most one request. Returns its status (None:
        nothing sent, or no answer). Only the collector's own thread (loop) and tests call it."""
        if not self.sending.acquire(blocking=False):
            return None
        try:
            return self._tick(self.now() if now is None else now)
        finally:
            self.sending.release()

    def _tick(self, now):
        with self.lock:
            if not self.counting():
                self._discard()  # off: nothing kept, nothing sent
                return None
            state = self.state
            changed = self._roll(now)
            report, today = state['report'], central_day(now)
            wait = site_post.RETRY_SECONDS
            if report is not None:
                if state['retryAt'] is not None and state['retryAt'] > now + wait:
                    state['retryAt'] = now + wait  # the clock was set back
                    changed = True
                if report['firstTry'] is not None and report['firstTry'] > now:
                    report['firstTry'] = now
                    changed = True
                if (
                    report['firstTry'] is not None
                    and now - report['firstTry'] >= site_post.BUDGET_SECONDS
                ):
                    state.update(report=None, retryAt=None)  # a week of tries: dropped
                    report, changed = None, True
            if (
                report is None
                or not self.network_enabled
                or self.version is None
                or state['sentOn'] == today
                or (state['retryAt'] is not None and now < state['retryAt'])
            ):
                if changed:
                    self._save()
                return None
            try:
                body = payload(self.version, report['counts'])
            except ValueError:
                state.update(report=None, retryAt=None)
                self._save()
                return None
            if report['firstTry'] is None:
                report['firstTry'] = now
            state['retryAt'] = now + wait  # until an answer says otherwise
            self._save()
        try:
            status = self.transport(ENDPOINT, body, {'Content-Type': 'application/json'}, TIMEOUT)
            status = status if type(status) is int else None
        except Exception:
            status = None
        answer = site_post.outcome(status)
        with self.lock:
            if not self.counting():
                self._discard()  # turned off meanwhile: nothing comes back
                return status
            state = self.state
            # The same report, unless a new day's replaced it meanwhile (that one waits).
            current = state['report'] is report
            if answer == site_post.COUNTED:
                state['sentOn'] = today  # one report a day
                if current:
                    state.update(report=None, retryAt=None)
            elif answer == site_post.REFUSED:
                if current:
                    state.update(report=None, retryAt=None)
            else:
                log.info(
                    'Feature counts not counted yet (%s); trying again in a day',
                    status or 'no answer',
                )
            self._save()
        return status

    def loop(self, stop):
        """The collector's feature counts thread: send the report when one is due, then wait a
        minute or until a new day's first batch wakes it."""
        if not self.enabled:
            return
        while not stop.is_set() and not self.closed:
            self.wake.clear()
            try:
                self.tick()
            except Exception:
                log.exception('Feature counts failed')
            self.wake.wait(LOOP_SECONDS)

    def close(self):
        self.closed = True
        self.wake.set()


class Ask:
    """The quiet ask on an updated Mac: one small line in Overview's one-time cards
    (one_time_cards.ORDER, as `feature_counts_ask`: ahead of the star and Add another Mac cards,
    Andrew Oct 7: "fix the other cards from blocking it"), so it never shows on the same day as
    another: an answer closes it for the rest of the day (`state`, kept as ASK_KEY in the history
    cache so a restart doesn't reopen the line), then retires it.
    It asks about what has no choice yet (`parts`), all "anonymous usage data" in the
    app (Andrew, Oct 3 11:48: one agreement; existing users get the same quiet ask): these
    feature counts ('counts') and pay summaries ('pay', pay_sharing.py). One ask covers both
    when neither has an answer: "Help improve BloomGauge by sharing anonymous usage data?". Pay
    summaries alone (feature counts answered or not asked about): "Help improve BloomGauge's
    estimates by sharing anonymous usage data?". Sure turns on what it asked about and No
    thanks turns it off (`answer`); an earlier choice never changes. Ignored, nothing changes
    and it may show again; nothing is counted or sent before Sure.

    It shows only in BloomGauge on the Mac (never the phone or the setup preview), once setup
    finished and the usage-sharing invitation isn't still due (that goes first), and on its
    turn in line. Feature counts are asked about while the person has no choice of their own (a
    new install agreed on the setup screen; an answer here or the switch is final), usage
    sharing is off and was never turned off before, and its invitation wasn't declined (it
    promised "We won't ask again"). Pay summaries are asked about while they have no choice and
    aren't on through anonymous usage data (pay_sharing.PaySharing.undecided: never shared,
    never turned off, no "Not now" to the old card, these counts off; Andrew, Oct 7: on for
    anyone who accepted anonymous usage data), unless the person said No thanks to usage data
    (feature counts' own choice is off: the ask's No thanks or the switch turned off). One no
    is never asked again in other words (final review of beta 52): pay summaries then stay off,
    and only the switch can turn them on.
    The page adds its own rules (components/dashboard/feature-counts.tsx)."""

    PARTS = ('counts', 'pay')

    def __init__(self, collector, counts, pay=None, now=time.time):
        self.collector, self.counts, self.pay, self.now = collector, counts, pay, now
        self.enabled = self.available = counts.enabled
        self.lock = counts.lock
        # one_time_cards reads these: an answer closes the ask for the rest of the day (the
        # cards behind it wait until tomorrow), and retires it from then on.
        self.state = {'closed': False, 'closedAt': None}
        if self.enabled:
            try:
                saved = collector.history.cache(ASK_KEY)
                at = _time(saved.get('answeredAt')) if type(saved) is dict else None
                if at and saved.get('schema') == 1:
                    self.state = {'closed': True, 'closedAt': at}
            except Exception:
                pass  # unreadable: the ask's own answers still retire it

    def counts_open(self):
        """Feature counts have no answer and may be asked about."""
        if not self.counts.enabled:
            return False
        with self.lock:
            if self.counts.state['choice'] is not None:
                return False
        if self.counts.sharing_on():
            return False
        invitation = self.collector.history.cache(USAGE_INVITATION_KEY) or {}
        usage = getattr(self.collector, 'usage', None)
        chose = getattr(usage, 'invitation_path', None)  # usage sharing's saved choice
        return not (
            invitation.get('state') == 'declined'
            or (chose is not None and os.path.lexists(chose))  # turned off before
        )

    def counts_declined(self):
        """The person said no to usage data: No thanks to the ask, or the switch turned off."""
        with self.lock:
            return self.counts.state['choice'] == 'off'

    def pay_open(self):
        """Pay summaries have no answer (pay_sharing.PaySharing.undecided) and usage data wasn't
        answered no (counts_declined): after a No thanks, never asked again."""
        return self.pay is not None and not self.counts_declined() and self.pay.undecided()

    def retired(self):
        """Never shows again: nothing is left to ask about."""
        return not (self.counts_open() or self.pay_open())

    def parts(self):
        """What the ask covers now, in PARTS order; empty: nothing to ask. The Mac's own
        conditions, without its turn in line."""
        if (self.collector.history.cache('setup-v1') or {}).get('completed') is not True:
            return ()
        usage = getattr(self.collector, 'usage', None)
        if usage is not None and usage.invitation_eligible():
            return ()  # the usage-sharing invitation is still due: it goes first
        return tuple(
            part
            for part, open_ in (('counts', self.counts_open()), ('pay', self.pay_open()))
            if open_
        )

    def show(self, remote=False):
        """The parts the ask covers while it shows, else ()."""
        if remote or not self.enabled or self.counts.closed:
            return ()
        try:
            parts = self.parts()
            if not parts or one_time_cards.waiting(
                self.collector, 'feature_counts_ask', self.now()
            ):
                return ()
            return parts
        except Exception:
            return ()  # optional: never in the way of the dashboard

    def answer(self, data, remote=False):
        """POST /api/feature-counts {'action': 'answer', 'on', 'for'}: Sure (on) or No thanks
        (off) to the parts the page showed (`for`). Only parts still without an answer change.
        Answered on the Mac only (PermissionError on the phone). Returns the switch's view."""
        if (
            type(data) is not dict
            or set(data) != {'action', 'on', 'for'}
            or data['action'] != 'answer'
            or type(data['on']) is not bool
            or type(data['for']) is not list
            or not 1 <= len(data['for']) <= len(self.PARTS)
            or any(part not in self.PARTS for part in data['for'])
            or len(set(data['for'])) != len(data['for'])
        ):
            raise ValueError('Choose a feature counts action.')
        if remote:
            raise PermissionError('Answer this in BloomGauge on your Mac.')
        on, parts = data['on'], data['for']
        # Before this answer changes feature counts: No thanks to both turns both off, and a
        # stale page's Sure to estimates after a No thanks to usage data changes nothing.
        pay_open = self.pay_open()
        if self.enabled and 'counts' in parts:
            with self.lock:
                if self.counts_open():
                    self.counts.set_on(on)
        if self.enabled and 'pay' in parts and pay_open:
            self.pay.answer(on)
        if self.enabled:
            at = self.now()
            with self.lock:
                self.state = {'closed': True, 'closedAt': at}
            try:
                self.collector.history.cache(ASK_KEY, {'schema': 1, 'answeredAt': at})
            except Exception:
                log.warning('The usage data ask could not save when it was answered')
        return self.counts.view()


# -- the collector's routes -------------------------------------------------------------------


def handle_get(handler, path):
    """GET /api/feature-counts, on the Mac and the phone: the switch, whether the page counts,
    and whether the quiet ask (Ask) shows (`ask`) and what it asks about (`askFor`)."""
    if path != PATH:
        return False
    counts = getattr(handler.collector, 'feature_counts', None)
    if handler.setup_preview or counts is None:
        # The preview keeps and sends nothing, and has no switch.
        handler.respond_json(
            {'available': False, 'on': False, 'counting': False, 'ask': False, 'askFor': []}
        )
    else:
        ask = getattr(handler.collector, 'feature_counts_ask', None)
        parts = ask.show(handler.remote_view) if ask is not None else ()
        handler.respond_json({**counts.view(), 'ask': bool(parts), 'askFor': list(parts)})
    return True


def handle_post(handler):
    """POST /api/feature-counts. The collector has already checked the window's session cookie;
    the phone needs its own Origin. The phone may count and turn it off, never on, and never
    answers the quiet ask."""
    if urlsplit(handler.path).path != PATH:
        return False
    counts = getattr(handler.collector, 'feature_counts', None)
    own = ['https://' + handler.headers.get('Host', '')]
    if (
        counts is None
        or handler.setup_preview
        or not handler.permitted()
        or handler.headers.get_all('X-Bloom-Action', []) != [ACTION]
        or (handler.remote_view and handler.headers.get_all('Origin', []) != own)
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(MAX_REQUEST)
        ask = getattr(handler.collector, 'feature_counts_ask', None)
        if type(data) is dict and data.get('action') == 'answer' and ask is not None:
            handler.respond_json(ask.answer(data, handler.remote_view))  # the quiet ask
        else:
            handler.respond_json(counts.action(data, handler.remote_view))
    except PermissionError:
        handler.respond_json(MAC_ONLY, 403)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Choose a valid feature counts action.'}, 400)
    except Exception as error:
        log.error('Request failed: %s (%s)', PATH, type(error).__name__)
        handler.respond_json({'error': 'Could not save this. Try again.'}, 503)
    return True
