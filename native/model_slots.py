"""Models held at once (beta 51; user JMe, Oct 2): Darkbloom's `[backend] max_model_slots`, set in
the app.

Why. Darkbloom keeps at most `max_model_slots` models loaded (default 3: ProviderConfig.swift:282
and :362 in d-inference v0.9.17), and never more than the models selected (ProviderLoop.swift
:286-289). A Mac with four selected models holds three and unloads the least recently used one
whenever the network asks for the fourth (work/reliability-research-2026-09-29/JME-WARM-SLOTS.md).
Darkbloom has no command that sets it, and users never edit files or use Terminal (Andrew,
Oct 1), so this is the one place BloomGauge writes Darkbloom's provider.toml.

What it changes. Only that one value. An existing `max_model_slots` line under [backend] (or a
top-level `backend.max_model_slots`) gets the new number, with its spacing and comment kept;
otherwise one line is added right under the [backend] header (or a [backend] table at the end).
Every other byte stays as it was. The result must read as exactly the old document plus that one
value (tomllib in the app's runtime), else nothing is written. The write runs under Darkbloom's own
config lock (the `provider.toml.lock` sidecar: withExclusiveConfigLock, ProviderModelSelection
.swift; while Darkbloom holds it the change waits and tries again), keeps the file's permissions,
replaces the file atomically, and keeps the file as it was before BloomGauge's first change as
`provider.toml.bloomgauge-backup` next to it (never overwritten). A read back that doesn't show
the new value puts the previous file back. A missing, unreadable or linked file is never written.

When. Only after the person confirms, on the Mac or on the owner's phone (the phone listener's
owner identity, exact Origin and X-Bloom-Action checks, as the model controls). Offered and
accepted while three or more models are selected (the running Darkbloom's advertised models,
else provider.toml's enabled_models, else the launch agent's --model picks, else every downloaded
model for an empty enabled_models), or two with the value below 2, and Darkbloom Autopilot is off.
The range is 2 to the number selected (at most 32, Darkbloom's planning range): with one slot
and two models Darkbloom swaps on every request and Keep my model loaded (guardian_idle.resting)
would keep restarting it (BK Guardian, Oct 2). The suggestion is the number selected, capped by
how many of them fit in this Mac's memory together (largest first, the pair budget's terms:
model_combinations.pair_budget); with any size unknown it never goes above the current value.
Enrolled in Darkbloom Autopilot, which plans within this number (ModelAutopilotPolicy.swift:39 in
0.9.17), the value is only shown, with "Reset to 3" when it is below 3.

Applying it. Darkbloom reads the value when it starts. A running Darkbloom is restarted with
Optimizer.restart_service (`darkbloom restart`: the same launch agent, models and config; never
--model, never --force). Its restart drains first: accepted requests finish while new work goes
elsewhere (ServiceDrain.swift; a drain that times out leaves Darkbloom running, not restarted,
and never cuts a request). Before that, BloomGauge waits while Darkbloom works on a request
(serving_now: the same hold automatic restarts get since hotfix 1.36.68) or while another change
to Darkbloom runs, at most WAIT_SECONDS and with Cancel until it starts applying; then, under the
command lock, it checks everything again, writes the file and restarts at once (its own pending
marker kind, PENDING_KIND, which the optimizer drops when it reopens). A value saved but not
applied (the restart was refused or failed) offers a confirmed Restart. Darkbloom before 0.9.9
can't drain (optimizer.graceful_drain), so a running one isn't changed at all. A stopped
Darkbloom is left stopped and reads the value when it next starts.

Public-safe: imports no Guardian module.
"""

import contextlib
import copy
import fcntl
import hashlib
import json
import logging
import math
import os
import pathlib
import re
import stat
import subprocess
import tempfile
import threading
import time
import uuid
from urllib.parse import urlsplit

import autopilot
import manager
from model_combinations import DEFAULT_RESERVE_GB, configured_reserve_gb
from provider_reporting import observed_models, state_fresh
from provider_sessions import matching_process, process_identity

try:  # Python 3.11+ (the app's bundled runtime); the development Python 3.9 has none
    import tomllib
except ImportError:
    tomllib = None

log = logging.getLogger('bloom.model_slots')

PATH = '/api/model-slots'
ACTION = 'model-slots'  # X-Bloom-Action
KEY = 'max_model_slots'
DEFAULT_SLOTS = 3  # Darkbloom's default (ProviderConfig.swift:282, :362); Autopilot's reset
MIN_SLOTS = 2  # one slot with two models swaps on every request (BK Guardian, Oct 2)
MAX_SLOTS = 32  # Darkbloom's planning range for max_model_slots (protocol-messages.md: 1...32)
PENDING_KIND = 'model-slots'  # the optimizer's pending marker while Darkbloom restarts
BACKUP_SUFFIX = '.bloomgauge-backup'
LOCK_SECONDS = 10  # Darkbloom's own config writers hold the lock for a moment
WAIT_SECONDS = 30 * 60  # how long a confirmed change waits for Darkbloom to be free
POLL_SECONDS = 2
VERIFY_SECONDS = 30  # after `darkbloom restart` returns: a new session must show up by then
ROTATION_SECONDS = 30  # how long rotation() reuses its reading (the Guardian card polls it)
REQUESTS_KEPT = 16
# The pair budget's activation floor: gpt-oss-20b needs less (model_combinations.pair_budget).
SMALL_ACTIVATION = {'gpt-oss-20b': 3.5}
ACTIVATION_GB = 5.5
KV_GB = 1  # per model (pair_budget: one GB of KV per member)

