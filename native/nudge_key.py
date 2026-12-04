"""The nudge key, set up in the app (beta 49; Andrew, Oct 1: users never type Terminal commands).

The stall ladder's test request (stall_control.StallControl.nudge) goes through Darkbloom's API,
routed back to this Mac ("X-Darkbloom-Route: self"), once the owner has a Darkbloom API key in the
login Keychain: the item stall_control.api_key reads (service bloom-darkbloom-api-key, account
bloom). That used to take a Terminal command. Control → Now → Nudge key does it instead:

- status: whether a key is saved (an attributes-only Keychain lookup: the key itself is never
  read for it) and the last "Test my Mac" result;
- save: the key, checked loosely (one token of safe characters, not this Mac's own Darkbloom
  login), into that same item with `security add-generic-password -U`. The command goes to
  `security -i` on its standard input, so the key is never on a command line (`ps`); the key is
  then read back the way stall_control reads it, so "saved" means the nudge can use it;
- remove: `security delete-generic-password` on that item;
- test: ONE self-routed test request through StallControl (its in-flight slot, self_route:
  api.darkbloom.dev only, no proxy, no redirect), at most one every TEST_GAP_SECONDS counting the
  ladder's own test requests, only to a model Darkbloom has loaded (never a load), with a plain
  result: worked, Darkbloom said busy, key rejected or network error.

The owner's phone (1.60) may read the status and run Test my Mac (exactly one Origin, this
listener's); saving or removing the key gets 403 there. On the Mac a request without the app
window's session cookie gets 403. The one other caller is the app itself (the menu bar's Test my Mac,
beta 55): its X-Bloom-Native token, checked the way the other native routes check it, stands in
for the cookie on this route only. The key is never returned, logged or kept by BloomGauge (no
attribute, file, event, problem report, diagnostics or usage reporting holds it). It goes only to
the Keychain (through `security`'s standard input) and to api.darkbloom.dev
(stall_control.self_route). Nothing touches the Keychain unless this is the app on this Mac
(real()) or a test replaced the runner.
"""

import copy
import hmac
import logging
import pathlib
import re
import subprocess
import threading
import time
import uuid
from urllib.parse import urlsplit

import stall_control
from model_combinations import members, selection_key
from stall_control import KEYCHAIN_ACCOUNT, KEYCHAIN_SERVICE, SWITCH_PROBE_KIND, USER_TEST_KIND

log = logging.getLogger('bloom.nudge_key')

PATH = '/api/nudge-key'
ACTION = 'nudge-key'  # X-Bloom-Action
SECURITY = '/usr/bin/security'
# Darkbloom's keys are sk-db- + 64 hex characters (older ones eigeninference-…). Loosely: one
# token of these characters, so it can't change the `security -i` line and passes
# stall_control.api_key's own check (no spaces or line breaks, at most 4096 characters).
KEY_SHAPE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{19,255}')
PROVIDER_TOKEN = 'eigeninference-pt-'  # this Mac's Darkbloom login (auth_token), not an API key
NOT_FOUND = 44  # errSecItemNotFound as `security`'s exit status
STATUS_SECONDS = 30  # how long a "saved?" lookup is reused
KEYCHAIN_SECONDS = 60  # a locked Keychain asks for the Mac's password first
# One test request at a time (StallControl's slot), and none within this long of any other
# test request: Darkbloom routes timed work to Macs it measured in the last 2 minutes (PR #1230),
# so a second one sooner adds nothing. The ladder's and B15's requests count as well.
TEST_GAP_SECONDS = 120
TEST_KINDS = (USER_TEST_KIND, 'stall-probe', 'stall-nudge', SWITCH_PROBE_KIND)
TEST_WAIT_SECONDS = 150  # self_route gives up after 90 s; after this the page stops waiting

