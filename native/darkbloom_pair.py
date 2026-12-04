"""Darkbloom two-Mac pairs (clusters): notice one and keep BloomGauge's hands off it.

Why (Nov 29 2026 review): Darkbloom dropped its cluster waitlist on Nov 23 (darkbloom-platform#1777),
so any account can join two Thunderbolt 5 Macs with `darkbloom cluster`. A paired Mac serves
through its cluster service, not the single-Mac provider BloomGauge manages: the single-Mac
provider doesn't run beside the pair, `darkbloom start`/`restart` act on the pair, and single-Mac
serving on either Mac keeps the pair from starting (`darkbloom cluster status`: "The pair can't
start: a single-Mac Darkbloom provider ... is serving"). So on a paired Mac the Manager, Keep this
Mac earning, warm-ups and every automatic restart wait, and the app says who runs the Mac.

How: `darkbloom cluster status --json` (schema 1; Darkbloom documents it as stable, fields only
added; docs/provider/cli-reference.md in Layr-Labs/d-inference). It changes nothing and asks the
other Mac over the cable for at most ~10 s. Exit status: 0 serving, 3 loading/not serving yet,
4 stopped, 5 the other Mac isn't answering, 6 not paired, 7 the pairing record couldn't be read
("it may be in a cluster, so the commands act as if it were": BloomGauge does too).

It runs only where a pair may exist (maybe_paired: Darkbloom's cluster service launch agent, or
its `~/.darkbloom/cluster` folder), at most once a minute, so a Mac that never paired never runs
it. A Darkbloom without the command (exit 64 or no JSON) reads as not paired. A check that fails
keeps the last reading for STALE_SECONDS, so a slow answer never lets a paired Mac slip back to
single-Mac control. Read only: nothing here writes to ~/.darkbloom or sends a command.
"""

import json
import logging
import pathlib
import subprocess
import threading
import time

log = logging.getLogger('bloomgauge.darkbloom_pair')

CHECK_SECONDS = 60  # how often `cluster status` runs while a pair may exist
STALE_SECONDS = 600  # a failed check keeps the last reading this long
TIMEOUT_SECONDS = 20  # it waits at most 10 s for the other Mac
AGENT_PREFIX = 'io.darkbloom.cluster-service.'  # + 12 hex digits (the DevNet app's: '.dev.')

# Exit status of `darkbloom cluster status` -> state, when the JSON is missing.
EXIT_STATES = {
    0: 'serving',
    3: 'not_serving',
    4: 'stopped',
    5: 'other_mac_away',
    6: 'not_paired',
    7: 'pairing_unreadable',
}
STATE_WORDS = {
    'serving': 'serving',
    'loading': 'loading',
    'not_serving': 'not serving yet',
    'stopped': 'stopped',
    'other_mac_away': 'the other Mac isn’t answering',
    'unknown': 'status unknown',
    'pairing_unreadable': 'pairing record unreadable',
}


def maybe_paired(home):
    """True when this Mac may be in a pair: Darkbloom's cluster service launch agent (production,
    not the DevNet app's) or its cluster folder exists. False only when neither does."""
    home = pathlib.Path(home)
    try:
        agents = home / 'Library/LaunchAgents'
        if any(
            p.name.startswith(AGENT_PREFIX) and not p.name.startswith(AGENT_PREFIX + 'dev.')
            for p in agents.glob(AGENT_PREFIX + '*.plist')
        ):
            return True
    except OSError:
        pass
    try:
        return (home / '.darkbloom/cluster').is_dir()
    except OSError:
        return False


