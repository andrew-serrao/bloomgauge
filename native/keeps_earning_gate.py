"""The keeps-earning gate: one command that runs before every release (test only, private).

    pnpm gate                      run every scenario, print the scorecard
    pnpm gate --list               list the scenarios
    pnpm gate --only TEXT ...      run the scenarios whose name has TEXT
    pnpm gate --story              also print the story of each red scenario
    pnpm gate --json PATH          also write the scorecard as JSON
    pnpm gate --record             write keeps_earning_baseline.json from this run

(`pnpm gate` is `/usr/bin/python3 native/keeps_earning_gate.py`; release_check.py runs the same
script with the bundled Python.)

It injects ten kinds of fault into the fake Darkbloom (test_keeps_earning_replay.py: long
requests that outlast a drain or a live switch, a Manager turned On while busy, a tap on the
serving model, a move that fails at once, a launch agent a timed-out drain left disabled, a
network drop, a crash, a restart of BloomGauge, a pause on battery that has to end) and judges
every run by what the fake itself
says, with the pass line of the 1.65 plan (decision 6, approved by Andrew Oct 25), written in
keeps_earning_meters.py:

  - admission closed to new work at most 2 minutes in a row, unless the user asked for it
  - earning again within 10 minutes of a failed command
  - at most 2 model moves an hour, none back to the model just left within 30 minutes
  - BloomGauge never stops or restarts a provider that is serving, and never sends a storm
  - minutes at $0 no worse than the last release (keeps_earning_baseline.json)

A request nobody could see is the one exception to the first line: BloomGauge's automatic
restart (Andrew, Oct 21) cancels it after 20 minutes, and the scenarios allow exactly that.

Exit code 0: every scenario passes and none spends more minutes at $0 than the baseline.
Exit code 1: the pass line is broken; the release is blocked. The scorecard says where.
Exit code 2: the gate could not judge (a scenario crashed twice, the baseline is missing, a name
matched nothing). A release needs 0, so this blocks too: fix the gate, then run it again.
"""

import argparse
import inspect
import json
import math
import os
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASELINE = HERE / 'keeps_earning_baseline.json'
# The fake's threads share one virtual clock, so a run can differ by a few seconds from the next.
# A scenario spends more minutes at $0 than the baseline only past this much (the larger one).
ALLOWANCE_MINUTES = 1.0
ALLOWANCE_SHARE = 0.05
PASS_LINE = (
    'closed to new work at most 2 min unless asked; earning again within 10 min of a failed '
    'command;\nat most 2 moves an hour, none back within 30 min; no needless stop or restart; '
    'minutes at $0 no worse than the last release.'
)


class GateError(Exception):
    """The gate cannot judge (exit code 2)."""


