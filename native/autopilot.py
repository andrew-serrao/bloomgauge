"""Darkbloom Autopilot (provider v0.9.15+): who owns this Mac's models, read leniently from
daemon-state.json and provider.toml, plus the refusals every `darkbloom` command path shares.

Public-safe: imports no Guardian module. Facts: work/autopilot-2026-10-01/SHIPPED.md (d-inference
v0.9.15, file:line there); plan: BG-GAP.md §3 "Contract between slices".

- Enrolled = provider.toml `[backend.model_autopilot]` has enabled + consent_recorded + a revision
  + 1..256 selected models, and `[coordinator] private_only` is not true (ModelAutopilotSettings
  .hasConsent, ProviderLoop+AutopilotControl.swift:8-10). The CLI refuses `start --model` from
  that config alone, even with the daemon down (StartCommand+Autopilot.swift:18-20), so the
  command guard follows the config; daemon-state's `autopilot.enabled` is the same test, used
  when the config can't be read. Older providers ignore the section, so it counts only when the
  daemon writes a snapshot or reports version >= 0.9.15.
- The snapshot: daemon-state `autopilot_state` from 0.9.16 (DaemonState+Coding.swift:16,83; a
  0.9.15 watchdog can't decode the old key), `autopilot` on 0.9.15 (DaemonStateFile.swift:83).
  0.9.16 also stopped refusing `start --model` while enrolled (it stays enrolled, rewrites
  enabled_models and the revision, then drains and restarts), so BloomGauge's own guard is what
  keeps automatic model commands off an enrolled Mac.
- Phase: daemon-state `autopilot_phase` (off / waiting / shadow / active / transitioning /
  recovering / paused; ProviderLoop+AutopilotControl.swift:29-35), else derived from the
  snapshot. Only active and transitioning move models; shadow and waiting keep Darkbloom's own
  idle policy; paused freezes residency; recovering finishes an accepted command.
- Darkbloom 0.9.15's CLI can't read its own daemon-state (d-inference PR #1305), so every
  `start`, `restart`, `stop` and `switch` needs --force, which BloomGauge never sends: no CLI
  command at all on 0.9.15 (DarkbloomCantTakeCommands, BK Guardian's wording).
- Darkbloom's update lock (1.64): `start`, `stop` and `restart` take it for their drain and
  `switch` for its whole run (ServiceDrain.swift:23, SwitchCommand.swift:52), as do Darkbloom's
  own update and watchdog. A command that finds it held exits with lockBusy before changing
  anything (DarkbloomBusy). It is a kernel lock, so its holder is always a live process: `stop
  --force` takes the same lock and can't break it, and BloomGauge just tries again later.
"""

import json, math, pathlib, re, time

from model_combinations import default_config_path

try:  # Python 3.11+ (the app's bundled runtime); the development Python 3.9 has none
    import tomllib
except ImportError:
    tomllib = None

