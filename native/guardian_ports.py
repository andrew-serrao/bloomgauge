"""Guardian B13: another app on a port Darkbloom uses, or another AI server beside it (private).

Read-only and notify-only: it names the app, it never quits, signals or reconfigures it.

What Darkbloom's provider listens on (the public d-inference source, provider-swift, read Sep 30
at d2a7b6431; high confidence):
- The background service listens on no local port. It dials Darkbloom's network out (wss on
  port 443). `[backend] port` (8100) is only printed by `darkbloom status`; nothing binds it.
- `darkbloom start --local-endpoint [--port N]` adds a local OpenAI-style endpoint (127.0.0.1:8000
  unless --port says otherwise; the launch agent carries the flags). When another app holds that
  port only the endpoint fails: the provider logs that serving for the network "is unaffected"
  (ProviderLoop+LocalEndpoint.swift). Code 'port_in_use', for that local link only.
- 11434 is Ollama's default port, never Darkbloom's. Darkbloom's own `darkbloom doctor` warns
  ("competing inference") when something listens there: another model server shares this Mac's
  unified memory and graphics chip and "can reduce usable RAM / deroute paid work". Code
  'other_ai_app'. The Sep 29 #providers report (quitting Ollama brought paid work back) fits
  this, not a port clash. 1234 (LM Studio's server) is counted only when LM Studio holds it.

Bounded cost: one `lsof -nP -w +c 0 -iTCP:<port>... -sTCP:LISTEN -Fpcn` (2 s timeout; tens of
ms) and, for a port lsof didn't list, one loopback connect (0.25 s timeout; lsof sees only this
user's processes, so an app run by another user is found this way, unnamed). At most once every
CHECK_SECONDS, and only when a caller needs it: the Why screen's report, while Darkbloom runs,
and for the AI ports only while it isn't earning (see ports_needed). A timeout, a missing lsof
or a refusal reads as 'unknown', never as a conflict. The listener that is Darkbloom itself (by
name, or daemon-state's pid) is never a conflict.
"""

import logging
import math
import re
import socket
import subprocess
import threading
import time

log = logging.getLogger('bloom.guardian.ports')

LSOF = '/usr/sbin/lsof'
LSOF_TIMEOUT = 2.0
CONNECT_TIMEOUT = 0.25
CHECK_SECONDS = 180
VERDICT_FRESH = 150  # guardian_verdict refreshes every 60 s (guardian_release_guard's limit)
OLLAMA_PORT = 11434
LMSTUDIO_PORT = 1234
LOCAL_ENDPOINT_PORT = 8000  # darkbloom start --local-endpoint without --port
# Ports another local AI server listens on by default: {port: (its app, names that count)}.
# None: any listener but Darkbloom counts (11434 is Ollama's API port, served only by Ollama or
# an Ollama-compatible model server).
AI_PORTS = {
    OLLAMA_PORT: ('Ollama', None),
    LMSTUDIO_PORT: ('LM Studio', ('lm studio', 'lms', 'lm-studio', 'lmstudio')),
}
# Process names shown as the app's own name.
NAMES = {'ollama': 'Ollama', 'lm studio': 'LM Studio', 'lms': 'LM Studio', 'lm-studio': 'LM Studio'}
# The verdict's codes where Darkbloom isn't paying this Mac for work (guardian_verdict).
NOT_EARNING = ('base_only', 'not_eligible')
CODES = ('port_in_use', 'other_ai_app')
NAME_LIMIT = 40
PORT_FIELD = re.compile(r':(\d{1,5})$')


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def is_darkbloom(name):
    return isinstance(name, str) and name.strip().lower().startswith('darkbloom')


def app_name(command):
    """A process name as shown: the app's own name when known, else the name itself (printable,
    short). None for nothing usable. Never a path or arguments: lsof's `c` field is the name."""
    if not isinstance(command, str):
        return None
    name = ''.join(ch for ch in command.strip() if ch.isprintable())[:NAME_LIMIT].strip()
    if not name:
        return None
    return NAMES.get(name.lower(), name)


def parse_lsof(text):
    """`lsof -Fpcn` output → [{'pid', 'command', 'port'}], one per listening socket."""
    out, pid, command = [], None, None
    for line in (text or '').splitlines():
        if not line:
            continue
        field, value = line[0], line[1:]
        if field == 'p':
            pid = int(value) if value.isdigit() else None
            command = None
        elif field == 'c':
            command = value
        elif field == 'n':
            match = PORT_FIELD.search(value.strip())
            if match and pid is not None:
                out.append({'pid': pid, 'command': command, 'port': int(match.group(1))})
    return out


def local_endpoint_port(args):
    """The port of Darkbloom's local endpoint from the launch agent's arguments, or None when it
    isn't on. `--local` alone (serving only this Mac, never the network) doesn't count."""
    if not isinstance(args, list):
        return None
    args = [str(a) for a in args]
    if '--local-endpoint' not in args:
        return None
    port = LOCAL_ENDPOINT_PORT
    for i, arg in enumerate(args):
        value = None
        if arg == '--port' and i + 1 < len(args):
            value = args[i + 1]
        elif arg.startswith('--port='):
            value = arg.split('=', 1)[1]
        if value is not None:
            port = int(value) if value.isdigit() and 0 < int(value) < 65536 else None
    return port


