"""Anonymous setup counts (Andrew, Sep 30 2026: "Agreed on all").

A new install's setup screen has one more pre-ticked line in "Keep this Mac earning": "Send
anonymous setup counts". BloomGauge then counts a few setup steps, each at most once per
install (a marker per event, and per reason for a failed check):

- app_first_launch: the setup screen showed, on a new install (never on an update);
- setup_check_passed / setup_check_failed (reason chip, memory, macos or disk): the screen's
  requirement checks;
- setup_agreed: "Agree and set up" was pressed;
- setup_finished: BloomGauge's own setup steps completed: in-app setup installed and verified
  Darkbloom, signed it in, downloaded the model and started it (the Getting ready card's last
  BloomGauge step), or, with no in-app setup ("Agree and open dashboard"), Darkbloom runs a
  model here, signed in. Never waits for Darkbloom's approval or a first serve;
- first_paid_job: this Mac's first paid job after setup (star_prompt's earning-days signal).

Nothing is sent before a press on the setup screen with the box ticked: "Agree and set up" or
"Agree and open dashboard", and, while FLUSH_ON_OTHER_PRIMARY is on, "Open Software Update" or
"Continue" (they only send what is queued and add no event of their own). Until then events
wait in a local queue. Unticked, or turned off in More → Help, nothing more is sent
and the queue is cleared. A Mac that finished setup before this build (an existing install)
never sends anything and never sees the line; nor does the setup preview, nor a test build
(installation.test_build: our own test installs are not new installs).

A request is {"version": <CFBundleShortVersionString>, "events": [{"event"[, "reason"]}]} to
ENDPOINT, 1 to 8 events, at most 4 KB: no IDs, timestamps, hardware or anything else. A 2xx
answer (204 by contract) counted them: their markers are set. 400 (or another 4xx) drops them.
404 (not deployed yet), 408, 429, 5xx, a redirect or no answer keep them: tried again at most
once a day, and an event first tried a week ago or more is dropped. Sending runs only on the
collector's own thread (loop), never in a request or the manager loop.
"""

import copy
import json
import logging
import threading
import time

import installation
import site_post
from setup_manager import running_with_model
from star_prompt import earning_days

log = logging.getLogger('bloom.setup_counts')

ROOT = site_post.ROOT
ENDPOINT = 'https://bloomformac.com/api/setup-counts/v1'  # BK Release's contract, Sep 30
KEY = 'setup-counts-v1'
USER_AGENT = 'BloomSetupCounts/1.0'
TIMEOUT = 10
MAX_BODY = 4096
MAX_EVENTS = 8
EVENTS = (
    'app_first_launch',
    'setup_agreed',
    'setup_check_passed',
    'setup_check_failed',
    'setup_finished',
    'first_paid_job',
)
REASONS = ('chip', 'memory', 'macos', 'disk')
RETRY_SECONDS = site_post.RETRY_SECONDS  # at most one try a day while the site doesn't count them
BUDGET_SECONDS = site_post.BUDGET_SECONDS  # for a week, then the event is dropped
PAID_RECHECK_SECONDS = 600
LOOP_SECONDS = 60
VERSION = site_post.VERSION
# Option (b), Andrew (Sep 30, through BK Main): "Open Software Update" and "Continue" (the
# update-first screen's "Set up on macOS 26 anyway", and the viewer path under 48 GB) also
# send the queued counts, since they too come after the line was shown. False: only "Agree and
# set up" and "Agree and open dashboard" do.
FLUSH_ON_OTHER_PRIMARY = True
# The setup screen's buttons (lib/setup-counts.ts countsButton).
AGREE_BUTTONS = ('agree-setup', 'agree')
OTHER_BUTTONS = ('update', 'continue')


def event_key(event, reason=None):
    """The marker of one event: its name, or name:reason for a failed check."""
    return event if reason is None else '%s:%s' % (event, reason)


KEYS = frozenset(
    [event_key(e) for e in EVENTS if e != 'setup_check_failed']
    + [event_key('setup_check_failed', r) for r in REASONS]
)


def valid_event(event, reason=None):
    if not isinstance(event, str) or event not in EVENTS:
        return False
    if event == 'setup_check_failed':
        return isinstance(reason, str) and reason in REASONS
    return reason is None


def item_key(item):
    return event_key(item['event'], item.get('reason'))