PHASES = ('off', 'waiting', 'shadow', 'active', 'transitioning', 'recovering', 'paused')
# Darkbloom 0.9.17's `waiting_inventory` (ProviderLoop+AutopilotControl.swift:41,53): still
# enrolled (provider.toml keeps consent) but its snapshot says enabled=false until `darkbloom
# autopilot models` refreshes the inventory; ordinary selected-model serving goes on, no lease.
# For BloomGauge that is `waiting`, and the Mac counts as enrolled.
PHASE_ALIASES = {'waiting_inventory': 'waiting'}
# owner: who decides which models are resident now (None: not enrolled, nothing running).
OWNERS = {
    'active': 'autopilot',
    'transitioning': 'autopilot',
    'recovering': 'autopilot',
    'unknown': 'autopilot',  # enrolled, a phase this reader doesn't know: hands off
    'shadow': 'darkbloom',
    'waiting': 'darkbloom',
    'paused': 'frozen',
}
AUTOPILOT_VERSION = (0, 9, 15)  # the first provider with Autopilot (and the snapshot)
# Darkbloom versions whose CLI can't take commands from other apps (guardian_budget
# CLI_BROKEN_VERSIONS): 0.9.15's DaemonStateFile.read() fails on its own `observe_only` key.
CLI_BROKEN_VERSIONS = frozenset({'0.9.15'})
CANT_TAKE_TEXT = (
    'Darkbloom %s can’t take commands from other apps. 0.9.16 fixes this and installs '
    'automatically.'
)
# daemon-state is rewritten every few seconds by a running daemon (SHIPPED §7a: < 90 s).
STALE_SECONDS = 90
# After BloomGauge's own Turn off, the config's word wins over a daemon still saying enrolled
# for this long (it re-reads provider.toml within a tick; Guardian, Oct 8).
OWN_DISABLE_SECONDS = 60
STDERR_BYTES = 2048  # how much of a refused command's stderr classify() reads
REASONS = {
    'demand': 'demand is up',
    'bootstrap': 'first model for this Mac',
    'protected_floor': 'keeping enough Macs warm',
    'idle_surplus': 'no demand for an hour',
}
# Darkbloom's refusals (provider-swift, v0.9.15): StartCommand+Autopilot.swift:19 (gone in 0.9.16),
# ServiceDrain.swift:28, SwitchCommand.swift:77, ProviderLoop+ModelSwitch.swift:13.
# 0.9.18: `start --model` with Autopilot consent checks the models against Autopilot's verified
# inventory (StartModelSelection.swift:23).
ENROLLED_TEXTS = (
    'use --no-autopilot with --model',
    'autopilot advertises downloaded network models',
    'could not all be verified for autopilot',
)
DRAIN_TEXTS = (
    'does not expose graceful-drain control',
    'no fresh live provider identity',
    'cannot confirm the running provider identity',  # ServiceDrain.swift:33
)
# Darkbloom's update lock held by another process (UpdateProcessLock.swift:47-52): the CLI prints
# `Error: lockBusy(reason: "another update operation owns the lock (pid N, operation)", ...)`.
LOCK_TEXTS = ('lockbusy', 'another update operation owns the lock')
# What holds it, by its operation name (provider-swift, Oct 22), in plain words.
LOCK_HOLDERS = {
    'provider-lifecycle': 'another start, stop or restart',
    'provider-model-switch': 'a model switch',
    'background-auto-update': 'its automatic update',
    'update': 'an update',
    'manual-install': 'an update',
    'watchdog-recovery': 'its watchdog',
    'watchdog-recovery-after-stale-owner': 'its watchdog',
    'watchdog-health': 'its watchdog',
}
CHOICES = ['disable', 'keep']  # a refused user action: turn Autopilot off, or keep it
# No Terminal commands for the user (Andrew, Oct 1 19:25): BloomGauge's Autopilot card shows it
# and has Turn off.
CARD = 'See the Autopilot card in Models.'


class ExternalChange(Exception):
    """The provider changed under a BloomGauge command (optimizer.ExternalChange; defined here
    so this module stays a leaf, optimizer re-exports it)."""


class NothingSent(ExternalChange):
    """A change seen before a warm-up sent anything (a failed launchctl or settings read)."""


class AutopilotOwns(NothingSent, ValueError):
    """Refused before anything was sent: Darkbloom Autopilot owns this Mac's model selection
    (enrolled, any phase), or an Autopilot command is still running. Never a failure: no
    failure event, block, lastSwitchFailure or Manager auto-off. Also a ValueError, so a user
    path's refusal reaches the page as one (collector.respond_refusal; payload() has the code)."""

    code = 'autopilot'

    def __init__(self, message=None, phase=None, running=False):
        self.phase = phase
        self.running = bool(running)
        self.choices = [] if running else list(CHOICES)
        super().__init__(message or refusal_text(phase, running))

    def payload(self):
        return {'code': self.code, 'phase': self.phase, 'choices': list(self.choices),
                'error': str(self)}  # fmt: skip


class DarkbloomCantTakeCommands(NothingSent, ValueError):
    """Refused before anything was sent: this Darkbloom's CLI can't take commands without
    --force (0.9.15), which BloomGauge never sends."""

    code = 'darkbloom-0.9.15'

    def __init__(self, version='0.9.15', message=None):
        self.version = version
        super().__init__(message or CANT_TAKE_TEXT % (version or '0.9.15'))

    def payload(self):
        return {'code': self.code, 'version': self.version, 'error': str(self)}


class DarkbloomBusy(NothingSent, ValueError):
    """Refused before anything was sent: another process held Darkbloom's update lock (its own
    update or watchdog, or another start, stop, restart or switch). Never a failure, like the two
    above: no failure record, no hold on the model, and BloomGauge never forces it. `operation`:
    the holder's operation name, when Darkbloom gave it."""

    code = 'darkbloom-busy'

    def __init__(self, operation=None, message=None):
        self.operation = operation
        super().__init__(
            message
            or 'Darkbloom was busy with %s, so it took no command from BloomGauge. Nothing changed.'
            % LOCK_HOLDERS.get(operation, 'another task')
        )

    def payload(self):
        return {'code': self.code, 'operation': self.operation, 'error': str(self)}


