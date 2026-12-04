"""Restart BloomGauge, from the Mac's page or the owner's phone (1.60).

Andrew, Oct 14 (phone items Q1–Q4): a Restart BloomGauge button next to Restart Darkbloom at
the top of Control, on the phone too; it installs a waiting update; it waits for a model change
in progress instead of cutting in; the phone shows "back in about 30 s" and reconnects.

POST /api/app/restart {"action": "restart", "requestId"}: the Mac window (session cookie) or the
owner's phone (permitted(): owner identity and its own Origin, exactly one), with this route's
X-Bloom-Action. The ask is kept for WAIT_SECONDS. While update_guard's hard holds apply (a model
switch, warm-up, queued switch or Darkbloom command; BloomGauge closing; an update check) it
waits and says why. Once they clear:
- an update waits on this Mac: NativeUpdateState.ask_install, the phone's Install now path (the
  app takes it with its next once-a-minute state and runs Install Update Now, whose own safety
  check still decides at restart);
- else: the app's next poll (POST /api/app/restart/native, its X-Bloom-Native token, every few
  seconds) is told to relaunch, once. The app quits and a helper opens it again (App.swift
  relaunchBloomGauge).

Darkbloom is a separate service: restarting BloomGauge doesn't stop it or a request it serves,
so a request in progress is no reason to wait. GET /api/app/restart says where the ask stands.
"""

import hmac
import logging
import threading
import time
import uuid
from urllib.parse import urlsplit

import bloom_events
from update_guard import UpdateBlocked

log = logging.getLogger('bloom.app_restart')

PATH = '/api/app/restart'
NATIVE_PATH = '/api/app/restart/native'
ACTION = 'app-restart'  # X-Bloom-Action, page and app alike
WAIT_SECONDS = 15 * 60  # an ask that can't go ahead in this long lapses, and says so
HANDED_SECONDS = 120  # after the hand-over the page shows "restarting" this long
WAITING = {
    'model-switch': 'Restarts after the model change finishes.',
    'queued-switch': 'Restarts after the queued model change finishes.',
    'model-warmup': 'Restarts after the model check finishes.',
    'provider-command': 'Restarts after the Darkbloom command finishes.',
    'collector-stopping': 'BloomGauge is already restarting.',
}
WAITING_OTHER = 'Restarts after the update check finishes.'
LAPSED = 'BloomGauge didn’t restart: it stayed busy for 15 minutes. Try again.'


