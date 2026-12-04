"""Agents on this Mac (More › Settings › Let your agent make changes): let the owner's own
agent, through the bundled MCP server (agent_mcp.py), make the same few changes the owner's
phone can, and nothing else.

- Off by default. Turning it on in the window (POST /api/agent-access, the window's cookie)
  writes a random key to `agent-key` in the data folder, readable by this Mac account only
  (0600). Turning it off deletes the file and forgets the key at once.
- A change carrying `X-Bloom-Agent: <key>` stands in for the window's cookie only for the
  actions in ALLOWED: the Manager on or off, run Recommended, choose a model, and a normal
  Darkbloom restart (through the stall ladder's own budget). Never stop serving, force a
  restart, install or remove Darkbloom, phone access, sharing, support or updates. Every such
  change still goes through the same route and checks as the window's.
- At most CHANGES_PER_HOUR model choices and restarts and SETTINGS_PER_HOUR Manager changes an
  hour, so a looping agent can't keep Darkbloom restarting. A change refused before anything
  happened (4xx, or a restart the stall ladder declined) is given back; a failure still counts.
- Each agent change writes agent.request to the Activity log: what it asked, the model it
  named, and whether it was taken (ok), refused or failed.
- Never on the phone listener or in the setup preview. GET /api/agent-access (the Mac only)
  says whether it is on and where the key file is, never the key itself."""

import hmac
import io
import json
import os
import pathlib
import secrets
import sys
import threading
import time
from urllib.parse import urlsplit

import bloom_events

PATH = '/api/agent-access'
HEADER = 'X-Bloom-Agent'
KEY_FILE = 'agent-key'
BODY_MAX = 4096
CHANGES_PER_HOUR = 2
SETTINGS_PER_HOUR = 6
# route -> (its X-Bloom-Action, {action: control.request "what", or None for a refresh})
ALLOWED = {
    '/api/optimizer/control': (
        'optimizer',
        {
            'set-automatic': 'manager',
            'follow-recommended': 'follow',
            'restart-darkbloom': 'restart',
            'refresh': None,
        },
    ),
    '/api/model-control': ('manual-model', {'select': 'change-model', 'refresh': None}),
}
CHANGES = frozenset({'change-model', 'restart'})


def setup_command():
    """The line the Settings row shows to add the bundled server to Claude Code: this app's own
    Python and agent_mcp.py beside this file (docs/AGENT_ACCESS.md)."""
    server = pathlib.Path(__file__).resolve().with_name('agent_mcp.py')
    return f'claude mcp add bloomgauge -- "{sys.executable}" -I -B "{server}"'