# Every refusal a `darkbloom` command path catches: nothing was sent, never a failed command.
REFUSED = (AutopilotOwns, DarkbloomCantTakeCommands, DarkbloomBusy)


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def version_text(raw):
    """daemon-state's provider version as '0.9.15' (no leading v), or None."""
    version = raw.get('version') if isinstance(raw, dict) else None
    if not isinstance(version, str) or not version.strip():
        return None
    return version.strip().lstrip('vV')


def version_tuple(text):
    match = re.match(r'(\d+)\.(\d+)\.(\d+)', text) if isinstance(text, str) else None
    return tuple(int(v) for v in match.groups()) if match else None


def cant_take_commands(raw):
    """The running Darkbloom's version when its CLI can't take commands (0.9.15), else None."""
    version = version_text(raw)
    return version if version in CLI_BROKEN_VERSIONS else None


# -- provider.toml ------------------------------------------------------------------------


def config_file(raw, home, options, now=None):
    """The provider.toml Darkbloom reads: `--config` in the launch options, else the path a
    daemon writing now reports, else ConfigManager's default (manager.config_path)."""
    options = list(options or ())
    paths = [options[i + 1] for i, v in enumerate(options[:-1]) if v in ('--config', '-c')]
    if paths:
        return pathlib.Path(paths[0]).expanduser()
    reported = raw.get('config_path') if isinstance(raw, dict) else None
    if (
        isinstance(reported, str)
        and reported.startswith('/')
        and reported.endswith('.toml')
        and not stale(raw, now)
        and pathlib.Path(reported).is_file()
    ):
        return pathlib.Path(reported)
    return default_config_path(home)


def read_config(raw, home, options, now=None):
    """provider.toml as a dict; None when it is missing or can't be read or parsed."""
    if home is None:
        return None
    try:
        text = config_file(raw, home, options, now).read_text()
    except (OSError, ValueError, TypeError):
        # Missing counts as unknown too: the daemon may have read another file than the one
        # found here, so its own word decides.
        return None
    try:
        data = parse_toml(text)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def parse_toml(text):
    """tomllib when there is one, else a small reader for the TOML Darkbloom writes (tables,
    dotted keys, strings, booleans, numbers, arrays over several lines, inline tables).
    The small reader also gets a turn when tomllib refuses the file: strict TOML 1.0 rejects a
    dotted key and a header for the same table, which a hand-edited provider.toml can have."""
    if tomllib is not None:
        try:
            return tomllib.loads(text)
        except tomllib.TOMLDecodeError:
            pass
    return _Toml(text).document()


ESCAPES = {'"': '"', '\\': '\\', 'n': '\n', 't': '\t', 'r': '\r', 'b': '\b', 'f': '\f'}