def flat(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flat(item)
        else:
            yield item


def short_id(test):
    """`Class.test_name`: the scenario's name in the baseline and for --only."""
    return test.id().split('.', 1)[-1]


def load():
    """The scenarios module and its tests in file order. The marks that let pnpm test list a red
    scenario as an expected failure are decided when the module loads, so they are switched off
    first; a module another test already loaded keeps them, and the gate refuses to run."""
    os.environ['GUARDIAN_STRICT'] = '1'
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    try:
        import test_keeps_earning_replay as scenarios
    except ImportError as error:
        raise GateError('the scenarios did not load: %s' % error)
    tests = list(flat(unittest.defaultTestLoader.loadTestsFromModule(scenarios)))

    def order(test):
        return (
            inspect.getsourcelines(type(test))[1],
            inspect.getsourcelines(getattr(test, test._testMethodName))[1],
        )

    tests.sort(key=order)
    refuse_marked(tests)
    return scenarios, tests


def refuse_marked(tests):
    """A scenario still marked as an expected failure would pass while it is red."""
    for test in tests:
        if getattr(getattr(test, test._testMethodName), '__unittest_expecting_failure__', False):
            raise GateError(
                '%s is marked as an expected failure: run the gate in a process of its own'
                % short_id(test)
            )


def fault_of(test):
    return getattr(type(test), 'FAULT', type(test).__name__)


def waits_for(test):
    return getattr(getattr(test, test._testMethodName), 'gate_waits_for', None)


def attempt(scenarios, test):
    """Run one scenario: ('pass' | 'fail' | 'error', text, seconds). A scenario that never
    reached its judgment passed nothing, so it is an error."""
    scenarios.RESULTS.pop(test.id(), None)
    result = unittest.TestResult()
    started = time.monotonic()
    test.run(result)
    seconds = time.monotonic() - started
    if result.errors:
        return 'error', result.errors[0][1], seconds
    if result.failures:
        return 'fail', result.failures[0][1], seconds
    if result.skipped or result.expectedFailures or result.unexpectedSuccesses:
        return 'error', 'the scenario was skipped or marked as an expected failure', seconds
    if test.id() not in scenarios.RESULTS:
        return 'error', 'the scenario ended without judging its run', seconds
    return 'pass', '', seconds


def story_of(text):
    """The assertion message of a failure: the reasons, then the replay's story."""
    marker = 'AssertionError: '
    return text.split(marker, 1)[-1].strip() if marker in text else text.strip()


def run_scenario(scenarios, test):
    outcome, text, seconds = attempt(scenarios, test)
    first_error = None
    if outcome == 'error':
        # A crash of the harness (a race in the fake, a full disk) is not a verdict on the app.
        # Once more, and say so; an assertion that fails is never run again.
        first_error = text.strip().splitlines()[-1] if text.strip() else 'error'
        outcome, text, again = attempt(scenarios, type(test)(test._testMethodName))
        seconds += again
    judged = scenarios.RESULTS.get(test.id())
    waits = waits_for(test)
    return {
        'id': short_id(test),
        'fault': fault_of(test),
        'name': judged['name'] if judged else short_id(test),
        'status': outcome,
        'fails': list(judged['fails']) if judged else [],
        'measures': judged['measures'] if judged else None,
        'text': story_of(text) if outcome != 'pass' else '',
        'seconds': round(seconds, 1),
        'rerun_after': first_error,
        'waits_for': {'item': waits[0], 'reason': waits[1]} if waits else None,
    }


def read_baseline(path):
    try:
        data = json.loads(Path(path).read_text())
        return {key: float(value) for key, value in data['dark_minutes'].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise GateError(
            '%s is missing or unreadable (%s); record it with --record' % (Path(path).name, error)
        )


def worse_than_baseline(results, baseline):
    """(result, before, now) for every scenario that spent more minutes at $0 than it did when
    the baseline was recorded, past the allowance."""
    found = []
    for result in results:
        before = baseline.get(result['id'])
        if before is None or result['measures'] is None:
            continue
        now = result['measures']['dark_minutes']
        if now > before + max(ALLOWANCE_MINUTES, ALLOWANCE_SHARE * before):
            found.append((result, before, now))
    return found


def write_baseline(path, results):
    red = [r['id'] for r in results if r['status'] != 'pass']
    data = {
        'about': 'Minutes at $0 of each keeps-earning scenario, from the run recorded with '
        '`python3 native/keeps_earning_gate.py --record`. The gate fails a scenario that spends '
        'more minutes at $0 than this (past a small allowance). Record again after a release.',
        'recorded': time.strftime('%Y-%m-%d'),
        'red_when_recorded': red,
        'dark_minutes': {r['id']: r['measures']['dark_minutes'] for r in results},
    }
    Path(path).write_text(json.dumps(data, indent=2) + '\n')
    return red


def plain(value):
    """JSON-safe: namedtuples and tuples as lists, never-earning as "never"."""
    if hasattr(value, '_asdict'):
        return plain(value._asdict())
    if isinstance(value, float) and math.isinf(value):
        return 'never'
    if isinstance(value, dict):
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(item) for item in value]
    return value


def minutes(seconds):
    return '%.1f' % (seconds / 60)


def cells(result, baseline):
    measures = result['measures']
    if measures is None:
        return ['-'] * 5
    back = measures['back']
    return [
        minutes(measures['longest_closed']),
        '-' if back is None else 'never' if back == math.inf else minutes(back),
        str(measures['moves_an_hour']),
        '%.1f' % measures['dark_minutes'],
    ] + (['%.1f' % baseline[result['id']]] if result['id'] in baseline else ['-'])


def scorecard(results, baseline, worse, story):
    lines = [
        'Keeps-earning gate: %d runs on the fake Darkbloom (1.65 plan, decision 6)' % len(results),
        PASS_LINE,
        '',
        '%-62s %6s %6s %6s %6s %6s'
        % ('  (minutes; moves: the most in an hour)', 'closed', 'back', 'moves', '$0 min', 'last'),
    ]
    heading = None
    for result in results:
        if result['fault'] != heading:
            heading = result['fault']
            lines.append(heading)
        status = {'pass': 'PASS', 'fail': 'FAIL'}.get(result['status'], 'ERROR')
        lines.append(
            '  %-5s %-54s %6s %6s %6s %6s %6s'
            % ((status, result['name'][:54]) + tuple(cells(result, baseline)))
        )
        if result['rerun_after']:
            lines.append('        (rerun once after a harness error: %s)' % result['rerun_after'])
    red = [r for r in results if r['status'] == 'fail']
    broke = [r for r in results if r['status'] == 'error']
    lines.append('')
    for result in red:
        lines.append('FAIL  %s' % result['name'])
        for reason in result['fails']:
            lines.append('        %s' % reason)
        if result['waits_for']:
            lines.append('        waits for %(item)s: %(reason)s' % result['waits_for'])
        if story:
            lines.extend('        | ' + text for text in result['text'].splitlines())
    for result in broke:
        lines.append('ERROR %s' % result['name'])
        lines.extend('        ' + text for text in result['text'].strip().splitlines()[-6:])
    for item, before, now in worse:
        lines.append(
            'WORSE %s: %.1f min at $0 (%.1f at the last release)' % (item['name'], now, before)
        )
    forced = [r['name'] for r in results if r['measures'] and r['measures']['forced']]
    if forced:
        lines.append(
            'Cancelled a running request (the automatic restart, Andrew Oct 21) in: %s'
            % '; '.join(forced)
        )
    new = [r['name'] for r in results if r['id'] not in baseline and r['measures']]
    if baseline and new:
        lines.append('Not in the baseline yet (--record adds them): %s' % '; '.join(new))
    passed = sum(1 for r in results if r['status'] == 'pass')
    if broke:
        verdict = 'NOT JUDGED: %d of %d runs crashed twice' % (len(broke), len(results))
    elif red or worse:
        verdict = 'FAIL: the release is blocked (%d runs break the pass line, %d spend more ' % (
            len(red), len(worse)) + 'minutes at $0)'
    else:
        verdict = 'PASS: Darkbloom keeps earning in all %d runs' % len(results)
    lines.append('')
    lines.append('%d of %d runs pass. %s' % (passed, len(results), verdict))
    return '\n'.join(lines)


def choose(tests, only):
    if not only:
        return tests
    chosen = [
        test
        for test in tests
        if any(text.lower() in (short_id(test) + ' ' + fault_of(test)).lower() for text in only)
    ]
    if not chosen:
        raise GateError('no scenario matches %s (see --list)' % ' '.join(only))
    return chosen


def listing(tests):
    lines = []
    for test in tests:
        waits = waits_for(test)
        lines.append('%-34s %s%s' % (
            fault_of(test), short_id(test), '  (waits for %s)' % waits[0] if waits else ''))
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--list', action='store_true', help='list the scenarios and stop')
    parser.add_argument('--only', nargs='+', metavar='TEXT', help='run the scenarios matching TEXT')
    parser.add_argument('--story', action='store_true', help='print the story of each red run')
    parser.add_argument('--json', metavar='PATH', help='also write the scorecard as JSON')
    parser.add_argument('--record', action='store_true', help='write the baseline from this run')
    parser.add_argument('--baseline', default=str(BASELINE), help='the baseline file to use')
    args = parser.parse_args(argv)
    try:
        scenarios, tests = load()
        if args.list:
            print(listing(tests))
            return 0
        if args.record and args.only:
            raise GateError('--record needs the whole run: drop --only')
        tests = choose(tests, args.only)
        baseline = {} if args.record else read_baseline(args.baseline)
    except GateError as error:
        print('keeps-earning gate: %s' % error, file=sys.stderr)
        return 2
    started = time.monotonic()
    results = [run_scenario(scenarios, test) for test in tests]
    worse = [] if args.record else worse_than_baseline(results, baseline)
    print(scorecard(results, baseline, worse, args.story))
    print('(%d s)' % (time.monotonic() - started))
    crashed = any(r['status'] == 'error' for r in results)
    code = 2 if crashed else int(any(r['status'] == 'fail' for r in results) or bool(worse))
    if args.json:
        report = {
            'passed': code == 0,
            'exit': code,
            'scenarios': results,
            'worse': [{'id': r['id'], 'before': b, 'now': n} for r, b, n in worse],
        }
        Path(args.json).write_text(json.dumps(plain(report), indent=2) + '\n')
    if args.record:
        if crashed:
            print('keeps-earning gate: not recorded, a run crashed', file=sys.stderr)
            return 2
        red = write_baseline(args.baseline, results)
        print('recorded %s (%d red runs: the baseline only stops them getting worse)' % (
            Path(args.baseline).name, len(red)))
        return 0
    return code


if __name__ == '__main__':
    sys.exit(main())