UNREADABLE = 'BloomGauge can’t read Darkbloom’s settings file, so it changed nothing.'
AUTOPILOT = (
    'Darkbloom Autopilot plans which models stay loaded on this Mac, so BloomGauge only offers '
    'to reset this number to 3.'
)
AUTOPILOT_UNKNOWN = (
    'BloomGauge can’t tell whether Darkbloom Autopilot is on, so it changed nothing.'
)
ONE_MODEL = 'This setting matters only when two or more models are selected in Darkbloom.'
CHANGED = 'Darkbloom’s settings changed meanwhile. Look at the current number, then try again.'
SAME = 'Darkbloom already holds up to %d models at once. Nothing was changed.'
RANGE = 'Choose a number from 2 to %d.'
NO_DRAIN = (
    'This version of Darkbloom can’t restart without interrupting requests, so BloomGauge '
    'changed nothing. Try again after Darkbloom updates.'
)
UNKNOWN = 'Waiting for a fresh reading from Darkbloom. Try again in a moment.'
STATE_CHANGED = 'Darkbloom started or stopped meanwhile. Look again, then confirm.'
SETUP = 'Set up Darkbloom on this Mac first.'
RUNNING = 'A change to models held at once is already in progress.'
LOCKED = 'Darkbloom was saving its settings. Nothing was changed. Try again in a moment.'
LOCK_WAIT = 'Waiting for Darkbloom to finish saving its settings.'
RESTORED = (
    'BloomGauge couldn’t confirm the change, so it put Darkbloom’s settings back. Nothing was '
    'changed.'
)
UNCONFIRMED_SAVE = 'Saved, but BloomGauge couldn’t confirm it. Look at the setting again.'
WAITED = (
    'Darkbloom stayed busy for 30 minutes, so BloomGauge didn’t apply this. Nothing was '
    'changed. Try again later.'
)
CANCELLED = 'Cancelled. Nothing was changed.'
TOO_LATE = 'BloomGauge is applying this now, so it can’t be cancelled.'
NOTHING_TO_CANCEL = 'There’s no waiting change to cancel.'
APPLIED = 'Darkbloom already uses this number. Nothing was changed.'
RESTART_FAILED = (
    'Darkbloom didn’t restart, so it still uses its previous number. Try again in a few minutes.'
)
DONE = 'Done. Darkbloom restarted and now holds up to %d models at once.'
SAVED_STOPPED = 'Saved. Darkbloom holds up to %d models at once when it starts again.'
SAVED_NO_RESTART = (
    'Saved, but Darkbloom didn’t restart. It holds up to %d models at once after its next '
    'restart.'
)


class SlotsError(ValueError):
    """A refusal in plain words: nothing was written."""


class Locked(SlotsError):
    """Darkbloom holds its config lock (it writes provider.toml during a start or drain):
    nothing was written; the change tries again."""


class Unconfirmed(SlotsError):
    """The new file couldn't be read back and the previous one couldn't be put back."""


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


# -- reading and editing provider.toml --------------------------------------------------------


def parse(text):
    """provider.toml as a dict (tomllib when there is one, else autopilot's small reader)."""
    try:
        data = autopilot.parse_toml(text)
    except Exception:
        raise SlotsError(UNREADABLE) from None
    if not isinstance(data, dict):
        raise SlotsError(UNREADABLE)
    return data


def read_value(text):
    """`[backend] max_model_slots` as written (None when absent: Darkbloom's default 3).
    SlotsError when the file can't be read or the value isn't a whole number."""
    backend = parse(text).get('backend')
    if backend is None:
        return None
    if not isinstance(backend, dict):
        raise SlotsError(UNREADABLE)
    value = backend.get(KEY)
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise SlotsError(UNREADABLE)
    return value


BARE = re.compile(r'[A-Za-z0-9_-]+')


def read_key(line, i):
    """A dotted key starting at `i` (bare or quoted parts): (parts, end) or (None, i)."""
    parts = []
    n = len(line)
    while True:
        while i < n and line[i] in ' \t':
            i += 1
        if i < n and line[i] == '"':
            j = i + 1
            out = []
            while j < n and line[j] != '"':
                if line[j] == '\\' and j + 1 < n:
                    out.append(line[j + 1])
                    j += 2
                    continue
                out.append(line[j])
                j += 1
            if j >= n:
                return None, i
            parts.append(''.join(out))
            i = j + 1
        elif i < n and line[i] == "'":
            j = line.find("'", i + 1)
            if j < 0:
                return None, i
            parts.append(line[i + 1 : j])
            i = j + 1
        else:
            m = BARE.match(line, i)
            if not m:
                return None, i
            parts.append(m.group())
            i = m.end()
        while i < n and line[i] in ' \t':
            i += 1
        if i < n and line[i] == '.':
            i += 1
            continue
        return parts, i


class Scanner:
    """Walks a value through strings, arrays and comments, across lines."""

    def __init__(self):
        self.depth = 0  # open [ and {
        self.mode = None  # None, '"', "'", '\"\"\"' or "'''"

    @property
    def inside(self):
        return self.depth > 0 or self.mode in ('"""', "'''")

    def scan(self, line, i):
        """Scan `line` from `i`; returns where a comment starts on it (None without one)."""
        n = len(line)
        while i < n:
            c = line[i]
            if self.mode is None:
                if c == '#':
                    return i
                if line.startswith('"""', i) or line.startswith("'''", i):
                    self.mode = line[i : i + 3]
                    i += 3
                    continue
                if c in '"\'':
                    self.mode = c
                elif c in '[{':
                    self.depth += 1
                elif c in ']}':
                    self.depth -= 1
                i += 1
            elif self.mode in ('"', '"""') and c == '\\':
                i += 2
            elif self.mode in ('"', "'"):
                if c == self.mode:
                    self.mode = None
                elif c in '\r\n':
                    self.mode = None  # an unclosed one-line string: the final check refuses it
                i += 1
            elif line.startswith(self.mode, i):
                i += 3
                while i < n and line[i] == self.mode[0] and not line.startswith(self.mode, i):
                    i += 1  # up to two quotes may end a multi-line string's content
                self.mode = None
            else:
                i += 1
        return None