class _Toml:
    def __init__(self, text):
        self.s, self.i = text, 0

    def peek(self, n=1):
        return self.s[self.i : self.i + n]

    def spaces(self):
        while self.i < len(self.s) and self.s[self.i] in ' \t':
            self.i += 1

    def blank(self):
        """Spaces, newlines and comments."""
        while self.i < len(self.s):
            c = self.s[self.i]
            if c in ' \t\r\n':
                self.i += 1
            elif c == '#':
                while self.i < len(self.s) and self.s[self.i] != '\n':
                    self.i += 1
            else:
                return

    def end_of_line(self):
        self.spaces()
        if self.peek() == '#':
            while self.i < len(self.s) and self.s[self.i] != '\n':
                self.i += 1
        if self.i < len(self.s) and self.s[self.i] not in '\r\n':
            raise ValueError('unexpected text at %d' % self.i)

    def document(self):
        root = table = {}
        while True:
            self.blank()
            if self.i >= len(self.s):
                return root
            if self.peek(2) == '[[':
                self.i += 2
                path = self.key(']')
                if self.peek(2) != ']]':
                    raise ValueError('bad array of tables')
                self.i += 2
                parent = self.descend(root, path[:-1])
                items = parent.setdefault(path[-1], [])
                if not isinstance(items, list):
                    raise ValueError('not an array of tables')
                table = {}
                items.append(table)
            elif self.peek() == '[':
                self.i += 1
                path = self.key(']')
                if self.peek() != ']':
                    raise ValueError('bad table')
                self.i += 1
                table = self.descend(root, path)
            else:
                path = self.key('=')
                if self.peek() != '=':
                    raise ValueError('expected =')
                self.i += 1
                self.assign(table, path, self.value())
            self.end_of_line()

    @staticmethod
    def descend(table, path):
        for part in path:
            nxt = table.setdefault(part, {})
            if isinstance(nxt, list) and nxt and isinstance(nxt[-1], dict):
                nxt = nxt[-1]
            if not isinstance(nxt, dict):
                raise ValueError('key is not a table')
            table = nxt
        return table

    def assign(self, table, path, value):
        self.descend(table, path[:-1])[path[-1]] = value

    def key(self, stop):
        """A dotted key (bare or quoted parts) up to `stop`."""
        parts = []
        while True:
            self.spaces()
            c = self.peek()
            if c in ('"', "'"):
                parts.append(self.string())
            else:
                start = self.i
                while self.i < len(self.s) and (self.s[self.i].isalnum() or self.s[self.i] in '_-'):
                    self.i += 1
                if self.i == start:
                    raise ValueError('bad key')
                parts.append(self.s[start : self.i])
            self.spaces()
            if self.peek() == '.':
                self.i += 1
                continue
            if self.peek() != stop[0]:
                raise ValueError('bad key end')
            return parts

    def string(self):
        quote = self.peek()
        if self.peek(3) == quote * 3:
            end = self.s.find(quote * 3, self.i + 3)
            if end < 0:
                raise ValueError('open string')
            text = self.s[self.i + 3 : end]
            self.i = end + 3
            return text[1:] if text.startswith('\n') else text
        self.i += 1
        out = []
        while True:
            if self.i >= len(self.s) or self.s[self.i] == '\n':
                raise ValueError('open string')
            c = self.s[self.i]
            self.i += 1
            if c == quote:
                return ''.join(out)
            if c == '\\' and quote == '"':
                e = self.peek()
                self.i += 1
                if e in ESCAPES:
                    out.append(ESCAPES[e])
                elif e in ('u', 'U'):
                    n = 4 if e == 'u' else 8
                    out.append(chr(int(self.s[self.i : self.i + n], 16)))
                    self.i += n
                else:
                    raise ValueError('bad escape')
            else:
                out.append(c)

    def value(self):
        self.spaces()
        c = self.peek()
        if c in ('"', "'"):
            return self.string()
        if self.s.startswith('true', self.i):
            self.i += 4
            return True
        if self.s.startswith('false', self.i):
            self.i += 5
            return False
        if c == '[':
            self.i += 1
            items = []
            while True:
                self.blank()
                if self.peek() == ']':
                    self.i += 1
                    return items
                items.append(self.value())
                self.blank()
                if self.peek() == ',':
                    self.i += 1
                elif self.peek() != ']':
                    raise ValueError('bad array')
        if c == '{':
            self.i += 1
            table = {}
            self.spaces()
            if self.peek() == '}':
                self.i += 1
                return table
            while True:
                path = self.key('=')
                self.i += 1
                self.assign(table, path, self.value())
                self.spaces()
                if self.peek() == ',':
                    self.i += 1
                elif self.peek() == '}':
                    self.i += 1
                    return table
                else:
                    raise ValueError('bad inline table')
        start = self.i
        while self.i < len(self.s) and self.s[self.i] not in ' \t\r\n,]}#':
            self.i += 1
        token = self.s[start : self.i]
        if not token:
            raise ValueError('missing value')
        plain = token.replace('_', '')
        try:
            return int(plain, 0) if plain[:2].lower() in ('0x', '0o', '0b') else int(plain)
        except ValueError:
            pass
        try:
            return float(plain)
        except ValueError:
            return token  # a date or time: kept as text


def has_consent(section):
    """ModelAutopilotSettings.hasConsent (ModelAutopilotSettings.swift:28-31)."""
    if not isinstance(section, dict):
        return False
    selected, revision = section.get('selected_models'), section.get('revision')
    return bool(
        section.get('enabled') is True
        and section.get('consent_recorded') is True
        and isinstance(revision, str)
        and revision
        and isinstance(selected, list)
        and 1 <= len(selected) <= 256
        and all(isinstance(m, str) and m and len(m.encode('utf-8')) <= 256 for m in selected)
    )


def _models(value):
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out = []
    for item in value:
        if isinstance(item, str) and item and item not in out:
            out.append(item)
    return out


# -- BloomGauge's own Turn off -------------------------------------------------------------

_own_disable = {}  # {'revision', 'at'} of the provider.toml BloomGauge's Turn off saved


def note_own_disable(revision, now=None):
    """BloomGauge's Turn off saved provider.toml with this revision (autopilot_view)."""
    if isinstance(revision, str) and revision:
        _own_disable.update(revision=revision, at=time.time() if now is None else now)


