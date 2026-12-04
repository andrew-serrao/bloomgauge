"""The keeps-earning gate's pass line and its meters (test only, private).

The gate (keeps_earning_gate.py) injects ten faults into the fake Darkbloom and reads what the
fake itself says about each one, every SAMPLE_SECONDS of its virtual clock: is the Mac earning-
ready (Darkbloom's own base-reward verdict), is the provider up, is its admission closed, which
model is serving. Nothing here asks BloomGauge what it thinks happened. This module turns those
samples, BloomGauge's provider commands and the windows where the user asked for a change into
the pass line the 1.65 plan sets (decision 6, approved by Andrew Oct 25):

  closed     admission closed to new work at most CLOSED_SECONDS in a row, unless the user asked
  back       earning-ready again within BACK_SECONDS of a failed command or a fault
  moves      at most MOVES_PER_HOUR model changes an hour (retries of one move count once), and
             none back to the model just left within FLIP_SECONDS
  needless   BloomGauge never stops, restarts or reloads a provider that is healthy, and never
             sends a command storm (STORM_COMMANDS within STORM_SECONDS)
  dark       minutes at $0 no worse than the last release (the gate compares with its baseline
             file; the hard limits above need none)

Pure stdlib, no fake and no clock: test_keeps_earning_gate.py checks every meter on made-up
samples, including a bad actor the gate must fail.
"""

import bisect
import math
from collections import namedtuple

MINUTE = 60
SAMPLE_SECONDS = 10
CLOSED_SECONDS = 2 * MINUTE
BACK_SECONDS = 10 * MINUTE
MOVES_PER_HOUR = 2
FLIP_SECONDS = 30 * MINUTE
STORM_COMMANDS = 4
STORM_SECONDS = 10 * MINUTE
# Commands that stop the provider or ask it to start again. `enable` (launchctl enable) only
# lifts a block, it touches no process.
PROVIDER_COMMANDS = ('start', 'stop', 'restart', 'switch', 'bootstrap')

# at: the fake's clock; ready: Darkbloom's base-reward verdict; up: a provider process exists;
# closed: that process is not admitting work (draining, drained, timed out); model: what it
# serves (None while not ready).
Sample = namedtuple('Sample', 'at ready up closed model')
# at: the clock; kind: one of PROVIDER_COMMANDS or 'enable'; model: the model the command names
# (None when it names none); force: it cancels running requests.
Command = namedtuple('Command', 'at kind model force')


def within(at, windows):
    return any(start <= at <= end for start, end in windows)


def runs(samples, held):
    """The (start, end) of every run of samples where `held(sample)` is true. `end` is the first
    sample after the run (the last sample's time when the run reaches the end)."""
    found, start = [], None
    for sample in samples:
        if held(sample):
            if start is None:
                start = sample.at
        elif start is not None:
            found.append((start, sample.at))
            start = None
    if start is not None and samples:
        found.append((start, samples[-1].at + SAMPLE_SECONDS))
    return found


def closed_runs(samples, asked=()):
    """Runs of closed admission the user did not ask for, as (start, seconds)."""
    held = lambda s: s.up and s.closed and not within(s.at, asked)
    return [(start, end - start) for start, end in runs(samples, held)]


def dark_runs(samples):
    return runs(samples, lambda s: not s.ready)


def back_after(samples, since):
    """Seconds from `since` until earning-ready again: 0 when the Mac never went dark after it,
    infinity when it is still dark when the samples end."""
    live = [s for s in samples if s.at >= since]
    for _, end in dark_runs(live):
        return math.inf if end > live[-1].at else end - since  # only an open run ends past it
    return 0


def dark_seconds(samples, start=None, end=None):
    """Seconds not earning-ready in [start, end), each sample standing for the time up to the
    next one (the last one for SAMPLE_SECONDS)."""
    total = 0
    for i, sample in enumerate(samples):
        stop = samples[i + 1].at if i + 1 < len(samples) else sample.at + SAMPLE_SECONDS
        low = sample.at if start is None else max(sample.at, start)
        high = stop if end is None else min(stop, end)
        if not sample.ready and high > low:
            total += high - low
    return total


def served_changes(samples):
    """Every time the serving model changed: (at, from, to), judged on earning-ready samples."""
    changes, last = [], None
    for sample in samples:
        if not sample.ready or sample.model is None:
            continue
        if last is not None and sample.model != last:
            changes.append((sample.at, last, sample.model))
        last = sample.model
    return changes


def flip_backs(samples):
    """A model change followed by a change back to the model just left within FLIP_SECONDS."""
    changes = served_changes(samples)
    return [
        (later[0], later[1], later[2])
        for earlier, later in zip(changes, changes[1:])
        if later[2] == earlier[1] and later[0] - earlier[0] < FLIP_SECONDS
    ]