def layout(lines):
    """Each line's role: ('header', path, is_array) for a table header, ('key', path, value_start,
    comment_start, single_line) for a key line (`path`: the full dotted path, with the table's),
    ('inside',) within a multi-line value, ('other',) for blank, comment or unreadable lines."""
    roles = []
    table = ()
    scanner = Scanner()
    for line in lines:
        if scanner.inside:
            scanner.scan(line, 0)
            roles.append(('inside',))
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            roles.append(('other',))
            continue
        if stripped.startswith('['):
            array = stripped.startswith('[[')
            start = line.index('[') + (2 if array else 1)
            parts, end = read_key(line, start)
            close = ']]' if array else ']'
            rest = line[end + len(close) :].strip() if parts else ''
            if parts and line.startswith(close, end) and (not rest or rest.startswith('#')):
                table = tuple(parts)
                roles.append(('header', table, array))
            else:
                roles.append(('other',))
            continue
        parts, end = read_key(line, 0)
        if not parts or end >= len(line) or line[end] != '=':
            roles.append(('other',))
            continue
        value = end + 1
        while value < len(line) and line[value] in ' \t':
            value += 1
        comment = scanner.scan(line, value)
        roles.append(('key', table + tuple(parts), value, comment, not scanner.inside))
    return roles


def with_slots(text, value):
    """`text` (provider.toml) with `[backend] max_model_slots = value` and nothing else changed;
    SlotsError when that can't be done safely (then nothing may be written)."""
    if type(value) is not int or not MIN_SLOTS <= value <= MAX_SLOTS:
        raise SlotsError(RANGE % MAX_SLOTS)
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(keepends=True)
    roles = layout(lines)
    target = header = first = None
    for i, role in enumerate(roles):
        if role[0] == 'header':
            first = i if first is None else first
            if role[1] == ('backend',) and not role[2] and header is None:
                header = i
        elif role[0] == 'key':
            if role[1] == ('backend', KEY):
                if target is not None:
                    raise SlotsError(UNREADABLE)  # twice: the file isn't valid TOML
                target = i
            elif role[1] == ('backend',):
                raise SlotsError(UNREADABLE)  # `backend = {...}`: no key can be added to it
    if target is not None:
        _, _, start, comment, single = roles[target]
        line = lines[target]
        if not single:
            raise SlotsError(UNREADABLE)
        body = line.rstrip('\r\n')
        end = comment if comment is not None else len(body)
        while end > start and body[end - 1] in ' \t':
            end -= 1
        lines[target] = line[:start] + str(value) + line[end:]
    elif header is not None:
        if not lines[header].endswith(('\n', '\r')):
            lines[header] += newline
        lines.insert(header + 1, '%s = %d%s' % (KEY, value, newline))
    elif any(r[0] == 'key' and r[1][:1] == ('backend',) and len(r[1]) > 1 for r in roles[:first]):
        # [backend] is made only of top-level dotted keys: one more after the last top-level key.
        top = range(first if first is not None else len(lines))
        at = max(i for i in top if roles[i][0] in ('key', 'inside')) + 1
        if not lines[at - 1].endswith(('\n', '\r')):
            lines[at - 1] += newline
        lines.insert(at, 'backend.%s = %d%s' % (KEY, value, newline))
    else:
        if lines and not lines[-1].endswith(('\n', '\r')):
            lines[-1] += newline
        lead = newline if lines else ''  # a blank line before the new table
        lines.append('%s[backend]%s%s = %d%s' % (lead, newline, KEY, value, newline))
    result = ''.join(lines)
    check_edit(text, result, value)
    return result


def check_edit(old, new, value):
    """The new text reads as exactly the old document with backend.max_model_slots = value, and
    as strictly as the old one (tomllib reads it when it read the old one)."""
    before, after = parse(old), parse(new)
    if tomllib is not None:
        try:
            tomllib.loads(old)
            strict = True
        except Exception:
            strict = False
        if strict:
            try:
                tomllib.loads(new)
            except Exception:
                raise SlotsError(UNREADABLE) from None
    expected = copy.deepcopy(before)
    backend = expected.setdefault('backend', {})
    if not isinstance(backend, dict):
        raise SlotsError(UNREADABLE)
    backend[KEY] = value
    if after != expected:
        raise SlotsError(UNREADABLE)


@contextlib.contextmanager
def config_lock(path, wait=None):
    """Darkbloom's own lock for writing provider.toml: an exclusive flock on the `.lock` sidecar
    next to it (withExclusiveConfigLock, ProviderModelSelection.swift), which Darkbloom creates
    the same way."""
    wait = LOCK_SECONDS if wait is None else wait
    lock = path.with_name(path.name + '.lock')
    fd = os.open(str(lock), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o644)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Locked(LOCKED) from None
                time.sleep(0.1)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def replace_file(path, data, mode):
    """Write `data` to `path` atomically (a temporary file in the same folder, renamed over it)
    with permissions `mode`."""
    fd, temporary = tempfile.mkstemp(
        prefix='.' + path.name + '.bloomgauge-', suffix='.tmp', dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, str(path))
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    try:
        folder = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError:
        pass