def own_disable_recent(section, now=None):
    """The config's Autopilot section is the one BloomGauge's own Turn off just saved (within
    OWN_DISABLE_SECONDS): a daemon still saying enrolled is catching up."""
    now = time.time() if now is None else now
    revision = section.get('revision') if isinstance(section, dict) else None
    at = _own_disable.get('at')
    return bool(
        revision
        and revision == _own_disable.get('revision')
        and finite(at)
        and -5 < now - at < OWN_DISABLE_SECONDS
    )


# -- daemon-state -------------------------------------------------------------------------


def stale(raw, now=None):
    """daemon-state isn't being written now (no daemon, or one that stopped writing)."""
    now = time.time() if now is None else now
    written = raw.get('written_at') if isinstance(raw, dict) else None
    return not (finite(written) and -5 < now - written < STALE_SECONDS)


SNAPSHOT_KEYS = ('autopilot_state', 'autopilotState', 'autopilot')


def snapshot_of(raw):
    """daemon-state's Autopilot snapshot (a dict; a bare bool in PR #936's draft), else None."""
    raw = raw if isinstance(raw, dict) else {}
    for key in SNAPSHOT_KEYS:
        value = raw.get(key)
        if isinstance(value, (dict, bool)):
            return value
    return None


def daemon_phase(raw, snapshot):
    """The daemon's own phase word, else one derived from its snapshot, else None."""
    phase = raw.get('autopilot_phase', raw.get('autopilotPhase'))
    if isinstance(phase, str) and phase.strip():
        phase = phase.strip().lower()
        phase = PHASE_ALIASES.get(phase, phase)
        return phase if phase in PHASES else 'unknown'
    if isinstance(snapshot, dict):
        if snapshot.get('active_command_id') or snapshot.get('activeCommandId'):
            return 'transitioning' if snapshot.get('active') is True else 'recovering'
        if snapshot.get('enabled') is not True:
            return 'off'
        if snapshot.get('paused') is True:
            return 'paused'
        if snapshot.get('observe_only', snapshot.get('observeOnly')) is True:
            return 'shadow'
        return 'active' if snapshot.get('active') is True else 'waiting'
    if isinstance(snapshot, bool):
        return 'waiting' if snapshot else 'off'
    return None


def residents(snapshot):
    """[{model, residentSeconds, idleSeconds, gb}] from `resident_models` (0.9.15's dicts, or
    the plain model ids of PR #936's draft)."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    rows = snapshot.get('resident_models', snapshot.get('residentModels'))
    out = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, str) and row:
            out.append({'model': row, 'residentSeconds': None, 'idleSeconds': None, 'gb': None})
            continue
        if not isinstance(row, dict):
            continue
        model = row.get('model_id', row.get('modelId', row.get('model')))
        if not isinstance(model, str) or not model:
            continue

        def number(*keys):
            for k in keys:
                if finite(row.get(k)):
                    return row[k]
            return None

        out.append({
            'model': model,
            'residentSeconds': number('resident_seconds', 'residentSeconds'),
            'idleSeconds': number('idle_seconds', 'idleSeconds'),
            'gb': number('resident_gb', 'residentGb', 'weights_gb', 'weightsGb'),
        })  # fmt: skip
    return out


def operation(raw, snapshot):
    """The Autopilot command now running, or the last one: {reason, target, releasing,
    elapsedMs, commandId, status ('running', or started/succeeded/failed)}, else None."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    op = raw.get('autopilot_operation', raw.get('autopilotOperation'))
    running = snapshot.get('active_command_id', snapshot.get('activeCommandId'))
    last = snapshot.get('last_command_id', snapshot.get('lastCommandId'))
    if not isinstance(op, dict) and not running:
        return None
    op = op if isinstance(op, dict) else {}
    elapsed = op.get('elapsed_ms', op.get('elapsedMs'))
    status = snapshot.get('last_command_status', snapshot.get('lastCommandStatus'))
    status = 'running' if running else status
    command = running if isinstance(running, str) and running else last
    return {
        'reason': op.get('reason') if isinstance(op.get('reason'), str) else None,
        'target': op.get('target') if isinstance(op.get('target'), str) else None,
        'releasing': _models(op.get('releasing')),
        'elapsedMs': elapsed if finite(elapsed) else None,
        'commandId': command if isinstance(command, str) and command else None,
        'status': status if isinstance(status, str) else None,
    }  # fmt: skip


# -- the state ----------------------------------------------------------------------------