MAC_ONLY = {'status': 'mac_only', 'error': 'Set up the nudge key in BloomGauge on your Mac.'}
# 1.60 (Andrew, Oct 14: "as much control from the phone as possible"): the owner's phone may run
# Test my Mac; saving or removing the key stays on the Mac (it goes in the Mac's Keychain).
PHONE_ACTIONS = ('test',)
LABELS = {
    'worked': 'Worked',
    'busy': 'Darkbloom said busy',
    'rejected': 'Key rejected',
    'network': 'Network error',
}
REJECTED = (
    'Darkbloom didn’t accept the key. Check that it’s a “My machine only” key from your '
    'Darkbloom account, then save it again.'
)
BUSY = {
    'machine_busy': 'Darkbloom said this Mac is busy. Try again in a few minutes.',
    'no_available_provider': 'Darkbloom doesn’t count this Mac as ready right now.',
    'model_not_loaded': 'Darkbloom’s record of this Mac is out of date.',
    'timeout': 'Darkbloom didn’t send it to this Mac within 90 seconds.',
    'http-429': 'Darkbloom asked BloomGauge to slow down. Try again in a few minutes.',
}


class SaveFailed(Exception):
    """The Keychain didn't take the change (a fixed message: never the key)."""


def result(outcome):
    """(result, sentence) for a test request's outcome (stall_control.self_route's codes)."""
    outcome = outcome if isinstance(outcome, dict) else {}
    code = outcome.get('code')
    if outcome.get('ok'):
        return 'worked', 'Darkbloom sent the test request to this Mac, and it answered.'
    if code == 'no-key':
        return 'rejected', 'No key is saved.'
    if code == 'insufficient':
        return 'rejected', (
            'Darkbloom refused it: the account has too little balance. A “My machine only” key '
            'is free.'
        )
    if code in ('unauthorized', 'invalid_api_key', 'http-401', 'http-402', 'http-403'):
        return 'rejected', REJECTED
    if code == 'unreachable':
        return 'network', 'BloomGauge couldn’t reach Darkbloom. Check the internet connection.'
    return 'busy', BUSY.get(code) or 'Darkbloom didn’t send it to this Mac (%s).' % (
        code if isinstance(code, str) and len(code) <= 40 else 'no answer'
    )


def test_model(raw):
    """The model a test request asks for: one Darkbloom offers and has loaded, else None. A
    request for an unloaded model would make Darkbloom load it (or refuse it under Autopilot)."""
    warm = {m for m in raw.get('warm_models') or [] if isinstance(m, str)}
    offered = members(selection_key(raw.get('advertised_models')))
    return next((m for m in offered if m in warm), None)