def verdict_code(verdict, now):
    """guardian_verdict's latest code without computing one; None when it isn't running or its
    result is stale (as guardian_release_guard.verdict_now reads it)."""
    result = getattr(verdict, 'result', None) if verdict is not None else None
    if not isinstance(result, dict) or not isinstance(result.get('verdict'), dict):
        return None
    at = result.get('at', result['verdict'].get('at'))
    if not finite(at) or not -5 <= now - at <= VERDICT_FRESH:
        return None
    code = result['verdict'].get('code')
    if code == 'base_only' and (result['verdict'].get('quiet') or {}).get('normal') is True:
        return 'normal_quiet'  # b53: within the model's normal quiet, as earning: no AI ports
    return code if isinstance(code, str) else None


def ports_needed(running, code, local_port):
    """The ports worth a look now. Nothing while Darkbloom isn't running (the screen names that
    first). Darkbloom's local endpoint port whenever it's on. The AI ports only while this Mac
    isn't earning ('base_only', 'not_eligible') or the verdict is missing: someone running Ollama
    on a Mac that earns fine is never told about it."""
    if not running:
        return ()
    ports = []
    if local_port:
        ports.append(local_port)
    if code is None or code in NOT_EARNING:
        ports += [p for p in AI_PORTS if p not in ports]
    return tuple(ports)


def conflicts(listeners, reachable, local_port, own_pids=()):
    """What the listeners mean for Darkbloom: [{'code', 'name', 'port'}]. `listeners` from
    parse_lsof; `reachable`: ports lsof didn't list but a connect found (another user's app,
    unnamed). Darkbloom's own listener (its name or pid) is never a conflict."""
    own = {p for p in own_pids if isinstance(p, int)}
    found, seen = [], set()

    def add(code, name, port):
        if (code, port) not in seen:
            seen.add((code, port))
            found.append({'code': code, 'name': name, 'port': port})

    for item in listeners:
        port, name = item['port'], app_name(item['command'])
        if item['pid'] in own or is_darkbloom(item['command']):
            continue
        if port == local_port:
            add('port_in_use', name, port)
        elif port in AI_PORTS:
            app, names = AI_PORTS[port]
            if names is None:
                add('other_ai_app', name or app, port)
            elif (item['command'] or '').strip().lower() in names:
                add('other_ai_app', app, port)
    for port in reachable:
        if port == local_port:
            add('port_in_use', None, port)
        elif port in AI_PORTS and AI_PORTS[port][1] is None:
            add('other_ai_app', AI_PORTS[port][0], port)
    return found


class PortCheck:
    """check(now, ports, local_port, own_pids) → the facts the report sends, cached
    CHECK_SECONDS per set of ports:
    {'at', 'state': 'clear' | 'found' | 'unknown', 'conflicts': [...], 'localPort'}.
    `run` and `connect` are subprocess.run and socket.create_connection in the app; tests pass
    fakes (never Andrew's live processes)."""

    def __init__(self, run=None, connect=None, clock=time.time):
        self.run = run or subprocess.run
        self.connect = connect or socket.create_connection
        self.clock = clock
        self.lock = threading.Lock()
        self.cached, self.key = None, None

    def check(self, now, ports, local_port=None, own_pids=()):
        ports = tuple(ports)
        if not ports:
            return None
        key = (ports, local_port, tuple(sorted(p for p in own_pids if isinstance(p, int))))
        with self.lock:
            c = self.cached
            if c is not None and self.key == key and 0 <= now - c['at'] < CHECK_SECONDS:
                return c
            value = self.read(now, ports, local_port, own_pids)
            self.cached, self.key = value, key
            return value

    def read(self, now, ports, local_port, own_pids):
        listeners = self.lsof(ports)
        if listeners is None:
            return {'at': now, 'state': 'unknown', 'conflicts': [], 'localPort': local_port}
        listed = {item['port'] for item in listeners}
        reachable = [p for p in ports if p not in listed and self.listening(p)]
        found = conflicts(listeners, reachable, local_port, own_pids)
        return {
            'at': now,
            'state': 'found' if found else 'clear',
            'conflicts': found,
            'localPort': local_port,
        }

    def lsof(self, ports):
        """The listeners on `ports`, or None when lsof can't say (timeout, missing, refused)."""
        args = [LSOF, '-nP', '-w', '+c', '0']
        args += ['-iTCP:%d' % p for p in ports]
        args += ['-sTCP:LISTEN', '-Fpcn']
        try:
            result = self.run(args, capture_output=True, text=True, timeout=LSOF_TIMEOUT)
        except (OSError, subprocess.SubprocessError, ValueError):
            log.debug('lsof unavailable', exc_info=True)
            return None
        stdout = result.stdout if isinstance(result.stdout, str) else ''
        stderr = result.stderr if isinstance(result.stderr, str) else ''
        if result.returncode == 0:
            return [item for item in parse_lsof(stdout) if item['port'] in ports]
        if result.returncode == 1 and not stdout.strip() and not stderr.strip():
            return []  # lsof's "nothing matched"
        return None

    def listening(self, port):
        """Something accepts on 127.0.0.1:port (connected, then closed at once: no bytes)."""
        try:
            conn = self.connect(('127.0.0.1', port), timeout=CONNECT_TIMEOUT)
        except OSError:
            return False
        try:
            conn.close()
        except OSError:
            pass
        return True