def state(raw, home=None, options=(), now=None, version=None):
    """Who owns this Mac's models now. `raw`: daemon-state.json as read (may be stale or {});
    `home`: the user's home (provider.toml); `options`: the launch options (`--config`);
    `version`: the installed Darkbloom's version when daemon-state can't say (setup).

    Returns {enrolled, configEnrolled, configConsent (the section's consent even where it isn't
    counted: no snapshot and no version), daemonEnrolled, phase, owner, selected, pinned, resident,
    operation, savedSelection, version, cantTakeCommands (a live 0.9.15 daemon), stale, paused,
    privateOnly, source, commandRunning}. phase is None below 0.9.15; owner is 'autopilot'
    (active, transitioning, recovering, or a command running), 'darkbloom' (shadow, waiting),
    'frozen' (paused) or None (not enrolled)."""
    raw = raw if isinstance(raw, dict) else {}
    now = time.time() if now is None else now
    old = stale(raw, now)
    text = version_text(raw) or version_text({'version': version})
    snapshot = snapshot_of(raw)
    has_snapshot = snapshot is not None
    phase_key = raw.get('autopilot_phase', raw.get('autopilotPhase'))
    supports = bool(
        has_snapshot
        or (isinstance(phase_key, str) and phase_key.strip())
        or (version_tuple(text) or (0,)) >= AUTOPILOT_VERSION
    )

    config = read_config(raw, home, options, now)
    backend = config.get('backend') if isinstance(config, dict) else None
    backend = backend if isinstance(backend, dict) else {}
    section = backend.get('model_autopilot')
    section = section if isinstance(section, dict) else {}
    coordinator = config.get('coordinator') if isinstance(config, dict) else None
    private = isinstance(coordinator, dict) and coordinator.get('private_only') is True
    saved = _models(backend.get('enabled_models')) or _models(backend.get('model'))

    config_enrolled = None
    consent = None  # the section's consent, counted or not (setup without daemon-state)
    if config is not None:
        consent = bool(has_consent(section) and not private)
        config_enrolled = bool(supports and consent)
    daemon_enrolled = None
    inventory_wait = isinstance(phase_key, str) and phase_key.strip().lower() in PHASE_ALIASES
    if supports and has_snapshot:
        daemon_enrolled = inventory_wait or (
            snapshot.get('enabled') is True if isinstance(snapshot, dict) else bool(snapshot)
        )
    elif supports and isinstance(phase_key, str) and phase_key.strip():
        daemon_enrolled = phase_key.strip().lower() not in ('off', 'disabled', 'none')
    # Enrolled when the config says so, or a daemon writing now says so: 0.9.18 checks
    # `start --model` against Autopilot's own inventory, and a daemon can run Autopilot from
    # another config than the one read here (M5 Ultra report, Oct 8). The config alone decides
    # for OWN_DISABLE_SECONDS after BloomGauge's own Turn off, while the daemon catches up; the
    # daemon's word alone when the config can't be read.
    if config_enrolled:
        enrolled, source = True, 'config'
    elif daemon_enrolled and not old and not (
        config_enrolled is False and own_disable_recent(section, now)
    ):
        enrolled, source = True, 'daemon'
    elif config_enrolled is not None:
        enrolled, source = False, 'config'
    else:
        enrolled = bool(daemon_enrolled)
        source = 'daemon' if daemon_enrolled is not None else None

    live_snapshot = snapshot if isinstance(snapshot, dict) and not old else {}
    running_id = live_snapshot.get('active_command_id', live_snapshot.get('activeCommandId'))
    if not supports:
        phase = None
    elif not old and (has_snapshot or isinstance(phase_key, str)):
        phase = daemon_phase(raw, snapshot)
        if phase in ('transitioning', 'recovering') or running_id:
            phase = phase if phase in ('transitioning', 'recovering') else (
                'transitioning' if live_snapshot.get('active') is True else 'recovering'
            )
        elif enrolled and phase in (None, 'off'):
            phase = 'paused' if section.get('paused') is True else 'waiting'  # not picked up yet
        elif not enrolled and phase not in (None, 'off'):
            phase = 'off'  # BloomGauge just turned it off: the daemon catches up
    elif enrolled:
        # No daemon writing now: what it will be when it runs (no lease yet, or paused).
        paused_flag = section.get('paused') if config_enrolled is not None else (
            snapshot.get('paused') if isinstance(snapshot, dict) else None
        )
        phase = 'paused' if paused_flag is True else 'waiting'
    else:
        phase = 'off'
    running = phase in ('transitioning', 'recovering')
    owner = OWNERS.get(phase) if (enrolled or running) else None
    if phase == 'unknown' and not enrolled:
        owner = None

    def pick(*values):
        for value in values:
            models = _models(value)
            if models:
                return models
        return []

    selected = pick(
        live_snapshot.get('selected_models'), section.get('selected_models') if enrolled else None
    )
    pins = pick(live_snapshot.get('pinned_models'))
    if not pins and enrolled:
        pins = pick(section.get('pinned_models'))
        model = backend.get('model')
        if isinstance(model, str) and model and model not in pins:
            pins = pins + [model]  # always pinned (ProviderLoop+Autopilot.swift:14-18)
    paused = bool(phase == 'paused')
    return {
        'enrolled': bool(enrolled),
        'configEnrolled': config_enrolled,
        'configConsent': consent,
        'daemonEnrolled': daemon_enrolled,
        'phase': phase,
        'owner': owner,
        'selected': selected,
        'pinned': pins,
        'resident': residents(live_snapshot) if live_snapshot else [],
        'operation': operation(raw, live_snapshot) if not old and supports else None,
        'savedSelection': saved or None,
        'version': text,
        # A live 0.9.15 daemon: a dead one needs no drain control (ServiceDrain.swift:26-35).
        'cantTakeCommands': bool(text in CLI_BROKEN_VERSIONS and not old),
        'stale': old,
        'paused': paused,
        'privateOnly': bool(private),
        'source': source,
        'commandRunning': bool(running),
    }