class NudgeKey:
    def __init__(self, optimizer, runner=None, clock=time.time):
        self.o = optimizer
        # None: subprocess.run, and only from the app on this Mac (real()). Tests inject one.
        self.runner = runner
        self.clock = clock
        self.lock = threading.Lock()
        self.saved_cache = (None, 0.0)  # (True/False/None, when)
        self.testing = None  # the test asked for: {'id', 'at', 'model'}

    # ---- the Keychain ----------------------------------------------------------------------

    def real(self):
        """Whether the Keychain may be used: an injected runner (tests), or the app itself (the
        optimizer's own runner and this user's home, as StallControl.may_reach_real)."""
        if self.runner is not None:
            return True
        try:
            home = pathlib.Path(self.o.home).resolve() == pathlib.Path.home().resolve()
        except (OSError, RuntimeError, TypeError, AttributeError):
            return False
        return home and getattr(self.o, 'runner', None) is subprocess.run

    def run(self, args, timeout, stdin=None):
        """`security` with fixed arguments; its output is read and dropped, never logged."""
        runner = self.runner or subprocess.run
        return runner(
            args,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def lookup(self):
        """True or False: the item is in the Keychain; None: couldn't tell. Attributes only."""
        try:
            done = self.run(
                [SECURITY, 'find-generic-password', '-a', KEYCHAIN_ACCOUNT, '-s', KEYCHAIN_SERVICE],
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return True if done.returncode == 0 else False if done.returncode == NOT_FOUND else None

    def saved(self, fresh=False):
        now = self.clock()
        with self.lock:
            value, at = self.saved_cache
            if not fresh and value is not None and 0 <= now - at < STATUS_SECONDS:
                return value
        value = self.lookup()
        with self.lock:
            self.saved_cache = (value, now)
        return value

    def save(self, key):
        if not isinstance(key, str):
            raise ValueError('Paste the key, then choose Save.')
        key = key.strip()
        if key.startswith(PROVIDER_TOKEN):
            raise ValueError(
                'That is this Mac’s Darkbloom login, not an API key. Create an API key in your '
                'Darkbloom account and paste it here.'
            )
        if not KEY_SHAPE.fullmatch(key):
            raise ValueError(
                'That doesn’t look like a Darkbloom API key. Copy the whole key (it starts with '
                'sk-db-) and paste it again.'
            )
        if not self.real():
            raise PermissionError('The Keychain is unavailable here.')
        try:
            done = self.run(
                [SECURITY, '-i'],
                timeout=KEYCHAIN_SECONDS,
                stdin='add-generic-password -U -a %s -s %s -w %s\n'
                % (KEYCHAIN_ACCOUNT, KEYCHAIN_SERVICE, key),
            )
            written = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            written = False
        # Saved means the nudge can use it: read back as stall_control reads it.
        stored = stall_control.api_key(self.runner or subprocess.run) if written else None
        same = bool(stored) and hmac.compare_digest(stored.encode(), key.encode())
        with self.lock:
            self.saved_cache = (None, 0.0)
        if not same:
            log.warning('Nudge key: the Keychain did not take the key')
            raise SaveFailed(
                'BloomGauge couldn’t save the key in your Keychain. Make sure the Mac is '
                'unlocked, then try again.'
            )
        log.info('Nudge key: saved in the Keychain')
        return self.status()

    def remove(self):
        if not self.real():
            raise PermissionError('The Keychain is unavailable here.')
        # One item at a time; a copy in another keychain on the search list goes too.
        for _ in range(3):
            try:
                done = self.run(
                    [
                        SECURITY,
                        'delete-generic-password',
                        '-a',
                        KEYCHAIN_ACCOUNT,
                        '-s',
                        KEYCHAIN_SERVICE,
                    ],
                    timeout=KEYCHAIN_SECONDS,
                )
                code = done.returncode
            except (OSError, subprocess.SubprocessError):
                code = None
            if code not in (0, NOT_FOUND) or self.saved(fresh=True) is not True:
                break
        if self.saved(fresh=True) is not False:
            log.warning('Nudge key: the Keychain did not remove the key')
            raise SaveFailed(
                'BloomGauge couldn’t remove the key from your Keychain. Make sure the Mac is '
                'unlocked, then try again.'
            )
        log.info('Nudge key: removed from the Keychain')
        return self.status()

    # ---- "Test my Mac" ---------------------------------------------------------------------

    def last_test(self, account, device):
        """When this Mac's newest test request of any kind went out (opt_events), or None."""
        h = self.o.store.h
        with h.lock:
            row = h.db.execute(
                'SELECT max(at) FROM opt_events WHERE account=? AND device=? AND kind IN (?,?,?,?)',
                (account, device, *TEST_KINDS),
            ).fetchone()
        return row[0] if row and isinstance(row[0], (int, float)) else None

    def next_test(self, now, account=None, device=None):
        """The earliest time the next test may go out, or None (now)."""
        if account is None or device is None:
            with self.o.lock:
                live = self.o.live or {}
                account, device = live.get('account'), live.get('device')
        times = []
        if account and device:
            try:
                times.append(self.last_test(account, device))
            except Exception:
                pass
        with self.lock:
            if self.testing:
                times.append(self.testing['at'])
        times = [t for t in times if isinstance(t, (int, float))]
        if not times:
            return None
        due = max(times) + TEST_GAP_SECONDS
        return due if due > now else None

    def test(self, request_id):
        now = self.clock()
        with self.lock:
            retried = bool(self.testing) and self.testing['id'] == request_id
        if retried:
            return self.status()  # a retried request: the same test, not another
        stall = getattr(self.o, 'stall', None)
        if stall is None or not self.real() or not stall.may_reach_real():
            raise PermissionError('Test requests are unavailable here.')
        if self.saved(fresh=True) is not True:
            raise ValueError('Save a key first.')
        o = self.o
        with o.lock:
            live = copy.deepcopy(o.live) if isinstance(o.live, dict) else {}
            raw = copy.deepcopy(o.raw) if isinstance(o.raw, dict) else {}
            state = o.state if isinstance(o.state, dict) else {}
            busy = bool(state.get('pending') or state.get('requestedModel'))
        account, device = live.get('account'), live.get('device')
        if not account or not device or not raw:
            raise ValueError(
                'BloomGauge hasn’t read Darkbloom’s status on this Mac yet. Try again in a '
                'minute.'
            )
        if (live.get('provider') or {}).get('online') is not True:
            raise ValueError('Darkbloom isn’t running on this Mac. Start it first.')
        if busy:
            raise ValueError('BloomGauge is changing the model. Try again when it finishes.')
        model = test_model(raw)
        if not model:
            raise ValueError(
                'No model is loaded right now, so there’s nothing to test. Try again once '
                'Darkbloom has loaded your model.'
            )
        if self.next_test(now, account, device):
            raise ValueError(
                'BloomGauge sent Darkbloom a test request in the last 2 minutes. Try again in a '
                'minute or two.'
            )
        def started():
            # The slot is this test's: the last result goes, so the next one is its own.
            with stall.lock:
                stall.user_test = None

        with self.lock:
            previous = self.testing
            self.testing = {'id': request_id, 'at': now, 'model': model}
        if not stall.start_nudge(
            account, device, model, raw, [], kind=USER_TEST_KIND, started=started
        ):
            with self.lock:
                self.testing = previous
            raise ValueError('A test request is already on its way. Try again in a minute.')
        log.info('Nudge key: test request started')
        return self.status()

    def test_view(self, now):
        with self.lock:
            testing = copy.deepcopy(self.testing)
        if not testing:
            return None
        stall = self.o.stall
        with stall.lock:
            done = copy.deepcopy(getattr(stall, 'user_test', None))
        if isinstance(done, dict) and isinstance(done.get('at'), (int, float)):
            kind, text = result(done.get('outcome'))
            return {
                'state': 'done',
                'at': done['at'],
                'model': testing['model'],
                'result': kind,
                'label': LABELS[kind],
                'text': text,
            }
        if now - testing['at'] <= TEST_WAIT_SECONDS:
            return {'state': 'sending', 'at': testing['at'], 'model': testing['model']}
        return {
            'state': 'done',
            'at': testing['at'],
            'model': testing['model'],
            'result': 'network',
            'label': LABELS['network'],
            'text': 'No answer came back. Try again in a few minutes.',
        }

    # ---- the page --------------------------------------------------------------------------

    def status(self):
        now = self.clock()
        if not self.real():
            return {'available': False, 'saved': None, 'test': None, 'nextTestAt': None, 'at': now}
        return {
            'available': True,
            'saved': self.saved(),
            'test': self.test_view(now),
            'nextTestAt': self.next_test(now),
            'at': now,
        }

    def action(self, data):
        """{'action': 'save', 'key', 'confirmed': true}, {'action': 'remove', 'confirmed': true}
        or {'action': 'test', 'requestId', 'confirmed': true}. Error messages never quote the
        request."""
        if not isinstance(data, dict) or data.get('confirmed') is not True:
            raise ValueError('Confirm the change first.')
        kind = data.get('action')
        if kind == 'save' and set(data) == {'action', 'confirmed', 'key'}:
            return self.save(data['key'])
        if kind == 'remove' and set(data) == {'action', 'confirmed'}:
            return self.remove()
        if kind == 'test' and set(data) == {'action', 'confirmed', 'requestId'}:
            try:
                request_id = str(uuid.UUID(data['requestId']))
            except (ValueError, TypeError, AttributeError):
                raise ValueError('A valid request ID is required.') from None
            return self.test(request_id)
        raise ValueError('Choose Save, Remove or Test my Mac.')


# ---- the collector's routes -----------------------------------------------------------------


def attach(optimizer):
    """The collector's nudge key (None if it can't start: the rest of the app keeps running)."""
    try:
        return NudgeKey(optimizer)
    except Exception:
        log.exception('The nudge key is unavailable')
        return None


def native_ok(handler):
    """The app's own request on this route (App.swift testMyMac): one X-Bloom-Native header
    holding the collector's native token. Never true on another path or the phone listener."""
    if handler.remote_view or urlsplit(handler.path).path != PATH:
        return False
    token = getattr(getattr(handler.collector, 'reputation', None), 'native_token', '')
    supplied = handler.headers.get_all('X-Bloom-Native', [])
    return (
        isinstance(token, str)
        and bool(token)
        and len(supplied) == 1
        and hmac.compare_digest(supplied[0].encode(), token.encode())
    )


def count_native_test(handler):
    """A test the menu bar started counts as the page's button does (lib/feature-counts.ts
    'action.test_my_mac'); the page counts its own."""
    counts = getattr(handler.collector, 'feature_counts', None)
    if counts is None:
        return
    try:
        counts.record({'action.test_my_mac': 1})
    except Exception:
        log.debug('Feature count skipped', exc_info=True)


def handle_get(handler, path):
    if path != PATH:
        return False
    nudge = getattr(handler.collector, 'nudge_key', None)
    if handler.remote_view and (nudge is None or not handler.permitted()):
        handler.respond_json(MAC_ONLY, 403)
        return True
    if nudge is None or handler.setup_preview:
        handler.respond_json(
            {'available': False, 'saved': None, 'test': None, 'nextTestAt': None, 'at': time.time()}
        )
        return True
    if not handler.session_ok() and not native_ok(handler):
        handler.session_refused()
        return True
    try:
        view = nudge.status()
        if handler.remote_view:
            view['remote'] = True  # the page offers Test my Mac only; the key is set on the Mac
        handler.respond_json(view)
    except Exception as error:
        log.error('Request failed: %s (%s)', path, type(error).__name__)
        handler.respond_json({'error': 'The nudge key is unavailable right now.'}, 503)
    return True


def handle_post(handler):
    """POST /api/nudge-key. The collector has already checked the window's session cookie (or,
    for the app's own menu bar request, its native token: collector.do_POST, native_ok)."""
    path = urlsplit(handler.path).path
    if path != PATH:
        return False
    nudge = getattr(handler.collector, 'nudge_key', None)
    origins = handler.headers.get_all('Origin', [])
    native = native_ok(handler)
    if (
        nudge is None
        or handler.setup_preview
        or not (handler.session_ok() or native)
        or not handler.permitted()
        or len(origins) > 1
        or handler.headers.get_all('X-Bloom-Action', []) != [ACTION]
        # The phone: exactly one Origin, which permitted() already matched to this listener.
        or (handler.remote_view and len(origins) != 1)
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(1024)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    if handler.remote_view and (not isinstance(data, dict) or data.get('action') not in PHONE_ACTIONS):
        handler.respond_json(MAC_ONLY, 403)
        return True
    try:
        answer = nudge.action(data)
        if native and isinstance(data, dict) and data.get('action') == 'test':
            count_native_test(handler)
        handler.respond_json(answer)
    except PermissionError:
        handler.send_error(403)
    except (ValueError, SaveFailed) as error:
        handler.respond_json({'error': str(error)}, 400 if isinstance(error, ValueError) else 503)
    except Exception as error:
        # The type only: a message could quote what was sent.
        log.error('Request failed: %s (%s)', path, type(error).__name__)
        handler.respond_json({'error': 'The nudge key is unavailable right now.'}, 503)
    return True