def save(path, value, expected):
    """Set `[backend] max_model_slots = value` in the provider.toml at `path`, which must still
    hold `expected` (DEFAULT_SLOTS when absent). Darkbloom's lock (Locked while it holds it), the
    file before BloomGauge's first change kept once (BACKUP_SUFFIX), an atomic replace with the
    same permissions, then a read back; one that doesn't show `value` puts the previous file
    back (SlotsError RESTORED), or raises Unconfirmed when even that fails. SlotsError, with
    nothing written, when anything else is off."""
    path = pathlib.Path(path)
    if path.is_symlink() or not path.is_file():
        raise SlotsError(UNREADABLE)  # before the lock: nothing is created next to it then
    with config_lock(path):
        if path.is_symlink() or not path.is_file():
            raise SlotsError(UNREADABLE)
        data = path.read_bytes()
        mode = stat.S_IMODE(os.stat(str(path)).st_mode)
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            raise SlotsError(UNREADABLE) from None
        current = read_value(text)
        if (DEFAULT_SLOTS if current is None else current) != expected:
            raise SlotsError(CHANGED)
        new = with_slots(text, value)
        backup = path.with_name(path.name + BACKUP_SUFFIX)
        if not backup.exists() and not backup.is_symlink():
            replace_file(backup, data, mode)  # the file as it was before BloomGauge changed it
        replace_file(path, new.encode('utf-8'), mode)
        try:
            confirmed = read_value(path.read_text()) == value
        except (OSError, UnicodeDecodeError, SlotsError):
            confirmed = False
        if not confirmed:
            try:
                replace_file(path, data, mode)  # the previous file, still under the lock
            except OSError:
                raise Unconfirmed(UNCONFIRMED_SAVE) from None
            raise SlotsError(RESTORED)


# -- what is selected and what fits ------------------------------------------------------------


def flag_values(args, flag):
    return [args[i + 1] for i in range(len(args) - 1) if args[i] == flag]


def config_options(args):
    """The launch agent's `--config` as options (manager.config_path), else []."""
    paths = [v for f in ('--config', '-c') for v in flag_values(args, f)]
    return ['--config', paths[-1]] if paths else []


def selected_models(raw, fresh, listed, args, downloaded):
    """The models Darkbloom serves (its slot cap counts them, ProviderLoop.swift:286-289): a
    running Darkbloom's advertised models; else provider.toml's enabled_models (`listed`; the
    launchd child follows it since 0.9.10); else the launch agent's --model picks; else, for an
    empty enabled_models ("advertise all downloaded models"), every downloaded model."""
    if fresh:
        seen = observed_models((raw or {}).get('advertised_models'))
        if seen:
            return seen
    if listed:
        return sorted(set(listed))
    picks = flag_values(args or [], '--model')
    if picks:
        return sorted(set(picks))
    if listed is not None and not listed:
        return sorted({m for m in downloaded if isinstance(m, str) and m})
    return []


def fit_count(models, weights, total, reserve):
    """How many of `models` fit in memory together, largest first (each model's weights, the
    shared reserve, the largest activation floor and 1 GB of KV each, as
    model_combinations.pair_budget counts a pair), or None when a size or the memory is unknown."""
    if not finite(total) or total <= 0 or not models:
        return None
    sizes = [weights.get(m) for m in models]
    if any(not finite(w) or w <= 0 for w in sizes):
        return None
    reserve = max(reserve if finite(reserve) else DEFAULT_RESERVE_GB, total * 0.1, 2)
    order = sorted(zip(sizes, models), reverse=True)
    count = 0
    for k in range(1, len(order) + 1):
        top = order[:k]
        activation = max(SMALL_ACTIVATION.get(m, ACTIVATION_GB) for _, m in top)
        if sum(w for w, _ in top) + reserve + activation + KV_GB * k > total:
            break
        count = k
    return count


def suggestion(selected, current, fit):
    """The number selected, capped by what fits; with a size unknown, never above `current`.
    Never below MIN_SLOTS."""
    top = min(selected, MAX_SLOTS)
    return max(MIN_SLOTS, min(top, current if fit is None else fit))


def process_start(raw):
    """When the Darkbloom process that wrote this state started (it read provider.toml then)."""
    raw = raw if isinstance(raw, dict) else {}
    identity = raw.get('process_identity')
    micros = identity.get('start_time_micros') if isinstance(identity, dict) else None
    if finite(micros) and micros > 0:
        return micros / 1e6
    return raw['started_at'] if finite(raw.get('started_at')) else None


# -- the setting --------------------------------------------------------------------------------

# Darkbloom Autopilot changing the models now (autopilot.PHASES): a restart would cut through its
# own switch, so nothing goes out until it finishes (BK Guardian, Oct 2).
MOVING_PHASES = ('transitioning', 'recovering')


def autopilot_refusal(st):
    """The refusal for a restart now (AutopilotOwns, DarkbloomCantTakeCommands), else None:
    autopilot.refusal for a restart, and explicitly while Autopilot is transitioning or
    recovering (refusal_text(running=True): BloomGauge waits until Autopilot finishes)."""
    st = st if isinstance(st, dict) else {}
    if st.get('phase') in MOVING_PHASES:
        return autopilot.AutopilotOwns(phase=st['phase'], running=True)
    return autopilot.refusal(st, model_change=False)


def nothing_changed(text):
    """`text` ending with "Nothing was changed." unless it already says so."""
    text = text.strip()
    if 'changed nothing' in text or 'Nothing was changed' in text:
        return text
    return (text if text.endswith(('.', '!', '?')) else text + '.') + ' Nothing was changed.'