def blocks_models(st):
    """No model command (`start --model`, `switch`) may go out: enrolled in any phase, or an
    Autopilot command still running."""
    st = st if isinstance(st, dict) else {}
    return bool(st.get('enrolled') or st.get('commandRunning') or st.get('owner') == 'autopilot')


def refusal(st, model_change=True):
    """The NothingSent error a `darkbloom` command must raise instead of running now, or None.
    `model_change`: `start --model`/`switch` (refused while enrolled); False for `darkbloom
    restart`/`stop`, which keep enrollment (refused only while a command runs, or on 0.9.15)."""
    st = st if isinstance(st, dict) else {}
    if st.get('cantTakeCommands'):
        return DarkbloomCantTakeCommands(st.get('version') or '0.9.15')
    if st.get('commandRunning'):
        return AutopilotOwns(phase=st.get('phase'), running=True)
    if model_change and blocks_models(st):
        return AutopilotOwns(phase=st.get('phase'))
    if st.get('phase') == 'unknown':  # enrolled, a phase this reader doesn't know: hands off
        return AutopilotOwns(phase='unknown', running=True)
    return None


def refusal_text(phase, running=False):
    if running and phase == 'unknown':
        return (
            'Darkbloom Autopilot is on, but what it is doing can’t be read right now, so '
            'BloomGauge sent nothing. %s' % CARD
        )
    if running:
        return (
            'Darkbloom Autopilot is changing the models on this Mac. BloomGauge sent nothing '
            'and waits until it finishes.'
        )
    # Only 'active' says Autopilot chooses: in shadow (Darkbloom's test) and waiting it moves no
    # models; what holds in every enrolled phase is that Darkbloom takes no model changes then.
    if phase == 'active':
        lead = 'Darkbloom Autopilot manages which models are loaded on this Mac, so'
    elif phase == 'paused':
        lead = 'Darkbloom Autopilot is paused on this Mac, so'
    elif phase == 'shadow':
        lead = (
            'Darkbloom Autopilot is on for this Mac. It moves no models yet (Darkbloom is still '
            'testing it), but while it’s on'
        )
    elif phase == 'waiting':
        lead = 'Darkbloom Autopilot is on for this Mac. It moves no models yet, but while it’s on'
    else:
        lead = 'Darkbloom Autopilot is on for this Mac, so'
    return (
        '%s Darkbloom won’t accept model changes and BloomGauge sent none. To choose a '
        'model yourself, turn Autopilot off on the Autopilot card in Models, or keep it.' % lead
    )


def payload(error):
    """The JSON body for a refused user action ({code, ...}), or None for other errors."""
    return error.payload() if isinstance(error, REFUSED) else None


def user_refusal(st, model_change=True):
    """refusal() as the JSON a user path returns up front ({code: 'autopilot', phase, choices,
    error} or {code: 'darkbloom-0.9.15', error}), else None."""
    return payload(refusal(st, model_change))


# -- words --------------------------------------------------------------------------------


def operation_words(op):
    """Why Autopilot is moving models, in plain words; None without a known reason."""
    reason = op.get('reason') if isinstance(op, dict) else op
    return REASONS.get(reason) if isinstance(reason, str) else None