def payload(version, events):
    """The request body exactly as the contract has it: only "version" and "events", 1 to 8
    events, no two with the same event and reason, a reason only (and always) for
    setup_check_failed, at most 4 KB. ValueError otherwise."""
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError('The app version is unreadable.')
    items, seen = [], set()
    for item in events:
        if not isinstance(item, dict) or not valid_event(item.get('event'), item.get('reason')):
            raise ValueError('Unknown setup count.')
        key = item_key(item)
        if key in seen:
            raise ValueError('The same count twice in one request.')
        seen.add(key)
        entry = {'event': item['event']}
        if item.get('reason') is not None:
            entry['reason'] = item['reason']
        items.append(entry)
    if not 1 <= len(items) <= MAX_EVENTS:
        raise ValueError('A request carries 1 to 8 counts.')
    body = json.dumps(
        {'version': version, 'events': items}, separators=(',', ':'), allow_nan=False
    ).encode('utf-8')
    if len(body) > MAX_BODY:
        raise ValueError('The request is too large.')
    return body


# The app's version and its one POST, shared with anonymous feature counts (site_post.py).
app_version = site_post.app_version
_NoRedirect = site_post.NoRedirect


def _transport(url, body, headers, timeout):
    """One POST, by the rules of the app's other bloomformac.com senders (usage_reporting,
    support_reports): a fixed address, normal system TLS validation, no proxy, no redirects,
    and no response body read. Returns the HTTP status; raises when there is no answer. Never
    log response bodies, headers or raw errors."""
    if url != ENDPOINT or not isinstance(body, bytes) or len(body) > MAX_BODY:
        raise ValueError('Invalid setup counts request.')
    return site_post.post(url, body, headers, timeout, USER_AGENT)


def _time(value):
    return value if type(value) in (int, float) and 0 <= value < 1e11 else None


def new_install():
    return {
        'schema': 1,
        'eligible': True,
        'on': True,  # pre-ticked on the setup screen
        'released': False,  # a ticked press on the setup screen came (nothing is sent before)
        'queue': [],
        'sent': [],
        'dropped': [],
        'retryAt': None,
    }


def existing_install():
    return {'schema': 1, 'eligible': False}


def clean(value):
    """The saved state, checked. ValueError when it can't be trusted (then nothing is sent)."""
    if (
        type(value) is not dict
        or value.get('schema') != 1
        or type(value.get('eligible')) is not bool
    ):
        raise ValueError('Invalid setup counts state.')
    if not value['eligible']:
        return existing_install()
    if type(value.get('on')) is not bool or type(value.get('released')) is not bool:
        raise ValueError('Invalid setup counts state.')
    markers = {}
    for name in ('sent', 'dropped'):
        items = value.get(name)
        if type(items) is not list:
            raise ValueError('Invalid setup counts state.')
        markers[name] = sorted({k for k in items if isinstance(k, str) and k in KEYS})
    done = set(markers['sent']) | set(markers['dropped'])
    queue, seen = [], set()
    for item in value.get('queue') if type(value.get('queue')) is list else []:
        if type(item) is not dict or not valid_event(item.get('event'), item.get('reason')):
            continue
        key = item_key(item)
        if key in seen or key in done:
            continue
        seen.add(key)
        queue.append(
            {
                'event': item['event'],
                'reason': item.get('reason'),
                'firstTry': _time(item.get('firstTry')),
            }
        )
    return {
        'schema': 1,
        'eligible': True,
        'on': value['on'],
        'released': value['released'],
        'queue': queue,
        'sent': markers['sent'],
        'dropped': markers['dropped'],
        'retryAt': _time(value.get('retryAt')),
    }


