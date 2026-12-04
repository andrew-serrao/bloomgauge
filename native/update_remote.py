"""The phone's view of this Mac's update: "An update is waiting on this Mac" and Install now.

GET /api/update/install (the Mac and the owner's phone; the caller checked permitted()) says
whether a downloaded update waits (update_guard.NativeUpdateState.phone_view). POST, on the
owner's phone only, asks for Install now: refused at once with the hard holds' plain words (a
model switch, warm-up, queued switch or provider command; BloomGauge closing; another update
check), otherwise kept until the app's next state (once a minute while an update waits), whose
reply hands it over once. The app then runs Install Update Now, the same path as the Mac's
own, whose safety check still decides at restart. Every other update action stays on the Mac
(its App updates panel and menus, through the native bridge).
"""

import logging
from urllib.parse import urlsplit

from update_guard import UpdateBlocked

log = logging.getLogger('bloom.update_remote')

PATH = '/api/update/install'
ACTION = 'update-install'  # X-Bloom-Action
NOTHING_WAITING = 'No update is waiting on this Mac.'


def _state(handler):
    return getattr(handler.collector, 'update_state', None)


def handle_get(handler, path):
    if path != PATH:
        return False
    state = _state(handler)
    if state is None or handler.setup_preview:
        handler.send_error(404)
        return True
    try:
        handler.respond_json(state.phone_view(handler.remote_view))
    except Exception as error:
        handler.request_failed(path, error)
    return True


def handle_post(handler):
    """POST /api/update/install {"action": "install"}: the owner's phone (permitted(): owner
    identity and Origin), this route's X-Bloom-Action and the exact Origin. The Mac's page uses
    its own Install Update Now (403 here)."""
    path = urlsplit(handler.path).path
    if path != PATH:
        return False
    state = _state(handler)
    origins = handler.headers.get_all('Origin', [])
    if (
        state is None
        or handler.setup_preview
        or not handler.remote_view
        or not handler.permitted()
        or origins != ['https://' + handler.headers.get('Host', '')]
        or handler.headers.get_all('X-Bloom-Action', []) != [ACTION]
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(64)
        if data != {'action': 'install'}:
            raise ValueError('Invalid request.')
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    try:
        asked = state.ask_install(handler.collector.optimizer.update_guard)
    except UpdateBlocked as error:
        handler.respond_json(
            {**state.phone_view(True), 'code': error.reason, 'error': str(error)}, 409
        )
        return True
    except Exception as error:
        log.error('Request failed: %s (%s)', path, type(error).__name__)
        handler.respond_json({'error': 'Your Mac could not be asked. Try again in a moment.'}, 503)
        return True
    if not asked:
        handler.respond_json(
            {**state.phone_view(True), 'code': 'nothing-waiting', 'error': NOTHING_WAITING}, 409
        )
        return True
    log.info('The phone asked this Mac to install its waiting update.')
    handler.respond_json(state.phone_view(True))
    return True