class ModelSlots:
    def __init__(self, optimizer):
        self.o = optimizer
        self.lock = threading.Lock()
        self.requests = []  # [{'id', 'signature'}]: a retried request is answered, not repeated
        self.record = None  # the latest change: {id, kind, slots, restart, status, detail, at}
        self.saved = None  # BloomGauge's last write: {slots, at} (restart_needed)
        self.worker = None
        self.cancel = None  # the waiting change the person cancelled (its request ID)
        self.applying = False  # past the point where Cancel can stop it
        self.rotation_cache = None  # (monotonic time, rotation())
        self.wait_seconds = WAIT_SECONDS
        self.poll_seconds = POLL_SECONDS
        self.verify_seconds = VERIFY_SECONDS

    # -- reading ------------------------------------------------------------------------------

    def args(self):
        """The launch agent's arguments; an error without a readable one."""
        args = self.o.read_agent().get('ProgramArguments')
        if not isinstance(args, list) or not args:
            raise ValueError('no launch arguments')
        return [str(a) for a in args]

    def read_raw(self):
        """daemon-state.json read now, else the last reading, else {}."""
        try:
            raw = self.o.read_state()
        except Exception:
            raw = self.o.last_raw()
        return raw if isinstance(raw, dict) else {}

    def facts(self, now):
        """What the view and the checks need, read now: {error ('setup', 'unreadable' or None),
        path, options, raw, status ('running', 'stopped', 'unknown'), autopilot (its state),
        autopilotError (it couldn't be read), selected (models), current, configured, fit}."""
        o = self.o
        out = {'error': None, 'path': None, 'options': [], 'raw': {}, 'status': 'unknown',
               'autopilot': {}, 'autopilotError': False, 'selected': [],
               'current': DEFAULT_SLOTS, 'configured': False, 'fit': None}  # fmt: skip
        try:
            args = self.args()
        except Exception:
            out['error'] = 'setup'
            return out
        options = out['options'] = config_options(args)
        raw = out['raw'] = self.read_raw()
        process = matching_process(process_identity(raw))
        fresh = state_fresh(raw, now)
        out['status'] = (
            'running' if process is True and fresh else 'stopped' if process is False else 'unknown'
        )
        try:
            out['autopilot'] = o.autopilot_state(raw, options, now) or {}
        except Exception:
            log.exception('Models held at once: Autopilot state unavailable')
            out['autopilotError'] = True  # hidden and refused: never a guess about Autopilot
        path = out['path'] = manager.config_path(o.home, options)
        try:
            if path.is_symlink():
                raise SlotsError(UNREADABLE)
            current = read_value(path.read_text())
        except (OSError, UnicodeDecodeError, SlotsError):
            out['error'] = 'unreadable'
            return out
        out['configured'] = current is not None
        out['current'] = DEFAULT_SLOTS if current is None else current
        with o.lock:
            local = copy.deepcopy(getattr(o, 'local', None) or [])
            hardware = copy.deepcopy((getattr(o, 'live', None) or {}).get('hardware') or {})
        weights = {
            r['id']: r.get('estimated_memory_gb')
            for r in local
            if isinstance(r, dict) and isinstance(r.get('id'), str)
        }
        out['selected'] = selected_models(
            raw, fresh, manager.toml_models(o.home, options), args, list(weights)
        )
        total = hardware.get('memoryTotalGB')
        if not finite(total) or total <= 0:
            capacity = raw.get('capacity') if isinstance(raw.get('capacity'), dict) else {}
            total = capacity.get('total_memory_gb')
        try:
            reserve = configured_reserve_gb(o.home, options)
        except Exception:
            reserve = DEFAULT_RESERVE_GB
        out['fit'] = fit_count(out['selected'], weights, total, reserve)
        return out

    @staticmethod
    def mode(facts):
        """'choose' (pick 2 up to the number selected), 'autopilot' (shown, only "Reset to 3"),
        or None (not offered: see reason())."""
        if facts['error'] or facts['autopilotError']:
            return None
        if autopilot.blocks_models(facts['autopilot']):
            return 'autopilot'
        count = len(facts['selected'])
        if count >= 3 or (count == 2 and facts['current'] < MIN_SLOTS):
            return 'choose'
        return None

    @staticmethod
    def reason(facts):
        """Why the setting isn't offered: 'setup', 'unreadable', 'autopilot' (its state can't be
        read), 'one-model' or 'all-loaded' (two models, both held)."""
        if facts['error']:
            return facts['error']
        if facts['autopilotError']:
            return 'autopilot'
        return 'one-model' if len(facts['selected']) < 2 else 'all-loaded'

    def restart_needed(self, facts, applying=False):
        """BloomGauge saved the number the file holds after the running Darkbloom started (its
        restart was refused or failed): a confirmed Restart applies it. Not while a change runs,
        unless `applying`: the check that change itself makes."""
        with self.lock:
            saved = copy.deepcopy(self.saved)
            busy = bool(self.record and self.record.get('status') in ('working', 'waiting'))
        if not saved or (busy and not applying) or facts['status'] != 'running' or facts['error']:
            return False
        started = process_start(facts['raw'])
        return bool(
            saved['slots'] == facts['current'] and started is not None and started < saved['at']
        )

    def rotation(self, now=None):
        """{'slots', 'selected'} while Darkbloom holds fewer models than are selected (they take
        turns; the Guardian card and Why not earning? name it), else None. Never under Darkbloom
        Autopilot, which plans its own. A reading is reused for ROTATION_SECONDS."""
        with self.lock:
            cached = self.rotation_cache
        if cached and 0 <= time.monotonic() - cached[0] < ROTATION_SECONDS:
            return copy.deepcopy(cached[1])
        facts = self.facts(time.time() if now is None else now)
        count = len(facts['selected'])
        value = None
        if (
            not facts['error']
            and not facts['autopilotError']
            and not autopilot.blocks_models(facts['autopilot'])
            and count >= 2
            and facts['current'] < count
        ):
            value = {'slots': facts['current'], 'selected': count}
        with self.lock:
            self.rotation_cache = (time.monotonic(), value)
        return copy.deepcopy(value)

    def blocker(self, facts):
        """Why the number can't be changed now (a sentence), else None."""
        refused = autopilot_refusal(facts['autopilot'])
        if refused is not None:
            return str(refused)
        if facts['status'] == 'unknown':
            return UNKNOWN
        if facts['status'] == 'running':
            from optimizer import graceful_drain

            if not graceful_drain(facts['raw']):
                return NO_DRAIN
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                return RUNNING
        return None

    def view(self, remote=False, now=None):
        now = time.time() if now is None else now
        facts = self.facts(now)
        mode = self.mode(facts)
        needed = self.restart_needed(facts) and not facts['autopilotError']
        if mode is None and needed:
            mode = 'choose'  # a number saved but not applied keeps its Restart on screen
        selected = len(facts['selected'])
        with self.lock:
            record = copy.deepcopy(self.record)
            last = self.requests[-1]['id'] if self.requests else None
            cancel = bool(
                record and record.get('status') in ('working', 'waiting') and not self.applying
            )
        return {
            'available': mode is not None,
            'mode': mode,
            'reason': None if mode else self.reason(facts),
            'current': facts['current'] if not facts['error'] else None,
            'configured': facts['configured'],
            'selected': selected,
            'min': MIN_SLOTS,
            'max': min(selected, MAX_SLOTS),
            'fit': facts['fit'],
            'suggested': suggestion(selected, facts['current'], facts['fit'])
            if mode == 'choose'
            else None,
            # Autopilot plans within this number: below 3, "Reset to 3" is offered.
            'canReset': mode == 'autopilot' and facts['current'] < DEFAULT_SLOTS,
            'restartNeeded': needed,
            'darkbloom': facts['status'],
            'blocker': self.blocker(facts) if mode else None,
            'result': record,
            'canCancel': cancel,
            'lastRequestId': last,
            'remote': bool(remote),
            'at': now,
        }

    # -- changing it ----------------------------------------------------------------------------

    def action(self, data, source='mac'):
        """{'action': 'set', 'requestId', 'slots', 'expectedSlots', 'restart'} changes the number;
        {'action': 'restart', 'requestId', 'expectedSlots'} restarts Darkbloom to apply a number
        saved but not applied; {'action': 'cancel', 'requestId'} cancels that change while it
        waits. `expectedSlots` is the number the person saw and `restart` whether they saw
        Darkbloom running (the confirmation they read). Checked here, applied by a worker (run);
        a retried request ID is answered again, never applied twice."""
        if not isinstance(data, dict):
            raise ValueError('Refresh BloomGauge and try again.')
        kind = data.get('action')
        keys = {
            'set': {'action', 'requestId', 'slots', 'expectedSlots', 'restart'},
            'restart': {'action', 'requestId', 'expectedSlots'},
            'cancel': {'action', 'requestId'},
        }.get(kind)
        if keys is None or set(data) != keys:
            raise ValueError('Refresh BloomGauge and try again.')
        try:
            request_id = str(uuid.UUID(data['requestId']))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A valid request ID is required.') from None
        remote = source != 'mac'
        if kind == 'cancel':
            return self.cancel_change(request_id, remote)
        write = kind == 'set'
        expected = data['expectedSlots']
        slots = data['slots'] if write else expected
        restart = data['restart'] if write else True
        if type(slots) is not int or type(expected) is not int or type(restart) is not bool:
            raise ValueError('Refresh BloomGauge and try again.')
        signature = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        with self.lock:
            old = next((r for r in self.requests if r['id'] == request_id), None)
            if old is None and self.worker is not None and self.worker.is_alive():
                raise manager.Busy(RUNNING)
        if old is not None:
            if old['signature'] != signature:
                raise ValueError('This request ID was already used for another change.')
            return self.view(remote)  # a lost reply: the same answer, nothing applied twice
        if self.o.update_guard.active():
            raise manager.Busy('BloomGauge is preparing an update. Try again after it finishes.')
        now = time.time()
        self.admissible(self.facts(now), slots, expected, restart, write)
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                raise manager.Busy(RUNNING)
            self.requests = (self.requests + [{'id': request_id, 'signature': signature}])[
                -REQUESTS_KEPT:
            ]
            self.cancel = None
            self.record = {
                'id': request_id,
                'kind': kind,
                'slots': slots,
                'restart': restart,
                'status': 'working',
                'detail': 'Saving the setting…' if write else 'Restarting Darkbloom…',
                'at': now,
            }
            self.worker = threading.Thread(
                target=self.run, args=(request_id, slots, expected, restart, write), daemon=True
            )
            self.worker.start()
        log.info(
            'Models held at once: %s %d -> %d from the %s (%s)',
            kind, expected, slots, source, 'with a restart' if restart else 'saved only, stopped',
        )  # fmt: skip
        return self.view(remote)

    def cancel_change(self, request_id, remote):
        """Cancel the change `request_id` while it still waits (never once it is applying)."""
        with self.lock:
            record = self.record
            if not record or record.get('id') != request_id:
                raise ValueError(NOTHING_TO_CANCEL)
            if record.get('status') != 'cancelled':
                if record.get('status') not in ('working', 'waiting'):
                    raise ValueError(NOTHING_TO_CANCEL)
                if self.applying:
                    raise ValueError(TOO_LATE)
                self.cancel = request_id
                record.update(status='cancelled', detail=CANCELLED, at=time.time())
        log.info('Models held at once: cancelled while waiting')
        return self.view(remote)

    def admissible(self, facts, slots, expected, restart, write=True):
        """Raise this change's refusal now (nothing written): SlotsError, or Autopilot's own
        (AutopilotOwns, DarkbloomCantTakeCommands). `write`: False for the Restart that applies
        a number already saved."""
        if facts['error']:
            raise SlotsError(SETUP if facts['error'] == 'setup' else UNREADABLE)
        if facts['autopilotError']:
            raise SlotsError(AUTOPILOT_UNKNOWN)
        st = facts['autopilot']
        refused = autopilot_refusal(st)
        if refused is not None:
            raise refused
        if write and autopilot.blocks_models(st):
            # Autopilot plans within the number: only "Reset to 3", and only from below 3.
            if slots != DEFAULT_SLOTS or facts['current'] >= DEFAULT_SLOTS:
                raise SlotsError(AUTOPILOT)
        elif write:
            count = len(facts['selected'])
            if count < 2:
                raise SlotsError(ONE_MODEL)
            top = min(count, MAX_SLOTS)
            if not MIN_SLOTS <= slots <= top:
                raise SlotsError(RANGE % top)
        if expected != facts['current']:
            raise SlotsError(CHANGED)
        if write and slots == facts['current']:
            raise SlotsError(SAME % slots)
        if not write and not self.restart_needed(facts, applying=True):
            raise SlotsError(APPLIED)
        if facts['status'] == 'unknown':
            raise SlotsError(UNKNOWN)
        if (facts['status'] == 'running') != restart:
            raise SlotsError(STATE_CHANGED)
        if restart:
            from optimizer import graceful_drain

            if not graceful_drain(facts['raw']):
                raise SlotsError(NO_DRAIN)

    def note(self, request_id, status, detail):
        with self.lock:
            record = self.record
            if record and record.get('id') == request_id and record.get('status') != 'cancelled':
                record.update(status=status, detail=detail, at=time.time())

    def waiting(self, raw, now, running, holding=False):
        """Why the change waits now (a sentence), else None: another change to Darkbloom or a
        BloomGauge update, and for a running Darkbloom also its own drain, load, switch or update
        and a request it is working on (serving_now, as automatic restarts wait for it).
        `holding`: the caller holds the command lock."""
        o = self.o
        with o.lock:
            if (
                o.state.get('pending')
                or o.state.get('requestedModel')
                or (o.worker and o.worker.is_alive())
                or (getattr(o, 'warmup_worker', None) and o.warmup_worker.is_alive())
            ):
                return 'Waiting for another change to Darkbloom to finish.'
        if o.update_guard.active():
            return 'Waiting for BloomGauge’s update to finish.'
        if not holding and o.command_lock.locked():
            return 'Waiting for another Darkbloom command to finish.'
        if not running:
            return None
        updating = getattr(o, 'darkbloom_updating', None)
        if callable(updating) and updating(now):
            return 'Waiting for Darkbloom to finish updating.'
        busy = manager.provider_busy(raw)
        if busy == 'draining':
            return 'Waiting for Darkbloom to finish accepted work.'
        if busy:
            return 'Waiting for Darkbloom to finish loading a model.'
        tracker = getattr(o, 'serving_now', None)
        if tracker is not None:
            import serving_now

            if serving_now.busy(raw, tracker.latest(now), now):
                return (
                    'Darkbloom is working on a request. It pays when the request finishes, so '
                    'BloomGauge applies this right after.'
                )
        return None

    def cancelled(self, request_id):
        with self.lock:
            return self.cancel == request_id

    def run(self, request_id, slots, expected, restart, write=True):
        """Wait until Darkbloom is free (at most wait_seconds; Cancel stops it), then apply
        under the command lock. Every outcome is the record's status and one plain sentence."""
        o = self.o
        status, detail = 'failed', 'BloomGauge couldn’t apply this. Nothing was changed.'
        deadline = time.monotonic() + self.wait_seconds
        try:
            while True:
                if self.cancelled(request_id):
                    status, detail = 'cancelled', CANCELLED
                    return
                if o.stop.is_set():
                    status = 'failed'
                    detail = 'BloomGauge closed before applying this. Nothing was changed.'
                    return
                raw = self.read_raw() if restart else {}
                reason = self.waiting(raw, time.time(), restart)
                if reason is None:
                    if o.command_lock.acquire(blocking=False):
                        try:
                            with self.lock:
                                go = self.cancel != request_id
                                self.applying = go
                            if not go:
                                status, detail = 'cancelled', CANCELLED
                                return
                            status, detail = self.apply(request_id, slots, expected, restart, write)
                        finally:
                            with self.lock:
                                self.applying = False
                            o.command_lock.release()
                        if status != 'retry':
                            return
                        reason = detail
                    else:
                        reason = 'Waiting for another Darkbloom command to finish.'
                if time.monotonic() >= deadline:
                    status, detail = 'failed', WAITED
                    return
                self.note(request_id, 'waiting', reason)
                o.stop.wait(self.poll_seconds)
        except Exception:
            log.exception('Models held at once: applying failed')
            status = 'failed'
            detail = 'BloomGauge couldn’t apply this. Look at the setting again.'
        finally:
            if status == 'cancelled':
                with self.lock:
                    if self.record and self.record.get('id') == request_id:
                        self.record.update(status='cancelled', detail=CANCELLED)
            else:
                self.note(request_id, status, detail)
            with self.lock:
                self.rotation_cache = None
            log.info('Models held at once: %s', status)

    def apply(self, request_id, slots, expected, restart, write=True):
        """Under the command lock: everything checked again, the write, then the restart.
        Returns (status, detail); ('retry', why) when Darkbloom became busy (nothing written)."""
        o = self.o
        now = time.time()
        facts = self.facts(now)
        moving = (facts['autopilot'] or {}).get('phase')
        if moving in MOVING_PHASES:
            # Autopilot started changing models while this waited: wait for it, then go on.
            return 'retry', autopilot.refusal_text(moving, running=True)
        try:
            self.admissible(facts, slots, expected, restart, write)
        except ValueError as refused:  # SlotsError and Autopilot's refusals
            return 'failed', nothing_changed(str(refused))
        reason = self.waiting(facts['raw'], now, restart, holding=True)
        if reason:
            return 'retry', reason
        if not restart:
            self.note(request_id, 'working', 'Saving the setting…')
            return self.write(facts['path'], slots, expected) or ('done', SAVED_STOPPED % slots)
        try:
            current = o.provider_control.inspect()
        except Exception:
            current = {}
        if current.get('status') != 'running':
            return 'failed', nothing_changed('Darkbloom stopped or couldn’t be read meanwhile.')
        working = 'Saving the setting and restarting Darkbloom…'
        self.note(request_id, 'working', working if write else 'Restarting Darkbloom…')
        # The pending marker keeps the Manager and Guardian out while Darkbloom drains and
        # restarts, saved before anything. Its own kind: the optimizer drops it when it reopens
        # (a plain restart, not a switch to recover).
        with o.lock:
            if o.state.get('pending'):
                return 'retry', 'Waiting for another change to Darkbloom to finish.'
            before = dict(o.state)
            o.state['pending'] = {
                'kind': PENDING_KIND,
                'model': None,
                'requestId': request_id,
                'at': now,
            }
            try:
                o.save()
            except Exception:
                o.state = before
                raise
        try:
            if write:
                outcome = self.write(facts['path'], slots, expected)
                if outcome:
                    return outcome
            # The person's own restart: recorded for the restart budget's timeline, never held.
            o.guardian_check(
                'model-slots', 'manual', 'Models held at once.', raw=current.get('raw'),
                record=True, action='restart',
            )  # fmt: skip
            try:
                o.restart_service(
                    'model-slots',
                    'Models held at once: %d' % slots,
                    raw=current.get('raw'),
                    options=current.get('options'),
                    environment=current.get('environment'),
                )
            except subprocess.TimeoutExpired:
                return 'unconfirmed', (
                    'Saved. Darkbloom was still restarting when BloomGauge stopped waiting. Look '
                    'again in a few minutes.'
                )
            except Exception:
                # Refused (Autopilot, 0.9.15) or failed (a drain that timed out): the number is
                # saved; the setting offers Restart Darkbloom (restart_needed).
                return 'failed', SAVED_NO_RESTART % slots if write else RESTART_FAILED
            return self.verify(current, slots)
        finally:
            with o.lock:
                if (o.state.get('pending') or {}).get('requestId') == request_id:
                    o.state.pop('pending', None)
                    try:
                        o.save()
                    except Exception:
                        log.exception('Models held at once: could not save the optimizer state')

    def write(self, path, slots, expected):
        """save(); None when written, else (status, why): 'retry' while Darkbloom holds its
        config lock, 'unconfirmed' when the read back failed and the old file couldn't be put
        back, else 'failed' with nothing written."""
        try:
            save(path, slots, expected)
        except Locked:
            return 'retry', LOCK_WAIT
        except Unconfirmed as refused:
            return 'unconfirmed', str(refused)
        except SlotsError as refused:
            return 'failed', nothing_changed(str(refused))
        except OSError:
            return 'failed', nothing_changed('BloomGauge couldn’t save Darkbloom’s settings.')
        with self.lock:
            self.saved = {'slots': slots, 'at': time.time()}
        return None

    def verify(self, before, slots):
        """A new Darkbloom session is running: it read the setting as it started."""
        from model_readiness import session_key

        o = self.o
        old = session_key(before.get('raw') or {})
        deadline = time.monotonic() + self.verify_seconds
        while True:
            try:
                seen = o.provider_control.inspect()
            except Exception:
                seen = {}
            if seen.get('status') == 'running' and session_key(seen.get('raw') or {}) != old:
                return 'done', DONE % slots
            if time.monotonic() >= deadline or o.stop.wait(1):
                return 'unconfirmed', (
                    'Saved and Darkbloom restarted, but BloomGauge hasn’t seen it running again '
                    'yet. Look again in a few minutes.'
                )