class SetupCounts:
    """One per collector. `enabled` False (the setup preview), or a test build
    (installation.test_build): nothing is kept or sent, and neither the setup screen's line nor
    the switch shows. `network_enabled` False: events may queue, nothing is sent. Tests inject
    `transport` (url, body, headers, timeout) -> status, `now` and `version`."""

    def __init__(
        self, history, enabled=True, network_enabled=True, transport=None, now=None, version=None
    ):
        self.h = history
        self.enabled = enabled is True and not installation.test_build()
        self.network_enabled = network_enabled is True
        self.transport = transport or _transport
        self.now = now or time.time
        self.version = app_version() if version is None else version
        self.lock = threading.RLock()
        self.sending = threading.Lock()
        self.wake = threading.Event()
        self.closed = False
        self.paid_checked = None
        self.state = existing_install()
        if not self.enabled:
            return
        try:
            saved = history.cache(KEY)
            if saved is None:
                # First run of a build with setup counts. Only a Mac still at the setup screen is
                # a new install; one that finished setup on an earlier build never counts.
                setup = history.cache('setup-v1') or {}
                saved = new_install() if setup.get('completed') is False else existing_install()
                history.cache(KEY, saved)
            self.state = clean(saved)
        except Exception:
            log.warning('Setup counts are off for this launch: their state could not be read')
            self.state = existing_install()

    # -- state --------------------------------------------------------------------------

    def available(self):
        """This install counts: a new install, and neither the setup preview nor a test build."""
        with self.lock:
            return self.enabled and self.state['eligible'] is True

    def view(self):
        """GET /api/setup-counts: whether the line and the switch show, and their tick."""
        with self.lock:
            available = self.available()
            return {'available': available, 'on': available and self.state['on'] is True}

    def setup_done(self):
        setup = self.h.cache('setup-v1') or {}
        return setup.get('completed') is True, setup.get('completedAt')

    def _save(self):
        self.h.cache(KEY, copy.deepcopy(self.state))

    def _queued(self, key):
        return any(item_key(item) == key for item in self.state['queue'])

    def _queue(self, event, reason=None):
        """Queue one event under the lock; False when this install doesn't count it now, or it
        is queued, sent or dropped already. Nothing is sent from here."""
        state = self.state
        if self.closed or not self.available() or state['on'] is not True:
            return False
        key = event_key(event, reason)
        if key in state['sent'] or key in state['dropped'] or self._queued(key):
            return False
        state['queue'].append({'event': event, 'reason': reason, 'firstTry': None})
        return True

    def record(self, event, reason=None):
        if not valid_event(event, reason):
            raise ValueError('Unknown setup count.')
        with self.lock:
            added = self._queue(event, reason)
            if added:
                self._save()
            released = self.state.get('released') is True
        if added and released:
            self.wake.set()
        return added

    def _turn_off(self):
        self.state.update(on=False, queue=[], retryAt=None)

    def set_on(self, on):
        """The setting itself: the setup screen's box, or the switch in More → Help.
        Off: nothing more is sent and the queue is cleared. On after setup (More) is the
        person's own choice, so counts go from then on; on the setup screen they still wait
        for a press."""
        if type(on) is not bool:
            raise ValueError('Choose on or off.')
        with self.lock:
            if not self.available():
                return self.view()
            if on:
                self.state['on'] = True
                if self.setup_done()[0]:
                    self.state['released'] = True
            else:
                self._turn_off()
            self._save()
            view = self.view()
        self.wake.set()
        return view

    def press(self, button, on):
        """A press on the setup screen, with the box as it was. Ticked: "Agree and set up"
        ('agree-setup', which adds setup_agreed) and "Agree and open dashboard" ('agree') send
        what is queued; "Open Software Update" ('update') and "Continue" ('continue') do too
        only with FLUSH_ON_OTHER_PRIMARY, and add nothing. Unticked: off, queue cleared."""
        if button not in AGREE_BUTTONS + OTHER_BUTTONS or type(on) is not bool:
            raise ValueError('Unknown setup button.')
        with self.lock:
            if not self.available():
                return self.view()
            if not on:
                self._turn_off()
            else:
                self.state['on'] = True
                if button == 'agree-setup':
                    self._queue('setup_agreed')  # in the same request as what waited for it
                if button in AGREE_BUTTONS or FLUSH_ON_OTHER_PRIMARY:
                    self.state['released'] = True
            self._save()
            view = self.view()
        self.wake.set()
        return view

    def checks(self, data):
        """The setup screen's requirement checks: {'passed': True} or {'failed': [reasons]}.
        Only while the setup screen shows (setup not finished)."""
        if set(data) == {'action', 'passed'} and data['passed'] is True:
            events = [('setup_check_passed', None)]
        elif (
            set(data) == {'action', 'failed'}
            and type(data['failed']) is list
            and 1 <= len(data['failed']) <= len(REASONS)
            and all(isinstance(r, str) and r in REASONS for r in data['failed'])
            and len(set(data['failed'])) == len(data['failed'])
        ):
            events = [('setup_check_failed', r) for r in data['failed']]
        else:
            raise ValueError('Unknown setup check result.')
        if self.setup_done()[0]:
            return self.view()
        for event, reason in events:
            self.record(event, reason)
        return self.view()

    def action(self, data, remote=False):
        """POST /api/setup-counts. {'action': 'set', 'on'}, {'action': 'press', 'button', 'on'}
        or {'action': 'checks', 'passed' | 'failed'}. From the phone, only turning it off.
        PermissionError for anything else from the phone."""
        if type(data) is not dict:
            raise ValueError('Choose a setup counts action.')
        kind = data.get('action')
        if kind == 'set' and set(data) == {'action', 'on'} and type(data['on']) is bool:
            if remote and data['on']:
                raise PermissionError('Turn this on in BloomGauge on your Mac.')
            return self.set_on(data['on'])
        if remote:
            raise PermissionError('Setup is on the Mac.')
        if kind == 'press' and set(data) == {'action', 'button', 'on'}:
            return self.press(data['button'], data['on'])
        if kind == 'checks':
            return self.checks(data)
        raise ValueError('Choose a setup counts action.')

    # -- the collector's thread -------------------------------------------------------------

    def observe(self, collector):
        """setup_finished and first_paid_job, from what the collector already knows. Both only
        after setup finished on this install."""
        with self.lock:
            if self.closed or not self.available() or self.state['on'] is not True:
                return
            done = set(self.state['sent']) | set(self.state['dropped'])
            wanted = [
                e
                for e in ('setup_finished', 'first_paid_job')
                if e not in done and not self._queued(e)
            ]
        if not wanted:
            return
        finished, since = self.setup_done()
        if not finished:
            return
        if 'setup_finished' in wanted and self.setup_finished(collector):
            self.record('setup_finished')
        if 'first_paid_job' in wanted:
            mono = time.monotonic()
            if self.paid_checked is not None and mono - self.paid_checked < PAID_RECHECK_SECONDS:
                return
            self.paid_checked = mono
            if self.paid(collector, _time(since) or 0):
                self.record('first_paid_job')

    @staticmethod
    def setup_finished(collector):
        """BloomGauge's own setup steps are complete (FUNNEL-SPEC; BK Main, Sep 30): in-app
        setup's install, sign-in, download and start (darkbloom_setup.own_steps_done), or, with
        no in-app setup (Darkbloom already ran: "Agree and open dashboard"), Darkbloom runs a
        model on this Mac, signed in. Not Darkbloom's approval, not a first serve."""
        setup = getattr(collector, 'darkbloom_setup', None)
        if setup is not None and setup.own_steps_done():
            return True
        with collector.lock:
            provider = dict((collector.snapshot or {}).get('provider') or {})
        return running_with_model(provider) and collector.darkbloom_card.signed_in()

    @staticmethod
    def paid(collector, since):
        """This Mac was paid for inference work at or after `since` (no amount kept)."""
        with collector.optimizer.lock:
            live = collector.optimizer.live or {}
            account, device = live.get('account', ''), live.get('device', '')
        if not account or account != collector.account:
            return False
        return earning_days(collector.optimizer.store, account, device, since, limit=1) > 0

    def tick(self, now=None):
        """Send what is due: at most one request. Returns its status (None: nothing sent, or no
        answer). Only the collector's own thread (loop) and tests call it."""
        if not self.sending.acquire(blocking=False):
            return None
        try:
            return self._tick(self.now() if now is None else now)
        finally:
            self.sending.release()

    def _tick(self, now):
        with self.lock:
            state = self.state
            if (
                self.closed
                or not self.available()
                or state['on'] is not True
                or state['released'] is not True
                or not state['queue']
                or not self.network_enabled
                or self.version is None
            ):
                return None
            if state['retryAt'] is not None and state['retryAt'] > now + RETRY_SECONDS:
                state['retryAt'] = now + RETRY_SECONDS  # the clock was set back
                self._save()
            if state['retryAt'] is not None and now < state['retryAt']:
                return None
            keep = []
            for item in state['queue']:
                if item['firstTry'] is not None and item['firstTry'] > now:
                    item['firstTry'] = now
                if item['firstTry'] is not None and now - item['firstTry'] >= BUDGET_SECONDS:
                    state['dropped'] = sorted(set(state['dropped']) | {item_key(item)})
                else:
                    keep.append(item)
            state['queue'] = keep
            if not keep:
                state['retryAt'] = None
                self._save()
                return None
            batch = keep[:MAX_EVENTS]
            body = payload(self.version, batch)
            keys = {item_key(item) for item in batch}
            for item in batch:
                if item['firstTry'] is None:
                    item['firstTry'] = now
            state['retryAt'] = now + RETRY_SECONDS  # until an answer says otherwise
            self._save()
        try:
            status = self.transport(
                ENDPOINT, body, {'Content-Type': 'application/json'}, TIMEOUT
            )
            status = status if type(status) is int else None
        except Exception:
            status = None
        with self.lock:
            state = self.state
            if not state['eligible']:
                return status
            answer = site_post.outcome(status)
            counted = answer == site_post.COUNTED
            rejected = answer == site_post.REFUSED
            if counted or rejected:
                name = 'sent' if counted else 'dropped'
                state[name] = sorted(set(state[name]) | keys)
                state['queue'] = [item for item in state['queue'] if item_key(item) not in keys]
                state['retryAt'] = None
            elif state['queue']:
                log.info(
                    'Setup counts not counted yet (%s); trying again in a day',
                    status or 'no answer',
                )
            self._save()
            more = counted and bool(state['queue'])
        if more:
            self.wake.set()  # more than 8 waited: the rest go next
        return status

    def loop(self, collector, stop):
        """The collector's setup counts thread: observe and send, then wait a minute or until a
        press or a new count wakes it. An install that doesn't count has nothing to do."""
        if not self.available():
            return
        while not stop.is_set() and not self.closed:
            self.wake.clear()
            try:
                self.observe(collector)
                self.tick()
            except Exception:
                log.exception('Setup counts failed')
            self.wake.wait(LOOP_SECONDS)

    def close(self):
        self.closed = True
        self.wake.set()