def text(value, limit=300):
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def parse(stdout, returncode, now):
    """A `cluster status --json` answer as BloomGauge's reading, or None when it says nothing
    (a Darkbloom without the command, a crash). Pure.

    {'paired': True | False | None (unreadable record), 'state', 'role' ('leader' | 'member'),
     'thisMac', 'otherMac', 'otherMacAnswers', 'model', 'modelName', 'mode', 'split', 'serves'
     ('darkbloom' | 'local'), 'reason', 'next', 'checkedAt'}"""
    data = None
    if isinstance(stdout, (str, bytes)) and stdout:
        try:
            data = json.loads(stdout)
        except ValueError:
            data = None
    if not isinstance(data, dict) or data.get('schema') != 1:
        state = EXIT_STATES.get(returncode)
        if state in ('not_paired', 'pairing_unreadable'):
            data = {'state': state, 'paired': False if state == 'not_paired' else None}
        else:
            return None  # exit 64 (no such command), 1 or garbage: nothing known
    state = data.get('state') if isinstance(data.get('state'), str) else 'unknown'
    paired = data.get('paired')
    if paired not in (True, False, None) or (paired is None and state != 'pairing_unreadable'):
        paired = state != 'not_paired'
    if state == 'not_paired':
        paired = False
    other = data.get('other_mac') if isinstance(data.get('other_mac'), dict) else {}
    model = data.get('model') if isinstance(data.get('model'), dict) else {}
    role = data.get('role') if data.get('role') in ('leader', 'member') else None
    answers = other.get('answers')
    return {
        'paired': paired,
        'state': state,
        'role': role,
        'thisMac': text(data.get('this_mac'), 120),
        'otherMac': text(other.get('name'), 120),
        'otherMacAnswers': answers if isinstance(answers, bool) else None,
        'model': text(model.get('id'), 200),
        'modelName': text(model.get('name'), 120),
        'mode': text(data.get('mode'), 60),
        'split': text(data.get('split'), 120),
        'serves': data.get('serves') if data.get('serves') in ('darkbloom', 'local') else None,
        'reason': text(data.get('reason')),
        'next': text(data.get('next')),
        'checkedAt': now,
    }


def holds(pair):
    """True when BloomGauge keeps its hands off: paired, or a pairing record Darkbloom couldn't
    read (it may be paired; Darkbloom's own commands act as if it were)."""
    if not isinstance(pair, dict):
        return False
    return pair.get('paired') is True or pair.get('state') == 'pairing_unreadable'


def summary(pair):
    """One plain line for the app: who leads, with which Mac, the model and whether it serves.
    None when not held."""
    if not holds(pair):
        return None
    if pair.get('paired') is None:
        return (
            'Darkbloom couldn’t read this Mac’s pairing record, so it may be in a two-Mac pair. '
            'BloomGauge leaves Darkbloom to it and sends no commands.'
        )
    other = pair.get('otherMac') or 'another Mac'
    if pair.get('role') == 'leader':
        who = f'This Mac leads a Darkbloom pair with {other}'
    elif pair.get('role') == 'member':
        who = f'This Mac follows {other} in a Darkbloom pair'
    else:
        who = f'This Mac is in a Darkbloom pair with {other}'
    model = pair.get('modelName') or pair.get('model')
    state = STATE_WORDS.get(pair.get('state'), 'status unknown')
    parts = [who + (f' on {model}' if model else '') + ': ' + state]
    if pair.get('serves') == 'local':
        parts[0] += ' (only for you, not for Darkbloom)'
    if pair.get('state') != 'serving' and pair.get('reason'):
        parts.append(pair['reason'].rstrip('.') + '.')
    parts.append(
        'Darkbloom runs the pair, so the Manager, Keep this Mac earning and automatic restarts '
        'wait while this Mac is paired.'
    )
    return '. '.join(p.rstrip('.') for p in parts) + '.'


class PairWatch:
    """The latest pair reading for one Mac. refresh() is cheap when no pair can exist and runs
    `darkbloom cluster status --json` at most every CHECK_SECONDS otherwise. current() is the
    reading (or None), safe from any thread."""

    def __init__(self, home, binary, run=None, clock=None):
        self.home = pathlib.Path(home)
        self.binary = pathlib.Path(binary)
        self.run = run or subprocess.run
        self.clock = clock or time.time
        self.lock = threading.Lock()
        self.reading = None
        self.checked_at = None  # last attempt, ok or not

    def current(self, now=None):
        now = self.clock() if now is None else now
        with self.lock:
            reading = self.reading
        if reading is None:
            return None
        if not -60 <= now - reading.get('checkedAt', now) < STALE_SECONDS:
            return None
        return dict(reading)

    def holds(self, now=None):
        return holds(self.current(now))

    def refresh(self, now=None):
        now = self.clock() if now is None else now
        if not maybe_paired(self.home):
            with self.lock:
                self.reading = None
                self.checked_at = now
            return None
        with self.lock:
            due = self.checked_at is None or not -60 <= now - self.checked_at < CHECK_SECONDS
            if not due:
                return self.reading
            self.checked_at = now
        if not self.binary.exists():
            return self.current(now)
        try:
            done = self.run(
                [str(self.binary), 'cluster', 'status', '--json'],
                capture_output=True,
                text=True,
                timeout=TIMEOUT_SECONDS,
                stdin=subprocess.DEVNULL,
            )
            reading = parse(done.stdout, done.returncode, now)
        except (OSError, subprocess.SubprocessError, ValueError):
            log.info('darkbloom cluster status failed', exc_info=True)
            reading = None
        if reading is not None:
            with self.lock:
                self.reading = reading
        return self.current(now)