class AppRestart:
    def __init__(self, optimizer, update_state, clock=time.monotonic):
        self.o = optimizer
        self.update_state = update_state
        self.clock = clock
        self.lock = threading.Lock()
        self.asked = None  # {'id', 'at', 'source', 'update'}
        self.handed = None  # {'id', 'at', 'update'}: given to the app (or to the update path)
        self.lapsed = None  # the id of an ask that ran out of time

    def hold(self):
        """None, or (reason, plain words) while a restart must wait."""
        guard = getattr(self.o, 'update_guard', None)
        if guard is None:
            return None
        try:
            guard.hard_holds()
        except UpdateBlocked as held:
            return held.reason, WAITING.get(held.reason, WAITING_OTHER)
        return None

    def update_waiting(self):
        try:
            return bool(self.update_state and self.update_state.waiting())
        except Exception:
            return False

    def ask(self, data, source):
        if (
            not isinstance(data, dict)
            or set(data) != {'action', 'requestId'}
            or data.get('action') != 'restart'
        ):
            raise ValueError('Refresh BloomGauge and try again.')
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        if source not in ('mac', 'phone'):
            raise ValueError('Restart BloomGauge from its own window or your phone.')
        now = self.clock()
        with self.lock:
            same = (self.asked and self.asked['id'] == request_id) or (
                self.handed and self.handed['id'] == request_id
            )
            if not same:
                self.asked = {'id': request_id, 'at': now, 'source': source}
                self.lapsed = None
        if not same:
            log.info('Restart BloomGauge asked (%s)', source)
        self.advance()
        return self.view()

    def advance(self):
        """Hands a waiting ask over once nothing holds it; lapses it after WAIT_SECONDS."""
        now = self.clock()
        with self.lock:
            asked = dict(self.asked) if self.asked else None
        if not asked:
            return
        if not 0 <= now - asked['at'] <= WAIT_SECONDS:
            with self.lock:
                if self.asked and self.asked['id'] == asked['id']:
                    self.asked, self.lapsed = None, asked['id']
            log.info('Restart BloomGauge lapsed: still held after %d min', WAIT_SECONDS // 60)
            bloom_events.emit('app.action', what='restart', result='timeout')
            return
        if self.hold():
            return
        update = self.update_waiting()
        if update:
            guard = getattr(self.o, 'update_guard', None)
            try:
                if not self.update_state.ask_install(guard):
                    update = False
            except UpdateBlocked:
                return  # held again: the next look tries once more
        with self.lock:
            if not self.asked or self.asked['id'] != asked['id']:
                return
            self.asked = None
            # The update path takes it from here; a plain relaunch waits for the app's poll.
            self.handed = {'id': asked['id'], 'at': now, 'update': update, 'taken': update}
        log.info('Restart BloomGauge handed over (%s)', 'install the update' if update else 'relaunch')
        bloom_events.emit(
            'app.action', what='update-install' if update else 'restart', result='ok'
        )

    def native(self):
        """The app's poll: {'relaunch': true} once for a plain restart that was handed over."""
        self.advance()
        with self.lock:
            handed = self.handed
            if handed and not handed['taken']:
                handed['taken'] = True
                return {'ok': True, 'relaunch': True}
        return {'ok': True}

    def view(self):
        self.advance()
        now = self.clock()
        hold = None
        with self.lock:
            asked = dict(self.asked) if self.asked else None
            handed = dict(self.handed) if self.handed else None
            lapsed = self.lapsed
        if asked:
            hold = self.hold()
        if asked:
            state, detail = 'waiting', (hold[1] if hold else 'Restarting soon.')
        elif handed and 0 <= now - handed['at'] <= HANDED_SECONDS:
            state, detail = 'restarting', 'Restarting… back in about 30 s.'
        elif lapsed:
            state, detail = 'lapsed', LAPSED
        else:
            state, detail = 'idle', None
        return {
            'state': state,
            'detail': detail,
            'updateWaiting': self.update_waiting(),
            'requestId': (asked or handed or {}).get('id') if state != 'idle' else None,
        }


# ---- the collector's routes -----------------------------------------------------------------


def _restart(handler):
    return getattr(handler.collector, 'app_restart', None)


def handle_get(handler, path):
    if path != PATH:
        return False
    restart = _restart(handler)
    if restart is None or handler.setup_preview or not handler.permitted():
        handler.send_error(404 if restart is None or handler.setup_preview else 403)
        return True
    try:
        handler.respond_json(restart.view())
    except Exception as error:
        handler.request_failed(path, error)
    return True


def native_ok(handler):
    """The app's own poll: this path, the Mac listener, one X-Bloom-Native header holding the
    collector's native token."""
    if handler.remote_view or urlsplit(handler.path).path != NATIVE_PATH:
        return False
    token = getattr(getattr(handler.collector, 'reputation', None), 'native_token', '')
    supplied = handler.headers.get_all('X-Bloom-Native', [])
    return (
        isinstance(token, str)
        and bool(token)
        and len(supplied) == 1
        and hmac.compare_digest(supplied[0].encode(), token.encode())
    )


def handle_post(handler):
    path = urlsplit(handler.path).path
    if path not in (PATH, NATIVE_PATH):
        return False
    restart = _restart(handler)
    if restart is None or handler.setup_preview:
        handler.send_error(404)
        return True
    if handler.headers.get_all('X-Bloom-Action', []) != [ACTION] or not handler.permitted():
        handler.send_error(403)
        return True
    if path == NATIVE_PATH:
        if not native_ok(handler):
            handler.send_error(403)
            return True
        try:
            handler.respond_json(restart.native())
        except Exception as error:
            handler.request_failed(path, error)
        return True
    origins = handler.headers.get_all('Origin', [])
    if not handler.session_ok() or len(origins) > 1 or (handler.remote_view and len(origins) != 1):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(256)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    try:
        handler.respond_json(restart.ask(data, 'phone' if handler.remote_view else 'mac'))
    except ValueError as error:
        handler.respond_json({'error': str(error)}, 400)
    except Exception as error:
        log.error('Request failed: %s (%s)', path, type(error).__name__)
        handler.respond_json({'error': 'Your Mac could not be asked. Try again in a moment.'}, 503)
    return True