def words(st):
    """One sentence for the phase (None below 0.9.15)."""
    st = st if isinstance(st, dict) else {}
    phase = st.get('phase')
    n = len(st.get('selected') or [])
    models = '%d downloaded model%s' % (n, '' if n == 1 else 's') if n else 'its downloaded models'
    if phase is None:
        return None
    if phase == 'off':
        return 'Darkbloom Autopilot is off on this Mac.'
    if phase == 'shadow':
        return (
            'Darkbloom Autopilot trial (shadow): it watches %s and records what it would '
            'change. Nothing moves yet; your models and idle setting still apply.' % models
        )
    if phase == 'waiting':
        return (
            'Darkbloom Autopilot is on but not active yet: it moves no models, and your idle '
            'setting still applies.'
        )
    if phase == 'active':
        return 'Darkbloom Autopilot manages which of %s are loaded.' % models
    if phase == 'transitioning':
        op = st.get('operation') or {}
        why = operation_words(op)
        target = op.get('target')
        if target and why:
            return 'Darkbloom Autopilot is loading %s: %s.' % (target, why)
        if target:
            return 'Darkbloom Autopilot is loading %s.' % target
        return 'Darkbloom Autopilot is changing the loaded models.'
    if phase == 'recovering':
        return 'Darkbloom Autopilot is finishing a model change.'
    if phase == 'paused':
        return 'Darkbloom Autopilot is paused: models stay as they are.'
    return 'Darkbloom Autopilot is on; its state can’t be read right now.'


# -- refused commands ---------------------------------------------------------------------


def classify(stderr):
    """A refused `darkbloom` command's stderr (its first 2 KB; never logged or reported) as
    'autopilot-enrolled' (start --model while enrolled), 'switch-busy' (switch while enrolled or
    a command runs), 'drain-control' (0.9.15's decode bug: no drain control / no live identity),
    'lock-busy' (another process held Darkbloom's update lock) or None."""
    if isinstance(stderr, (bytes, bytearray)):
        stderr = bytes(stderr[:STDERR_BYTES]).decode('utf-8', 'replace')
    if not isinstance(stderr, str):
        return None
    text = ' '.join(stderr[:STDERR_BYTES].lower().split())
    if any(t in text for t in ENROLLED_TEXTS):
        return 'autopilot-enrolled'
    if 'autopilot owns model selection' in text:
        return 'switch-busy'
    if any(t in text for t in DRAIN_TEXTS):
        return 'drain-control'
    if any(t in text for t in LOCK_TEXTS):
        return 'lock-busy'
    return None


def lock_holder(stderr):
    """The operation that held Darkbloom's update lock, from a lockBusy refusal's stderr
    ("... owns the lock (pid 812, background-auto-update)"), or None."""
    if isinstance(stderr, (bytes, bytearray)):
        stderr = bytes(stderr[:STDERR_BYTES]).decode('utf-8', 'replace')
    if not isinstance(stderr, str):
        return None
    found = re.search(r'owns the lock \(pid \d+, ([a-z0-9_.-]{1,64})\)', stderr[:STDERR_BYTES])
    return found.group(1) if found else None


def classified(stderr, st=None):
    """classify() as the NothingSent error to raise instead of the CLI's own failure, or None.
    'drain-control' names 0.9.15 only when that is the version (or unknown)."""
    code = classify(stderr)
    st = st if isinstance(st, dict) else {}
    if code in ('autopilot-enrolled', 'switch-busy'):
        return AutopilotOwns(phase=st.get('phase'))
    if code == 'lock-busy':
        return DarkbloomBusy(lock_holder(stderr))
    if code == 'drain-control':
        version = st.get('version')
        if version in (None, *CLI_BROKEN_VERSIONS):
            return DarkbloomCantTakeCommands(version or '0.9.15')
        return DarkbloomCantTakeCommands(
            version,
            'Darkbloom %s refused the command: it can’t confirm its own state, and BloomGauge '
            'never forces it. Nothing was changed.' % version,
        )
    return None


def unsafe_argv(argv):
    """A flag BloomGauge must never send: --autopilot / --no-autopilot (--no-autopilot
    un-enrolls) or --force (cancels accepted work). Returns the flag, else None."""
    for arg in list(argv or [])[1:]:
        if not isinstance(arg, str) or not arg.startswith('-'):
            continue
        flag = arg.split('=', 1)[0].lower()
        if 'autopilot' in flag or flag == '--force':
            return arg
    return None


def snapshot_json(st):
    """The state as compact JSON (diagnostics)."""
    return json.dumps(st, sort_keys=True, separators=(',', ':'))