# -- the collector's routes ---------------------------------------------------------------------


def attach(optimizer):
    """The collector's setting (None if it can't start: the rest of the app keeps running)."""
    try:
        return ModelSlots(optimizer)
    except Exception:
        log.exception('Models held at once is unavailable')
        return None


def unavailable(remote=False):
    return {
        'available': False,
        'mode': None,
        'reason': 'unavailable',
        'current': None,
        'configured': False,
        'selected': 0,
        'min': MIN_SLOTS,
        'max': 0,
        'fit': None,
        'suggested': None,
        'canReset': False,
        'restartNeeded': False,
        'darkbloom': 'unknown',
        'blocker': None,
        'result': None,
        'canCancel': False,
        'lastRequestId': None,
        'remote': bool(remote),
        'at': time.time(),
    }


def handle_get(handler, path):
    """GET /api/model-slots on the Mac and the owner's phone (the caller checked permitted())."""
    if path != PATH:
        return False
    slots = getattr(handler.collector, 'model_slots', None)
    if slots is None or handler.setup_preview:
        handler.respond_json(unavailable(handler.remote_view))
        return True
    try:
        handler.respond_json(slots.view(remote=handler.remote_view))
    except Exception as error:
        handler.request_failed(path, error)
    return True


def handle_post(handler):
    """POST /api/model-slots: the Mac window (its session cookie, checked by the collector first)
    or the owner's phone, as the model controls: permitted() (owner identity and Origin), this
    route's X-Bloom-Action, and on the phone the exact Origin."""
    path = urlsplit(handler.path).path
    if path != PATH:
        return False
    slots = getattr(handler.collector, 'model_slots', None)
    origins = handler.headers.get_all('Origin', [])
    if (
        slots is None
        or handler.setup_preview
        or not handler.session_ok()
        or not handler.permitted()
        or len(origins) > 1
        or handler.headers.get_all('X-Bloom-Action', []) != [ACTION]
        or (
            handler.remote_view
            and origins != ['https://' + handler.headers.get('Host', '')]
        )
    ):
        handler.send_error(403)
        return True
    try:
        data = handler.small_json(1024)
    except (ValueError, TypeError):
        handler.respond_json({'error': 'Invalid request.'}, 400)
        return True
    try:
        handler.respond_json(slots.action(data, 'phone' if handler.remote_view else 'mac'))
    except (ValueError, TypeError, KeyError) as error:
        handler.respond_refusal(error)
    except Exception as error:
        log.error('Request failed: %s (%s)', path, type(error).__name__)
        handler.respond_json(
            {'error': 'Could not confirm the change. Look at the setting before trying again.'},
            503,
        )
    return True