class AgentAccess:
    def __init__(self, folder):
        self.path = pathlib.Path(folder) / KEY_FILE if folder else None
        self.lock = threading.Lock()
        self.recent = []  # (monotonic time, what) of changes let through this hour
        self.key = ''
        try:
            if self.path and self.path.is_file():
                key = self.path.read_text().strip()
                self.key = key if len(key) >= 32 else ''
        except OSError:
            self.key = ''

    def view(self):
        return {
            'enabled': bool(self.key),
            'keyPath': str(self.path) if self.path else None,
            'command': setup_command(),
        }

    def set_enabled(self, enabled):
        if self.path is None:
            raise ValueError('Agents are unavailable here.')
        with self.lock:
            if enabled and not self.key:
                key = secrets.token_urlsafe(32)
                temp = self.path.with_name(KEY_FILE + '.tmp')
                fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                with os.fdopen(fd, 'w') as f:
                    f.write(key + '\n')
                os.chmod(temp, 0o600)
                os.replace(temp, self.path)
                self.key = key
            elif not enabled:
                self.key = ''
                self.recent = []
                try:
                    self.path.unlink()
                except FileNotFoundError:
                    pass
        return self.view()

    def matches(self, supplied):
        key = self.key
        return bool(key) and hmac.compare_digest(supplied.encode(), key.encode())

    def admit(self, what, now=None):
        """The entry this change was counted under when it fits the hourly limits (True for a
        refresh, which isn't counted), else None."""
        if what is None:
            return True
        now = time.monotonic() if now is None else now
        with self.lock:
            self.recent = [(t, w) for t, w in self.recent if 0 <= now - t < 3600]
            same = [w for _, w in self.recent if (w in CHANGES) == (what in CHANGES)]
            if len(same) >= (CHANGES_PER_HOUR if what in CHANGES else SETTINGS_PER_HOUR):
                return None
            entry = (now, what)
            self.recent.append(entry)
            return entry

    def refund(self, entry):
        """Give back a counted change that was refused before anything happened (#9): only
        changes that were taken use the hourly limit. A failure (5xx) still counts, since it may
        have been part way through."""
        with self.lock:
            if entry in self.recent:
                self.recent.remove(entry)

    def resets_in(self, what, now=None):
        """Whole minutes until the oldest counted change of this kind leaves the hour."""
        now = time.monotonic() if now is None else now
        with self.lock:
            times = [t for t, w in self.recent if (w in CHANGES) == (what in CHANGES)]
        if not times:
            return 0
        return max(1, -(-int(3600 - (now - min(times))) // 60))


def refused(code, data):
    """True when the route answered without taking the change: a 4xx, or a restart the stall
    ladder declined (200 with restart.ok false and a reason)."""
    if 400 <= code < 500:
        return True
    restart = data.get('restart') if isinstance(data, dict) else None
    return isinstance(restart, dict) and restart.get('ok') is False


def request(handler):
    """For a POST carrying X-Bloom-Agent: (what, model) when it is an allowed agent change with
    the right key, else None. Reads the body and puts it back for the route's own handler."""
    access = getattr(handler.collector, 'agent_access', None)
    supplied = handler.headers.get_all(HEADER, [])
    path = urlsplit(handler.path).path
    if (
        access is None
        or handler.remote_view
        or handler.setup_preview
        or len(supplied) != 1
        or path not in ALLOWED
        or not access.matches(supplied[0])
        or handler.headers.get_all('X-Bloom-Action', []) != [ALLOWED[path][0]]
        or handler.headers.get('Origin')
        or handler.headers.get('Cookie')
    ):
        return None
    try:
        size = int(handler.headers.get('Content-Length', '0'))
        if not 0 < size <= BODY_MAX or len(handler.headers.get_all('Content-Length', [])) != 1:
            return None
        body = handler.rfile.read(size)
        handler.rfile = io.BytesIO(body)
        handler.close_connection = True  # the connection's own stream now holds no more
        data = json.loads(body)
    except (ValueError, OSError):
        return None
    if not isinstance(data, dict) or data.get('action') not in ALLOWED[path][1]:
        return None
    what = ALLOWED[path][1][data['action']]
    model = data.get('model') if isinstance(data.get('model'), str) else None
    return what, model


def answered(what, model, code):
    """Write one agent.request line once the route has answered (log-only)."""
    if what is None:
        return
    result = 'ok' if 200 <= code < 300 else 'refused' if code < 500 else 'failed'
    try:
        bloom_events.emit('agent.request', what=what, model=model, result=result)
    except Exception:  # noqa: BLE001, S110 - log-only, never fails the request
        pass


def handle_get(handler, path):
    if path != PATH:
        return False
    access = getattr(handler.collector, 'agent_access', None)
    if handler.remote_view or handler.setup_preview or access is None:
        handler.send_error(404)
        return True
    handler.respond_json(access.view())
    return True


def handle_post(handler):
    """POST /api/agent-access {'enabled': bool}: the window only (collector.do_POST has checked
    its cookie; an agent's key never reaches here, since ALLOWED doesn't list this route)."""
    if urlsplit(handler.path).path != PATH:
        return False
    access = getattr(handler.collector, 'agent_access', None)
    if (
        access is None
        or handler.remote_view
        or handler.setup_preview
        or handler.headers.get_all('X-Bloom-Action', []) != ['agent-access']
        or handler.headers.get_all('Content-Type', []) != ['application/json']
    ):
        handler.send_error(403)
        return True
    try:
        size = int(handler.headers.get('Content-Length', '0'))
        if not 0 < size <= 256:
            raise ValueError('Invalid request.')
        data = json.loads(handler.rfile.read(size))
        if not isinstance(data, dict) or set(data) != {'enabled'}:
            raise ValueError('Invalid request.')
        if type(data['enabled']) is not bool:
            raise ValueError('Choose on or off.')
        handler.respond_json(access.set_enabled(data['enabled']))
    except ValueError as error:
        handler.respond_json({'error': str(error)}, 400)
    except OSError:
        handler.respond_json({'error': 'Could not save the agent setting.'}, 503)
    return True