def model_moves(commands, samples, asked=()):
    """BloomGauge's commands that name a model other than the one serving when they went out,
    and the user did not ask for: the moves of decision 6. A repeat for the model the last move
    named, before that model has earned (Darkbloom's own "repeat darkbloom switch", a retry
    after a failure), is the same move; the storm and closed limits judge the repeats."""
    served_at = served_by(samples)
    moves = []
    for c in commands:
        if c.kind not in ('start', 'switch') or c.model is None or within(c.at, asked):
            continue
        if c.model == served_at(c.at):
            continue
        if moves and moves[-1].model == c.model and not any(
            s.ready and s.model == c.model for s in samples if moves[-1].at < s.at <= c.at
        ):
            continue
        moves.append(c)
    return moves


def most_in_window(times, seconds):
    """The most events inside any span of `seconds`."""
    times = sorted(times)
    best, low = 0, 0
    for high, at in enumerate(times):
        while at - times[low] >= seconds:
            low += 1
        best = max(best, high - low + 1)
    return best


def needless_commands(samples, commands, served_at, asked=()):
    """Stops, restarts and reloads sent to a provider that was serving and admitting work,
    which the user did not ask for. A command naming a different model is a move (counted
    apart), not this."""
    times = [s.at for s in samples]
    found = []
    for c in commands:
        if c.kind not in PROVIDER_COMMANDS or within(c.at, asked):
            continue
        index = bisect.bisect_right(times, c.at) - 1
        if index < 0 or not (samples[index].ready and not samples[index].closed):
            continue
        if c.kind in ('start', 'switch') and c.model not in (None, served_at(c.at)):
            continue
        found.append(c)
    return found


def served_by(samples):
    """A function: the model serving at a time (the last earning-ready sample before it)."""
    ready = [(s.at, s.model) for s in samples if s.ready and s.model]

    def served_at(at):
        model = None
        for when, name in ready:
            if when > at:
                break
            model = name
        return model

    return served_at


def measure(samples, commands, fault_at=None, clear_at=None, asked=(), since=None):
    """Everything the pass line reads, for one scenario. `fault_at` is when something failed
    (a failed command, a crash); `clear_at` when an outside fault ended (the network is back).
    `asked` holds the (start, end) windows where the user asked for a change: closed admission
    and commands inside them are theirs. Samples before `since` are the scenario's set-up and
    are not judged, but they still say which model was serving when it began."""
    served_at = served_by(samples)
    everything = samples
    if since is not None:
        samples = [s for s in samples if s.at >= since]
        commands = [c for c in commands if c.at >= since]
    provider = [c for c in commands if c.kind in PROVIDER_COMMANDS]
    closed = closed_runs(samples, asked)
    moves = model_moves(commands, everything, asked)
    reference = clear_at if clear_at is not None else fault_at
    return {
        'closed': closed,
        'longest_closed': max((seconds for _, seconds in closed), default=0),
        'back': None if reference is None else back_after(samples, reference),
        'dark_minutes': round(dark_seconds(samples) / MINUTE, 1),
        'commands': len(provider),
        'storm': most_in_window([c.at for c in provider if not within(c.at, asked)], STORM_SECONDS),
        'moves': len(moves),
        'moves_an_hour': most_in_window([c.at for c in moves], 3600),
        'changes': served_changes(samples),
        'flips': flip_backs(samples),
        'needless': needless_commands(samples, commands, served_at, asked),
        'forced': [c for c in commands if c.force],
    }


def verdict(measures, limits=None):
    """The pass line against one scenario's measures: a list of what failed (empty: pass).
    `limits` may relax a number for a fault that needs it, with the reason in the scenario."""
    limit = {
        'closed': CLOSED_SECONDS,
        'back': BACK_SECONDS,
        'moves': MOVES_PER_HOUR,
        'storm': STORM_COMMANDS,
        'needless': 0,
        'commands': None,
    }
    limit.update(limits or {})
    fails = []
    if measures['longest_closed'] > limit['closed']:
        fails.append('admission stayed closed to new work for %.1f min (limit %.0f min)' % (
            measures['longest_closed'] / MINUTE, limit['closed'] / MINUTE))
    back = measures['back']
    if back is not None and back > limit['back']:
        took = 'never earned again' if back == math.inf else 'took %.1f min to earn again' % (
            back / MINUTE)
        fails.append('%s (limit %.0f min)' % (took, limit['back'] / MINUTE))
    if measures['moves_an_hour'] > limit['moves']:
        fails.append('%d model moves inside an hour (limit %d)' % (
            measures['moves_an_hour'], limit['moves']))
    if measures['flips']:
        fails.append('moved back to %s within %.0f min of leaving it' % (
            measures['flips'][0][2], FLIP_SECONDS / MINUTE))
    if measures['storm'] > limit['storm']:
        fails.append('%d provider commands inside %.0f min (limit %d)' % (
            measures['storm'], STORM_SECONDS / MINUTE, limit['storm']))
    if len(measures['needless']) > limit['needless']:
        fails.append('%d stop/restart commands sent to a provider that was serving (limit %d)' % (
            len(measures['needless']), limit['needless']))
    if limit['commands'] is not None and measures['commands'] > limit['commands']:
        fails.append('%d provider commands (limit %d)' % (measures['commands'], limit['commands']))
    return fails
