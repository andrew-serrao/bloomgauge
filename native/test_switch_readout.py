"""The switch readout engine (switch_readout.py): the golden payloads of the approved design
replayed through build(), the steady chain from readings, the recorder and its file, and the
Optimizer.switch call sites."""

import copy
import json
import math
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import model_readiness as mr
import optimizer
import switch_readout as sr
import test_demand_controller
import test_manual_runtime
import test_optimizer
import test_prewarm
from autopilot import DarkbloomCantTakeCommands
from history import History
from model_combinations import selection_key
from prewarm import WarmupError
from serving_trust import daemon_authorized

NATIVE = Path(__file__).resolve().parent
GOLDEN = json.loads((NATIVE / 'switch_readout_golden.json').read_text())
# The golden's clocks are America/Chicago in October (CDT, UTC-5), whatever this machine's zone.
CDT = -5 * 3600


def chicago(epoch, with_seconds=False):
    return sr.clock_text(time.gmtime(math.floor(epoch + 1e-6) + CDT), with_seconds)


def golden_records(case):
    """The recorder's record for every phase of a golden case. The file stores what the
    recorder keeps per attempt; the rest of a record comes from the story around it: the request
    id and attempt number, the model a failed pick goes back to, why the pick was abandoned, and
    since when nothing was counted when a switch begins during an outage."""
    phases = case['phases']
    records = []
    for index, phase in enumerate(phases):
        record = copy.deepcopy(phase['record'])
        record['id'] = case['id']
        record['attempt'] = index + 1
        following = phases[index + 1]['record'] if index + 1 < len(phases) else None
        if following and following['kind'] == 'restoring':
            record['restoreTo'] = following['to']
        before = phases[index - 1]['record'] if index else None
        if before and before['kind'] == 'notready' and record['kind'] == 'switching':
            record['notEarningSince'] = before['lastReadyAt']
        if record['kind'] == 'restoring':
            record['prior'] = phase['snapshots'][0]['expected']['prior']
        records.append(record)
    return records


def snapshots(*, steady):
    for case in GOLDEN['cases']:
        records = golden_records(case)
        for phase, record in zip(case['phases'], records):
            if phase['steady'] == steady:
                for snap in phase['snapshots']:
                    yield f'{case["id"]}/{phase["index"]}/{snap["label"]}', record, snap


GPT = 'gpt-oss-20b'
GEMMA = 'gemma-4-26b-qat-4bit'
QWEN = 'qwen3.5-35b-a3b'


def daemon(now, models=(GPT,), warm=None, **over):
    """A healthy provider's daemon-state at `now`: the models advertised and loaded, the network
    accepting this Mac, a session that began 1000 s ago."""
    raw = {
        'written_at': now - 1,
        'started_at': now - 1000,
        'pid': 4242,
        'attestation_public_key': 'device-key',
        'advertised_models': list(models),
        'warm_models': list(models if warm is None else warm),
        'trust': {'status': 'online', 'trust_level': 'hardware'},
    }
    raw.update(over)
    return raw


def passed(raw, at):
    """The warm-up record of a check that passed for this session and its models."""
    return {
        'session': mr.session_key(raw),
        'model': selection_key(raw['advertised_models']),
        'status': 'ready',
        'verifiedAt': at,
    }


def readings(raw, proof, **over):
    inputs = {
        'raw': raw,
        'proof': proof,
        'verified': True,
        'pending': False,
        'authorized': None,
        'model': selection_key((raw or {}).get('advertised_models')),
    }
    inputs.update(over)
    return inputs


def steady(inputs, now):
    return sr.build(None, inputs, now, clock=chicago)


def states(payload):
    return [light['state'] for light in payload['stages']]


def facts(payload):
    return [light['fact'] for light in payload['stages']]


def row_states(payload):
    return [row['state'] for row in payload['rows']]


class CatalogTests(unittest.TestCase):
    def test_rows_and_lights_are_the_contracts(self):
        self.assertEqual(list(sr.LIGHTS), GOLDEN['stages'])
        self.assertEqual(
            [{'id': i, 'step': n, 'light': light} for i, n, light in sr.ROWS],
            [{k: r[k] for k in ('id', 'step', 'light')} for r in GOLDEN['rowCatalog']],
        )


class GoldenReplayTests(unittest.TestCase):
    """build() returns, at each snapshot's instant, the payload the approved design shows."""

    def replay(self, steady):
        seen = 0
        for name, record, snap in snapshots(steady=steady):
            with self.subTest(name):
                got = sr.build(record, None, snap['now'], clock=chicago)
                self.assertEqual(got, snap['expected'])
                seen += 1
        return seen

    def test_every_switching_payload(self):
        self.assertEqual(self.replay(False), 26)

    def test_every_steady_payload_from_its_recorded_rows(self):
        self.assertEqual(self.replay(True), 10)


# The Oct 14 outage (stall report section 4), as the readings it left.
STARTED = 1792014417  # 4:46:57 PM, the provider session the outage found
VERIFIED = 1792014458  # 4:47:38 PM, its warm-up check
LAST_READY = 1792016703.6  # 5:25:03.6 PM, the last ready second
REFUSED = {  # 5:25:05 PM: the reload Darkbloom refused
    'model': GPT,
    'at': 1792016705.0,
    'message': 'Insufficient memory (13.5 GB free, need 18.0 GB) to load gpt-oss-20b',
}
START = 1791987160  # the 'start' case: this provider session began, 9:09 AM


def outage_readings(now):
    """The outage chain's readings at one of the golden's instants, or None."""
    if now == 1792016695:  # 5:24:55 PM: ready
        raw = daemon(now, started_at=STARTED)
        return readings(raw, passed(raw, VERIFIED))
    if now in (1792016710, 1792016750):  # out of memory, the warm-up check still on file
        raw = daemon(now, warm=[], started_at=STARTED, last_model_load_error=REFUSED)
        return readings(raw, passed(raw, VERIFIED), lastReadyAt=LAST_READY)
    if now in (1792016825, 1792016890):  # the check lost (5:28 PM: "Not checked yet")
        raw = daemon(now, warm=[], started_at=STARTED, last_model_load_error=REFUSED)
        return readings(raw, {}, lastReadyAt=LAST_READY)
    if now == 1792017145:  # 5:32:25 PM: back in memory, nobody checked it
        raw = daemon(now, started_at=STARTED)
        return readings(raw, {}, lastReadyAt=LAST_READY)
    return None


def start_readings(now):
    """The 'start' case: BloomGauge just opened and the readings arrive one by one."""
    if now == 1791987161:  # nothing read yet
        return readings({}, {}, model=GEMMA)
    if now == 1791987164.5:  # Darkbloom is up and loading its models
        raw = {
            'written_at': now - 0.5,
            'started_at': START,
            'pid': 4242,
            'startup_preload_pending_models': [GEMMA],
        }
        return readings(raw, {}, model=GEMMA)
    raw = daemon(now, models=(GEMMA,), started_at=START, written_at=now - 1.5)
    if now == 1791987166:  # the warm-up check passed, no reading since
        return readings(raw, passed(raw, now))
    if now == 1791987168:  # the first reading after it
        raw['written_at'] = now - 0.5
        return readings(raw, passed(raw, 1791987166))
    return None


def pinned(payload):
    """What the golden fixes for a steady card: the kind, each light's state, note and caption,
    each row's state. (The wording of rows and the log is the collector's own.)"""
    return {
        'kind': payload['kind'],
        'to': payload['to'],
        'lights': [(s['id'], s['state'], s['note'], s['fact']) for s in payload['stages']],
        'rows': [(r['id'], r['state']) for r in payload['rows']],
    }


class SteadyGoldenTests(unittest.TestCase):
    """The outage and 'start' cases of the golden, rebuilt from the readings behind them."""

    def test_the_golden_steady_snapshots_from_readings(self):
        seen = 0
        for name, _, snap in snapshots(steady=True):
            now = snap['now']
            inputs = outage_readings(now) if name.startswith('outage') else start_readings(now)
            with self.subTest(name):
                self.assertIsNotNone(inputs)
                self.assertEqual(pinned(steady(inputs, now)), pinned(snap['expected']))
                seen += 1
        self.assertEqual(seen, 10)

    def test_ready_says_since_when(self):
        now = 1792016695
        got = steady(outage_readings(now), now)
        self.assertEqual((got['kind'], got['readySince']), ('ready', VERIFIED))
        self.assertEqual(got['now']['text'], '')  # the tracker's log tells the story, not this

    def test_not_ready_says_since_when(self):
        got = steady(outage_readings(1792016710), 1792016710)
        self.assertEqual((got['kind'], got['lastReadyAt']), ('notready', LAST_READY))
        rows = {r['id']: r['detail'] for r in got['rows']}
        self.assertEqual(rows['done'], 'Not earning since 5:25 PM')
        self.assertEqual(rows['load'], 'Reload refused at 5:25:05 PM: 13.5 GB free, needs 18.0 GB')

    def test_the_5_28_pm_screenshot(self):
        """Stall report section 5: Check dash (No switch), Darkbloom green, Load red, Network
        green, Test empty (Not checked), Earn red; Darkbloom's own statistics said unchecked."""
        now = 1792016891  # 5:28:11 PM
        raw = daemon(now, warm=[], started_at=STARTED, last_model_load_error=REFUSED)
        proof = {'status': 'waiting'}  # the warm-up check no longer stands
        self.assertEqual(mr.readiness(raw, proof, now, True, False)['verify'], 'unchecked')
        got = steady(readings(raw, proof, lastReadyAt=LAST_READY), now)
        self.assertEqual(got['kind'], 'notready')
        self.assertEqual(states(got), ['na', 'ok', 'bad', 'ok', 'pending', 'bad'])
        self.assertEqual(
            facts(got),
            ['No switch', 'Running', 'Not loaded', 'Online', 'Not checked', 'Not earning'],
        )


class ReadinessLinkTests(unittest.TestCase):
    """model_readiness.readiness_link names the link readiness() stops at, for every link."""

    NOW = 1792016000.0

    def scenarios(self):
        """link -> (raw, proof, the other arguments of readiness())"""
        now = self.NOW
        raw = daemon(now)
        proof = passed(raw, now - 100)
        pair = daemon(now, models=(GEMMA, GPT))
        half = daemon(now, models=(GEMMA, GPT), warm=[GPT])
        return {
            'choose': (daemon(now, models=(GEMMA, GPT, QWEN)), {}, {}),
            'stale': (daemon(now, written_at=now - 20), proof, {}),
            'identity': (raw, proof, {'identity_verified': False}),
            'busy': (raw, proof, {'pending': True}),
            'trust': (daemon(now, trust={'status': 'connecting'}), proof, {}),
            'closed': (daemon(now, lifecycle={'outcome': 'timedOut'}), proof, {}),
            'clearing': (raw, proof, {'authorized': False}),
            'unverified': (raw, {}, {}),
            'not-loaded': (daemon(now, warm=[]), proof, {}),
            'partial': (half, passed(half, now - 100), {}),
            'no-sample': (raw, passed(raw, now + 1), {}),
            'counting': (raw, proof, {}),
            'counting a pair': (pair, passed(pair, now - 100), {}),
        }

    def args(self, how):
        args = {'identity_verified': True, 'pending': False, 'authorized': None}
        args.update(how)
        return args

    def test_the_link_is_the_first_to_fail(self):
        for name, (raw, proof, how) in self.scenarios().items():
            with self.subTest(name):
                link = mr.readiness_link(raw, proof, self.NOW, **self.args(how))
                self.assertEqual(link, name.split()[0])

    def test_readiness_says_the_same(self):
        said = {
            'choose': lambda r: r['detail'].startswith('Per-model statistics need one model'),
            'stale': lambda r: (
                r['detail']
                in (mr.STARTING, 'Statistics paused · waiting for fresh model readings.')
            ),
            'identity': lambda r: 'verifying this Mac' in r['detail'],
            'busy': lambda r: 'switching, loading or pre-warming' in r['detail'],
            'trust': lambda r: 'provider is not ready to serve' in r['detail'],
            'closed': lambda r: 'not admitting work' in r['detail'],
            'clearing': lambda r: r['detail'] == mr.UNAUTHORIZED,
            'unverified': lambda r: r.get('verify') == 'unchecked',
            'not-loaded': lambda r: (
                r['status'] == 'paused'
                and ("isn't loaded" in r['detail'] or 'a pair counts only' in r['detail'])
            ),
            'partial': lambda r: r['status'] == 'partial',
            'no-sample': lambda r: 'first sample after pre-warm' in r['detail'],
            'counting': lambda r: r['counting'] is True,
        }
        self.assertEqual(sorted(said), sorted(mr.LINKS))
        for name, (raw, proof, how) in self.scenarios().items():
            with self.subTest(name):
                result = mr.readiness(raw, proof, self.NOW, **self.args(how))
                # exactly one reading of the result matches: this link
                self.assertEqual(
                    [k for k in said if said[k](result)], [name.split()[0]], result['detail']
                )


class Ticker:
    """A settable clock standing in for time.time."""

    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now


def readout(path=None, now=0.0, **kw):
    kw.setdefault('clock', chicago)
    return sr.SwitchReadout(path, now=Ticker(now), **kw)


def feed(ro, case, index):
    """Replay phase `index` of a golden switching case into the recorder, in time order, the way
    Optimizer.switch calls it. Returns when the attempt ended (the golden's later `done` updates,
    "First paid request 12 s later", come from the switch probe after the switch returned: the
    recorder does not take them)."""
    phases = case['phases']
    rec = golden_records(case)[index]
    ro.begin(
        kind=rec['kind'],
        request_id=case['id'],
        from_model=rec['from'],
        to_model=rec['to'],
        by=rec['by'],
        by_text=rec['byText'],
        estimate=rec['estimateSeconds'],
        prior=rec.get('prior'),
        at=rec['startedAt'],
    )
    if rec.get('restoreTo'):
        ro.plan_restore(rec['restoreTo'])
    last = phases[index + 1]['record']['startedAt'] if index + 1 < len(phases) else math.inf
    items = []
    for row_id in sr.ROW_IDS:
        for at, state, detail, fact in sr.events(rec, row_id):
            items.append((at, len(items), 'row', (row_id, state, detail, fact)))
    done = [e for e in items if e[3][0] == 'done' and e[3][1] == 'ok']
    failed = [e for e in items if e[3][1] in ('bad', 'held')]
    ended = max(e[0] for e in items if e[3][1] in ('stop', 'bad', 'held')) if failed else done[0][0]
    have = len(ro.record()['log'])
    for at, title, text in list(sr.log_entries(rec, math.inf))[have:]:
        if at < last:
            items.append((at, len(items), 'log', (title, text)))
    for at, _, what, args in sorted(items):
        if at > ended:
            continue  # after the switch returned
        if what == 'row':
            ro.row(*args, at=at, next_try=rec['nextTryAt'] if args[1] == 'held' else None)
        else:
            ro.log(*args, at=at)
    ro.end(at=ended)
    return ended


class RecorderReplayTests(unittest.TestCase):
    """The recorder, called with the golden's steps, keeps what the golden's records hold: build()
    of what it kept gives the golden's payloads."""

    def test_the_switching_cases_through_the_recorder(self):
        seen = 0
        for case in GOLDEN['cases']:
            if case['id'] in ('outage', 'start'):
                continue
            ro = readout()
            for index, phase in enumerate(case['phases']):
                ended = feed(ro, case, index)
                record = ro.record()
                records = golden_records(case)[index]
                # the switch probe's later update of the `done` row is not the recorder's
                late = [at for at, *_ in sr.events(records, 'done') if at > ended]
                for snap in phase['snapshots']:
                    if late and snap['now'] >= min(late):
                        continue
                    with self.subTest(f'{case["id"]}/{index}/{snap["label"]}'):
                        self.assertEqual(sr.payload(record, snap['now'], chicago), snap['expected'])
                        seen += 1
        self.assertEqual(seen, 21)

    def test_fail_stops_the_steps_that_never_ran(self):
        """fail() writes the rows the golden shows after a failed load."""
        case = next(c for c in GOLDEN['cases'] if c['id'] == 'restore')
        rec = golden_records(case)[0]
        ro = readout()
        ro.begin(from_model=rec['from'], to_model=rec['to'], by='you', at=rec['startedAt'])
        for row_id in ('req', 'pre', 'purge', 'budget', 'cmd', 'sess', 'load', 'trust', 'roster'):
            for at, state, detail, fact in sr.events(rec, row_id):
                if at < 1792015724:
                    ro.row(row_id, state, detail, fact, at=at)
        ro.fail(
            'load', 'Not enough memory: 19.6 GB free, needs 27.8 GB', 'Out of memory', at=1792015724
        )
        mine = ro.record()['rows']
        for row_id in ('roster', 'decode', 'done', 'load'):
            self.assertEqual(mine[row_id][-1], list(list(sr.events(rec, row_id))[-1]), row_id)

    def test_the_log_carries_into_the_restore(self):
        case = next(c for c in GOLDEN['cases'] if c['id'] == 'restore')
        ro = readout()
        feed(ro, case, 0)
        self.assertEqual(len(ro.record()['log']), 2)
        ro.begin(kind='restoring', from_model=QWEN, to_model=GEMMA, by='bloomgauge', at=1792015731)
        got = ro.record()
        self.assertEqual((got['id'], got['attempt'], len(got['log'])), ('restore', 2, 2))


def ready_readings(now, model=GPT):
    """A model that has been serving for a while: the chain counts."""
    raw = daemon(now, models=(model,), started_at=now - 3000)
    return readings(raw, passed(raw, now - 2900))


def lost_readings(now, model=GPT, **over):
    """The model is not in memory and the warm-up check is gone."""
    raw = daemon(now, models=(model,), warm=[], started_at=now - 3000)
    return readings(raw, {}, **over)


def case_of(case_id):
    return next(c for c in GOLDEN['cases'] if c['id'] == case_id)


class KindSequenceTests(unittest.TestCase):
    """What the page sees as a switch runs: the kinds in order, over view() as it polls."""

    def kinds(self, ro, case, index, inputs):
        return [
            ro.view(inputs(snap['now']), snap['now'])['kind']
            for snap in case['phases'][index]['snapshots']
        ]

    def test_switching_then_done(self):
        case = case_of('normal')
        ro = readout()
        feed(ro, case, 0)
        got = self.kinds(ro, case, 0, lambda now: ready_readings(now, GPT))
        self.assertEqual(got, ['switching'] * 8 + ['done'] * 2)

    def test_switching_held_switching_done(self):
        case = case_of('held')
        ro = readout()
        feed(ro, case, 0)
        # the old model keeps serving while the switch waits
        got = self.kinds(ro, case, 0, lambda now: ready_readings(now, GEMMA))
        held = ro.view(ready_readings(1792018144, GEMMA), 1792018144)
        self.assertEqual(
            (got, held['kind'], held['nextTryAt'], held['id'], held['attempt']),
            (['held', 'held'], 'held', 1792019040, 'held', 1),
        )
        feed(ro, case, 1)
        got = self.kinds(ro, case, 1, lambda now: ready_readings(now, GPT))
        retry = ro.view(ready_readings(1792019062, GPT), 1792019062)
        self.assertEqual(
            (got, retry['id'], retry['attempt']), (['switching'] * 2 + ['done'], 'held', 2)
        )

    def test_switching_failed_restoring_restored(self):
        case = case_of('restore')
        ro = readout()
        feed(ro, case, 0)
        got = self.kinds(ro, case, 0, lambda now: lost_readings(now, GEMMA))
        feed(ro, case, 1)
        got += self.kinds(ro, case, 1, lambda now: ready_readings(now, GEMMA))
        self.assertEqual(
            got,
            ['switching', 'switching', 'failed', 'restoring', 'restoring', 'restored', 'restored'],
        )
        again = ro.view(ready_readings(1792015800, GEMMA), 1792015800)
        self.assertEqual(
            (again['id'], again['attempt'], again['prior']['stage']), ('restore', 2, 'load')
        )

    def test_ready_notready_switching_done(self):
        case = case_of('outage')
        ro = readout()
        seen = []

        def poll(now, inputs):
            seen.append(ro.view(inputs, now)['kind'])

        poll(1792016695, outage_readings(1792016695))
        poll(1792016703.6, ready_readings(1792016703.6, GPT))  # the last ready second
        for now in (1792016710, 1792016750, 1792016825, 1792016890, 1792017145):
            poll(now, outage_readings(now))
        feed(ro, case, 2)
        for snap in case['phases'][2]['snapshots']:
            poll(snap['now'], ready_readings(snap['now'], GEMMA))
        self.assertEqual(
            seen,
            ['ready', 'ready', 'notready', 'notready', 'notready', 'notready', 'notready']
            + ['switching', 'switching', 'done', 'done'],
        )
        # the switch began while nothing was counted: since when
        mine = ro.record()
        self.assertEqual(mine['notEarningSince'], 1792016703.6)
        self.assertEqual(mine['log'][0][1], 'GPT-OSS 20B is serving')

    def test_the_outage_switch_payload(self):
        """The golden's Manager home switch, whole, after the steady phases before it."""
        case = case_of('outage')
        ro = readout()
        for now in (1792016695, 1792016703.6):
            ro.view(ready_readings(now, GPT), now)
        for now in (1792016710, 1792017145):
            ro.view(outage_readings(now), now)
        feed(ro, case, 2)
        for snap in case['phases'][2]['snapshots']:
            got = ro.view(ready_readings(snap['now'], GEMMA), snap['now'])
            want = snap['expected']
            with self.subTest(snap['now']):
                late = snap['now'] > 1792017243.3 + 1
                if late:
                    continue  # the probe's "Test request served" comes later
                keep = ('attempt', 'log')
                self.assertEqual(
                    {k: v for k, v in got.items() if k not in keep},
                    {k: v for k, v in want.items() if k not in keep},
                )
                # the story so far is the tracker's; from the switch on it is the golden's
                story = [e for e in got['log'] if e['at'] >= want['startedAt']]
                self.assertEqual(story, [e for e in want['log'] if e['at'] >= want['startedAt']])

    def test_checking_then_ready(self):
        ro = readout()
        got = []
        for snap in case_of('start')['phases'][0]['snapshots']:
            got.append(ro.view(start_readings(snap['now']), snap['now'])['kind'])
        self.assertEqual(got, ['checking', 'checking', 'checking', 'ready'])


class PrecedenceTests(unittest.TestCase):
    """The attempt that ran, and the live readings, decide the card together."""

    def ended(self, case_id, index=0):
        ro = readout()
        case = case_of(case_id)
        for i in range(index + 1):
            ended = feed(ro, case, i)
        return ro, ended

    def test_a_running_attempt_wins_over_any_reading(self):
        ro = readout()
        ro.begin(from_model=GEMMA, to_model=GPT, by='you', at=1000)
        ro.row('req', 'ok', 'You picked GPT-OSS 20B in Manual', at=1000)
        for inputs in (ready_readings(1010, GEMMA), lost_readings(1010, GEMMA), readings({}, {})):
            got = ro.view(inputs, 1010)
            self.assertEqual((got['kind'], got['to']), ('switching', GPT))

    def test_no_record_and_a_switch_pending_says_checking(self):
        """A switch BloomGauge did not record (the Manager's own restore, say) is Checking, with
        only what the readings are sure of."""
        got = readout().view(dict(ready_readings(1000, GPT), pending=True), 1000)
        self.assertEqual(got['kind'], 'checking')
        self.assertEqual(states(got), ['na', 'ok', 'ok', 'ok', 'pending', 'pending'])
        self.assertEqual((got['now'], got['id']), ({'text': '', 'sub': ''}, 'steady'))

    def test_done_stays_while_ready_and_gives_way_when_not(self):
        ro, ended = self.ended('normal')
        after = ended + 60
        stays = ro.view(ready_readings(after, GPT), after)
        gone = ro.view(lost_readings(after, GPT, lastReadyAt=ended), after)
        self.assertEqual((stays['kind'], gone['kind']), ('done', 'notready'))

    def test_done_stays_through_the_wait_for_the_first_reading(self):
        """Nothing contradicts a finished switch while the first reading after its check is due."""
        ro, ended = self.ended('normal')
        after = ended + 60
        raw = daemon(after, models=(GPT,), started_at=after - 3000)
        waiting = readings(raw, passed(raw, after + 1))  # the check is newer than the last reading
        self.assertEqual(sr.steady_verdict(waiting, after)['link'], 'no-sample')
        self.assertEqual(ro.view(waiting, after)['kind'], 'done')
        stale = readings(daemon(after, models=(GPT,), written_at=after - 40), {})
        self.assertEqual(ro.view(stale, after)['kind'], 'checking')

    def test_every_ended_card_keeps_its_grace(self):
        ro, ended = self.ended('normal')
        soon = ended + 10
        self.assertEqual(ro.view(lost_readings(soon, GPT), soon)['kind'], 'done')

    def test_failed_gives_way_once_the_model_serves_again(self):
        ro, ended = self.ended('restore')
        later = ended + 60
        notready = ro.view(lost_readings(later, GEMMA), later)
        back = ro.view(ready_readings(later, GEMMA), later)
        self.assertEqual((notready['kind'], back['kind']), ('failed', 'ready'))

    def test_held_needs_the_old_model_still_loaded(self):
        ro, ended = self.ended('held')
        later = ended + 100
        self.assertEqual(ro.view(ready_readings(later, GEMMA), later)['kind'], 'held')
        self.assertEqual(ro.view(lost_readings(later, GEMMA), later)['kind'], 'notready')

    def test_an_ended_card_is_dropped_after_ten_minutes(self):
        ro, ended = self.ended('normal')
        self.assertEqual(ro.view(ready_readings(ended + 599, GPT), ended + 599)['kind'], 'done')
        gone = ro.view(ready_readings(ended + 601, GPT), ended + 601)
        self.assertEqual((gone['kind'], gone['id']), ('ready', 'steady'))
        self.assertIsNone(ro.record())

    def test_a_hold_stays_until_its_next_try_is_due(self):
        ro, _ = self.ended('held')
        due = 1792019040
        self.assertEqual(ro.view(ready_readings(due + 30, GEMMA), due + 30)['kind'], 'held')
        self.assertEqual(ro.view(ready_readings(due + 61, GEMMA), due + 61)['kind'], 'ready')

    def test_a_hold_whose_next_try_came_and_went_leaves_the_card(self):
        """Nov 4: a hold ended 3:47:08 PM with its next try at 3:49:08 PM; no try began, and the
        card sat on "0:00, next try 3:49 PM" until 3:57 PM. It now goes a minute after the try
        was due, though 10 minutes have not passed since the attempt ended."""
        ro = readout()
        ro.note(
            'start', at=1000, request_kind='demand', from_model=GPT, to_model=GEMMA, by='manager'
        )
        ro.note('budget-stop', at=1001, why='Darkbloom is working on a request.')
        ro.note('finish', at=1002)
        ro.note('next-try', at=1003, when=1120)
        self.assertEqual(ro.view(ready_readings(1150, GPT), 1150)['kind'], 'held')
        self.assertEqual(ro.view(ready_readings(1181, GPT), 1181)['kind'], 'ready')
        self.assertIsNone(ro.record())

    def test_a_stopped_attempt_is_not_left_on_screen(self):
        """A switch that returns with no result to show leaves nothing behind."""
        ro = readout()
        ro.begin(from_model=GEMMA, to_model=GPT, by='you', at=1000)
        ro.row('req', 'ok', 'You picked GPT-OSS 20B in Manual', at=1000)
        ro.row('pre', 'active', 'Checking the pick', at=1001)
        ro.end(at=1002)
        self.assertIsNone(ro.record())
        self.assertEqual(ro.view(ready_readings(1003, GEMMA), 1003)['kind'], 'ready')


def walk(value):
    """Every leaf of a payload."""
    if isinstance(value, dict):
        for v in value.values():
            yield from walk(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from walk(v)
    else:
        yield value


def assert_numbers_are_real(test, payload):
    """A missing number is null, never NaN or infinity, and the payload is plain JSON."""
    for leaf in walk(payload):
        if isinstance(leaf, float):
            test.assertTrue(math.isfinite(leaf), leaf)
    json.dumps(payload, allow_nan=False)


class PersistenceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / 'switch-readout-v1.json'

    def midway(self):
        ro = readout(self.path)
        ro.begin(from_model=GEMMA, to_model=GPT, by='you', estimate=50, at=1000)
        ro.row('req', 'ok', 'You picked GPT-OSS 20B in Manual', at=1000)
        ro.row('pre', 'ok', 'Pick is valid', at=1001)
        ro.row('cmd', 'active', 'Restarting Darkbloom', at=1002)
        ro.log('You picked GPT-OSS 20B', at=1000)
        return ro

    def test_a_restart_in_the_middle_of_a_switch_keeps_the_card(self):
        before = self.midway().view(readings({}, {}, model=GPT), 1003)
        after = readout(self.path).view(readings({}, {}, model=GPT), 1003)
        self.assertEqual(after, before)
        self.assertEqual(
            (after['kind'], after['now'], after['log'][0]['title']),
            (
                'switching',
                {'text': 'Restarting Darkbloom', 'sub': 'Step 4 of 10'},
                'You picked GPT-OSS 20B',
            ),
        )

    def test_the_restarted_card_gives_way_to_a_reading_it_can_trust(self):
        self.midway()
        again = readout(self.path)
        self.assertEqual(again.view(ready_readings(1010, GPT), 1010)['kind'], 'ready')
        self.assertEqual(again.view(lost_readings(1010, GPT), 1010)['kind'], 'notready')
        self.assertEqual(again.view(readings({}, {}, model=GPT), 1010)['kind'], 'switching')

    def test_an_orphan_goes_ten_minutes_after_its_last_step(self):
        self.midway()
        again = readout(self.path)
        self.assertEqual(again.view(readings({}, {}, model=GPT), 1002 + 599)['kind'], 'switching')
        self.assertEqual(again.view(readings({}, {}, model=GPT), 1002 + 601)['kind'], 'checking')

    def test_an_ended_attempt_survives_a_restart_and_goes_after_ten_minutes(self):
        ro = readout(self.path)
        ended = feed(ro, case_of('normal'), 0)
        again = readout(self.path)
        soon = again.view(ready_readings(ended + 5, GPT), ended + 5)
        late = again.view(ready_readings(ended + 601, GPT), ended + 601)
        self.assertEqual(
            (soon['kind'], soon['downtimeSeconds'], late['kind']), ('done', 45.9, 'ready')
        )

    def test_a_held_attempt_survives_until_its_next_try(self):
        ro = readout(self.path)
        feed(ro, case_of('held'), 0)
        again = readout(self.path).view(ready_readings(1792019070, GEMMA), 1792019070)
        self.assertEqual((again['kind'], again['nextTryAt']), ('held', 1792019040))

    def test_a_retry_after_a_restart_is_still_the_same_request(self):
        feed(readout(self.path), case_of('held'), 0)
        ro = readout(self.path)
        ro.begin(from_model=GEMMA, to_model=GPT, by='manager', at=1792019040)
        got = ro.record()
        self.assertEqual((got['id'], got['attempt']), ('held', 2))

    def test_the_steady_notes_survive_a_restart(self):
        ro = readout(self.path)
        ro.view(ready_readings(2000, GPT), 2000)
        ro.view(lost_readings(2002, GPT), 2002)
        again = readout(self.path)
        got = again.view(lost_readings(2004, GPT), 2004)
        self.assertEqual(got['lastReadyAt'], 2000)
        self.assertEqual(
            [e['title'] for e in got['log']], ['GPT-OSS 20B is serving', 'GPT-OSS 20B left memory']
        )

    def test_a_new_model_serving_is_a_new_steady_entry(self):
        # Qwen 3.5 9B served, then another model came to serve with no Not ready seen between
        # (a trial's switch, a restart on a new pick): the card names the model that serves now
        ro = readout(self.path)
        ro.view(ready_readings(2000, GPT), 2000)
        again = readout(self.path)
        got = again.view(ready_readings(9000, QWEN), 9000)
        self.assertEqual(got['to'], QWEN)
        self.assertEqual(got['log'][-1]['title'], f'{sr.default_names(QWEN)} is serving')
        self.assertTrue(got['now']['text'].startswith(f'{sr.default_names(QWEN)} is serving'))
        self.assertEqual(len(again.view(ready_readings(9010, QWEN), 9010)['log']), 2)

    def test_a_steady_key_from_before_the_model_was_in_it_still_reads(self):
        self.path.write_text(
            json.dumps({'v': 1, 'record': None, 'steady': {'key': ['ready', 'ready'], 'log': [
                [2000, 'GPT-OSS 20B is serving', '']]}})
        )
        got = readout(self.path).view(ready_readings(9000, QWEN), 9000)
        self.assertEqual(got['log'][-1]['title'], f'{sr.default_names(QWEN)} is serving')

    def test_a_damaged_file_is_ignored(self):
        good = json.loads(self.midway() and self.path.read_text())
        broken = {
            'empty': b'',
            'cut off': self.path.read_bytes()[:40],
            'not json': b'\x00\xffnot json',
            'a list': b'[1, 2]',
            'another schema': json.dumps(dict(good, v=2)).encode(),
            'unknown kind': json.dumps(
                dict(good, record=dict(good['record'], kind='dancing'))
            ).encode(),
            'junk rows': json.dumps(
                dict(
                    good,
                    record=dict(
                        good['record'], rows={'req': 7, 'pre': [[None, 'ok']], 'cmd': [[1, 'x']]}
                    ),
                )
            ).encode(),
            'nan': self.path.read_bytes().replace(
                b'"estimateSeconds":50', b'"estimateSeconds":NaN'
            ),
        }
        for name, data in broken.items():
            with self.subTest(name):
                self.path.write_bytes(data)
                ro = readout(self.path)
                got = ro.view(ready_readings(1010, GPT), 1010)
                assert_numbers_are_real(self, got)
                if name in ('junk rows', 'nan'):
                    continue  # a record with some good steps in it still shows them
                self.assertEqual(got['kind'], 'ready')

    def test_the_file_is_one_whole_json_document_with_nothing_left_beside_it(self):
        ro = self.midway()
        ro.fail('cmd', 'Darkbloom did not restart', 'Failed', at=1005)
        ro.end(at=1006)
        data = json.loads(self.path.read_text())
        self.assertEqual((data['v'], data['record']['outcome']), (1, 'failed'))
        self.assertEqual(sorted(os.listdir(self.dir.name)), [self.path.name])

    def test_without_a_folder_nothing_is_written(self):
        ro = readout(None)
        ro.begin(from_model=GEMMA, to_model=GPT, at=1000)
        self.assertEqual(os.listdir(self.dir.name), [])
        self.assertIsNotNone(ro.record())


class RobustnessTests(unittest.TestCase):
    """The recorder is called from the middle of Optimizer.switch: it must never raise into it."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / 'switch-readout-v1.json'

    def run_a_switch(self, ro):
        ro.begin(from_model=GEMMA, to_model=GPT, by='you', estimate=50, at=1000)
        ro.row('req', 'ok', 'You picked GPT-OSS 20B in Manual', at=1000)
        ro.row('cmd', 'active', 'Restarting Darkbloom', at=1001)
        ro.log('You picked GPT-OSS 20B', 'x', at=1000)
        ro.plan_restore(GEMMA)
        ro.fail('load', 'no', 'Out of memory', at=1002)
        ro.end(at=1003)

    def test_the_file_cannot_be_written(self):
        for target in ('switch_readout.os.replace', 'switch_readout.tempfile.mkstemp'):
            with self.subTest(target), mock.patch(target, side_effect=OSError('disk full')):
                ro = readout(self.path)
                self.run_a_switch(ro)
                self.assertEqual(ro.record()['outcome'], 'failed')  # kept in memory
        self.assertEqual(os.listdir(self.dir.name), [])  # and nothing half written

    def test_the_encoder_fails(self):
        with mock.patch('switch_readout.json.dumps', side_effect=ValueError('nope')):
            ro = readout(self.path)
            self.run_a_switch(ro)
            self.assertEqual(ro.record()['outcome'], 'failed')

    def test_junk_arguments(self):
        ro = readout(self.path)
        junk = [None, float('nan'), float('inf'), -1, 0, True, '', 'x' * 10, [], {}, object()]
        for value in junk:
            ro.begin(
                kind=value, request_id=value, from_model=value, to_model=value, by=value,
                by_text=value, estimate=value, prior=value, at=value,
            )  # fmt: skip
            for row_id in (value, 'req', 'load'):
                ro.row(row_id, value, value, value, at=value, next_try=value)
                ro.row(row_id, 'ok', value, value, at=value, next_try=value)
            ro.log(value, value, at=value)
            ro.log('title', value, at=value)
            ro.plan_restore(value)
            ro.fail(value, value, value, at=value)
            ro.fail('load', value, value, at=value)
            ro.end(at=value)
            got = ro.view(value if isinstance(value, dict) else {}, 1010)
            if got is not None:
                assert_numbers_are_real(self, got)

    def test_view_never_raises(self):
        def broken(model):
            raise RuntimeError('no names')

        ro = readout(names=broken)
        self.assertIsNone(ro.view(ready_readings(1000, GPT), 1000))
        self.assertIsNone(readout().view('not a dict', 1000))
        self.assertIsNone(readout().view(ready_readings(1000, GPT), float('nan')))

    def test_only_the_switching_thread_writes_into_its_attempt(self):
        ro = readout(self.path)
        ro.begin(from_model=GEMMA, to_model=GPT, by='you', at=1000)
        ro.row('req', 'ok', 'mine', at=1000)

        def other():
            ro.row('req', 'bad', 'not mine', at=1001)
            ro.row('pre', 'ok', 'not mine', at=1001)
            ro.log('not mine', at=1001)
            ro.plan_restore(QWEN)
            ro.fail('load', 'not mine', at=1001)
            ro.end(at=1001)

        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        got = ro.record()
        self.assertEqual(
            (got['rows'], got['log'], got['restoreTo'], got['closedAt']),
            ({'req': [[1000, 'ok', 'mine', '']]}, [], None, None),
        )

    def test_nothing_open_nothing_recorded(self):
        ro = readout(self.path)
        ro.row('req', 'ok', 'x', at=1000)
        ro.log('x', at=1000)
        ro.fail('load', 'x', at=1000)
        ro.end(at=1000)
        self.assertIsNone(ro.record())
        self.assertFalse(self.path.exists())
        ro.begin(from_model=GEMMA, to_model=GPT, at=1000)
        ro.end(at=1001)  # stopped half way: nothing to show
        ro.row('req', 'ok', 'late', at=1002)
        self.assertIsNone(ro.record())

    def test_a_step_is_kept_once_and_does_not_go_back(self):
        ro = readout()
        ro.begin(from_model=GEMMA, to_model=GPT, at=1000)
        ro.row('load', 'active', 'Loading GPT-OSS 20B', at=1000)
        ro.row('load', 'active', 'Loading GPT-OSS 20B', at=1001)
        ro.row('load', 'ok', 'Loaded (+11.6 GB)', '+11.6 GB', at=1002)
        ro.row('load', 'active', 'Loading GPT-OSS 20B', at=1003)
        ro.row('load', 'pending', '', at=1003)
        ro.row('load', 'ok', 'Loaded (+11.6 GB)', '+11.6 GB', at=1004)
        self.assertEqual(
            ro.record()['rows']['load'],
            [
                [1000, 'active', 'Loading GPT-OSS 20B', ''],
                [1002, 'ok', 'Loaded (+11.6 GB)', '+11.6 GB'],
            ],
        )

    def test_a_clock_that_steps_back_keeps_each_step_in_order(self):
        ro = readout()
        ro.begin(from_model=GEMMA, to_model=GPT, at=1000)
        ro.row('cmd', 'active', 'Restarting Darkbloom', at=1010)
        ro.row('cmd', 'ok', 'Drained in 1.0 s', at=1005)
        self.assertEqual([e[0] for e in ro.record()['rows']['cmd']], [1010, 1010])

    def test_polling_while_recording_from_two_threads(self):
        ro = readout(self.path)
        errors = []
        stop = threading.Event()

        def poll():
            while not stop.is_set():
                try:
                    got = ro.view(ready_readings(1010, GEMMA), 1010)
                    json.dumps(got, allow_nan=False)
                except Exception as e:  # noqa: BLE001
                    errors.append(e)
                time.sleep(0.001)

        poller = threading.Thread(target=poll)
        poller.start()
        try:
            for round_ in range(6):
                ro.begin(from_model=GEMMA, to_model=GPT, by='you', at=1000 + round_)
                for step, row_id in enumerate(sr.ROW_IDS):
                    ro.row(row_id, 'active', f'step {step}', at=1000 + round_ + step / 100)
                    ro.log(f'note {round_}.{step}', at=1000 + round_ + step / 100)
                ro.fail('load', 'no', 'Failed', at=1000 + round_ + 0.5)
                ro.end(at=1000 + round_ + 0.6)
        finally:
            stop.set()
            poller.join()
        self.assertEqual(errors, [])
        self.assertEqual(json.loads(self.path.read_text())['record']['attempt'], 1)
        self.assertEqual(sorted(os.listdir(self.dir.name)), [self.path.name])


class SteadyPolicyTests(unittest.TestCase):
    NOW = 1792016000.0

    def test_missing_or_stale_readings_are_checking_never_red_or_green(self):
        now = self.NOW
        healthy = daemon(now, started_at=now - 1000)
        cases = {
            'no daemon-state': {},
            'no readings at all': None,
            'twenty seconds old': daemon(now, written_at=now - 20),
            'from the future': daemon(now, written_at=now + 30),
            'no time on it': {k: v for k, v in healthy.items() if k != 'written_at'},
            'not a number': daemon(now, written_at=float('nan')),
        }
        for name, raw in cases.items():
            with self.subTest(name):
                got = steady(readings(raw, {}, model=GPT), now)
                self.assertEqual(got['kind'], 'checking')
                self.assertEqual(states(got), ['pending'] * 6)
                self.assertEqual(row_states(got), ['pending'] * 11)
                self.assertEqual(facts(got), [''] * 6)
                self.assertEqual((got['to'], got['now']), (GPT, {'text': '', 'sub': ''}))
                for key in ('startedAt', 'endedAt', 'readySince', 'lastReadyAt', 'estimateSeconds'):
                    self.assertIsNone(got[key], key)
                assert_numbers_are_real(self, got)

    def test_a_provider_that_is_up_but_has_no_pick_yet(self):
        now = self.NOW
        got = steady(readings(daemon(now, models=()), {}, model=GPT), now)
        self.assertEqual(got['kind'], 'checking')
        self.assertEqual(states(got), ['na', 'ok', 'pending', 'pending', 'pending', 'pending'])

    def test_a_checking_card_shows_no_red_and_no_gold(self):
        now = self.NOW
        raw = daemon(now, warm=[])
        cases = {
            'verifying this Mac': readings(raw, {}, verified=False),
            'a switch is pending': readings(raw, {}, pending=True),
            'models are loading': readings(
                dict(raw, startup_preload_pending_models=[GPT], trust={'status': 'connecting'}), {}
            ),
            'a load is in progress': readings(dict(raw, load_transition_active=True), {}),
        }
        for name, inputs in cases.items():
            with self.subTest(name):
                got = steady(inputs, now)
                self.assertEqual(got['kind'], 'checking')
                self.assertFalse({'bad', 'held'} & set(states(got) + row_states(got)))

    def test_a_pair_with_one_model_missing_is_gold_and_still_earning(self):
        now = self.NOW
        raw = daemon(now, models=(GEMMA, GPT), warm=[GPT])
        got = steady(readings(raw, passed(raw, now - 100)), now)
        self.assertEqual(got['kind'], 'ready')
        self.assertEqual(states(got), ['na', 'ok', 'held', 'ok', 'ok', 'ok'])
        self.assertEqual(facts(got)[2:], ['1 of 2', 'Online', 'Passed', 'Counting'])
        self.assertEqual(
            next(r for r in got['rows'] if r['id'] == 'load')['detail'], 'Gemma 4 26B is not loaded'
        )

    def test_a_pair_that_is_wholly_loaded(self):
        now = self.NOW
        raw = daemon(now, models=(GEMMA, GPT))
        got = steady(readings(raw, passed(raw, now - 100)), now)
        self.assertEqual(states(got), ['na', 'ok', 'ok', 'ok', 'ok', 'ok'])
        self.assertEqual(got['to'], selection_key([GEMMA, GPT]))

    def test_a_closed_door_is_red_on_the_darkbloom_light(self):
        now = self.NOW
        raw = daemon(now, lifecycle={'outcome': 'timedOut'})
        got = steady(readings(raw, passed(raw, now - 100)), now)
        self.assertEqual(got['kind'], 'notready')
        self.assertEqual((states(got)[1], facts(got)[1]), ('bad', 'Not admitting'))

    def test_a_network_that_does_not_accept_this_mac(self):
        now = self.NOW
        raw = daemon(now, trust={'status': 'connecting'})
        got = steady(readings(raw, passed(raw, now - 100)), now)
        self.assertEqual(got['kind'], 'notready')
        self.assertEqual((states(got)[3], facts(got)[3]), ('pending', 'Not accepted'))

    def test_a_new_session_waiting_to_be_cleared_is_a_normal_wait(self):
        now = self.NOW
        raw = daemon(now)
        got = steady(readings(raw, passed(raw, now - 100), authorized=False), now)
        self.assertEqual((got['kind'], states(got)[3]), ('checking', 'active'))

    def test_no_check_yet_is_news_only_after_the_app_has_had_a_minute(self):
        now = self.NOW
        raw = daemon(now)
        opening = steady(readings(raw, {}, settling=True), now)
        later = steady(readings(raw, {}), now)
        self.assertEqual((opening['kind'], later['kind']), ('checking', 'notready'))
        self.assertEqual(states(later), ['na', 'ok', 'ok', 'ok', 'pending', 'bad'])

    def test_the_first_minute_is_the_apps_own(self):
        ro = readout(now=1000)
        self.assertEqual(ro.view(readings(daemon(1010), {}), 1010)['kind'], 'checking')
        self.assertEqual(ro.view(readings(daemon(1070), {}), 1070)['kind'], 'notready')

    def test_a_warm_up_in_progress_is_a_test_working(self):
        now = self.NOW
        raw = daemon(now)
        got = steady(readings(raw, {'status': 'warming'}), now)
        self.assertEqual((got['kind'], states(got)[4]), ('checking', 'active'))

    def test_three_models_and_no_pick_is_no_card(self):
        now = self.NOW
        raw = daemon(now, models=(GEMMA, GPT, QWEN))
        self.assertIsNone(sr.build(None, readings(raw, {}), now))
        self.assertIsNone(readout().view(readings(raw, {}), now))

    def test_the_last_ready_time_is_what_the_tracker_saw_or_the_history_says(self):
        ro = readout(last_ready=lambda: 1234.0)
        # nobody was looking when it stopped being ready: the history's last ready minute
        self.assertEqual(ro.view(lost_readings(2000, GPT), 2000)['lastReadyAt'], 1234)
        ro = readout(last_ready=lambda: 1234.0)
        ro.view(ready_readings(2000, GPT), 2000)
        self.assertEqual(ro.view(lost_readings(2002, GPT), 2002)['lastReadyAt'], 2000)
        ro = readout(last_ready=lambda: float('nan'))
        self.assertIsNone(ro.view(lost_readings(2000, GPT), 2000)['lastReadyAt'])
        ro = readout(last_ready=lambda: 1 / 0)
        self.assertIsNone(ro.view(lost_readings(2000, GPT), 2000)['lastReadyAt'])

    def test_a_missing_number_is_null_never_zero_or_nan(self):
        done = readout()
        done.begin(from_model=GEMMA, to_model=GPT, by='you', estimate=float('nan'), at=1000)
        for row_id in sr.ROW_IDS:
            done.row(row_id, 'ok', 'x', at=1001)  # no "Switched in" caption: no switch time
        done.end(at=1002)
        got = done.view(ready_readings(1003, GPT), 1003)
        self.assertEqual(
            (got['kind'], got['estimateSeconds'], got['downtimeSeconds']), ('done', None, None)
        )
        for estimate in (0, -5, True, None, float('inf')):
            ro = readout()
            ro.begin(from_model=GEMMA, to_model=GPT, estimate=estimate, at=1000)
            self.assertIsNone(ro.view(readings({}, {}), 1001)['estimateSeconds'], estimate)
        held = readout()
        held.begin(from_model=GEMMA, to_model=GPT, at=1000)
        held.row('budget', 'held', 'Not yet', at=1001)  # no next try known
        got = held.view(ready_readings(1002, GEMMA), 1002)
        self.assertEqual((got['kind'], got['nextTryAt']), ('held', None))
        assert_numbers_are_real(self, got)

    def test_every_kind_is_plain_json(self):
        kinds = set()
        for name, record, snap in snapshots(steady=False):
            kinds.add(snap['expected']['kind'])
            assert_numbers_are_real(self, sr.payload(record, snap['now'], chicago))
        for now, inputs in (
            (1792016695, outage_readings(1792016695)),
            (1792016710, outage_readings(1792016710)),
            (1791987161, start_readings(1791987161)),
        ):
            got = steady(inputs, now)
            kinds.add(got['kind'])
            assert_numbers_are_real(self, got)
        self.assertEqual(
            kinds,
            {
                'switching',
                'held',
                'failed',
                'restoring',
                'done',
                'restored',
                'ready',
                'notready',
                'checking',
            },
        )

    def test_the_default_clock_is_this_macs(self):
        before = os.environ.get('TZ')
        self.addCleanup(self._zone, before)
        os.environ['TZ'] = 'America/Chicago'
        time.tzset()
        midnight = 1791954000  # Oct 14 2026, 12:00 AM CDT
        self.assertEqual(sr.local_clock(1792016890), '5:28 PM')
        self.assertEqual(sr.local_clock(1792016890, True), '5:28:10 PM')
        self.assertEqual(
            [sr.local_clock(midnight + h * 3600) for h in (0, 1, 11, 12, 13, 23)],
            ['12:00 AM', '1:00 AM', '11:00 AM', '12:00 PM', '1:00 PM', '11:00 PM'],
        )
        os.environ['TZ'] = 'Pacific/Auckland'
        time.tzset()
        self.assertEqual(sr.local_clock(1792016890), '11:28 AM')

    def _zone(self, before):
        if before is None:
            os.environ.pop('TZ', None)
        else:
            os.environ['TZ'] = before
        time.tzset()


class NarratorTests(unittest.TestCase):
    """note(): the step boundaries that Optimizer.switch, verify_started and perform_prewarm
    report become the rows of the approved design, in its words."""

    def rows(self, ro, row_id):
        return [tuple(e[1:]) for e in ro.record()['rows'].get(row_id, [])]

    def golden(self, rec, row_id):
        return [tuple(e[1:]) for e in sr.events(rec, row_id)]

    def reading(self, ro, at, trust='online', listed=True, warm=True, gpu=None):
        ro.note(
            'reading',
            at=at,
            fresh=True,
            new=True,
            trust=trust,
            listed=listed,
            warm=warm,
            gpu=gpu,
        )

    def happy(self, ro, t0, **start):
        """Optimizer.switch for a switch that goes through, at the pace of the golden's."""
        start.setdefault('request_kind', 'manual')
        start.setdefault('from_model', GEMMA)
        start.setdefault('to_model', GPT)
        start.setdefault('by', 'you')
        ro.note('start', at=t0, **start)
        ro.note('purge-start', at=t0 + 0.6)
        ro.note('purge-done', at=t0 + 3.9)
        ro.note('allowed', at=t0 + 4.0)
        ro.note('command-start', at=t0 + 5.1)
        ro.note('command-done', at=t0 + 6.1)
        self.reading(ro, t0 + 9, 'untrusted', False, False, gpu=0.3)
        self.reading(ro, t0 + 11, 'online', False, False, gpu=3.0)
        self.reading(ro, t0 + 14, 'online', False, True, gpu=11.9)
        self.reading(ro, t0 + 42, 'online', True, True, gpu=11.9)
        ro.note('test-sending', at=t0 + 50)
        ro.note('test-answered', at=t0 + 50.5)
        ro.note('verified', at=t0 + 51)
        ro.note('finish', at=t0 + 51.2)

    def test_a_switch_that_goes_through_reads_as_the_golden_does(self):
        rec = golden_records(case_of('normal'))[0]
        ro = readout()
        self.happy(ro, 1792014408, request_id='normal', estimate=50)
        record = ro.record()
        self.assertEqual(
            (record['outcome'], record['id'], record['attempt']), ('done', 'normal', 1)
        )
        for row_id in sr.ROW_IDS:
            want = self.golden(rec, row_id)
            if row_id == 'budget':  # the memory, power and readings checks come in this window
                want[0] = ('active', sr.BUDGET_CHECK, '')
            if row_id == 'done':  # the switch probe's later note is not the recorder's
                want = want[:2]
            with self.subTest(row_id):
                self.assertEqual(self.rows(ro, row_id), want)
        card = sr.payload(record, 1792014460, chicago)
        self.assertEqual(
            (card['kind'], states(card), facts(card), card['downtimeSeconds']),
            (
                'done',
                ['ok'] * 6,
                [
                    'Cleared to go',
                    'New session',
                    '+11.6 GB',
                    'Listed',
                    'Verified',
                    'Switched in 45.9 s',
                ],
                45.9,
            ),
        )
        assert_numbers_are_real(self, card)

    def test_a_held_switch_reads_as_the_golden_does(self):
        case = case_of('held')
        first, second = golden_records(case)
        ro = readout()
        t0 = 1792018142
        ro.note('start', at=t0, request_kind='demand', from_model=GEMMA, to_model=GPT, by='manager')
        ro.note('purge-held', at=t0 + 0.7, why='it was cleared less than two minutes ago')
        ro.note(
            'budget-stop',
            at=t0 + 1.6,
            why='It waits a little longer between restarts. Next one allowed at 6:04 PM.',
        )
        ro.note('finish', at=t0 + 1.7)
        ro.note('next-try', at=t0 + 1.8, when=1792019040)
        record = ro.record()
        self.assertEqual((record['outcome'], record['nextTryAt']), ('held', 1792019040))
        for row_id in sr.ROW_IDS:
            if row_id == 'req':  # the Manager's own reason is not something the code has
                continue
            want = self.golden(first, row_id)
            if row_id == 'budget':
                want[0] = ('active', sr.BUDGET_CHECK, '')
            with self.subTest(row_id):
                got = self.rows(ro, row_id)
                self.assertEqual(got[-1], want[-1])
                self.assertEqual(got[0], want[0])
        card = sr.payload(record, t0 + 2, chicago)
        self.assertEqual(
            (card['kind'], card['nextTryAt'], states(card), facts(card)[0], card['now']['sub']),
            ('held', 1792019040, ['held'] + ['pending'] * 5, 'Until 6:04 PM', 'Nothing changed.'),
        )
        # the Manager tries again when the wait is over: the next attempt of the same request
        t1 = 1792019040
        self.happy(ro, t1, request_kind='demand', by='manager')
        again = ro.record()
        self.assertEqual((again['attempt'], again['id']), (2, record['id']))
        self.assertEqual(self.rows(ro, 'req'), self.golden(second, 'req'))
        self.assertEqual(again['outcome'], 'done')

    def test_a_failed_load_and_the_way_back_read_as_the_golden_does(self):
        case = case_of('restore')
        failed, back = golden_records(case)
        ro = readout()
        t0 = 1792015700
        ro.note('start', at=t0, request_kind='manual', from_model=GEMMA, to_model=QWEN, by='you')
        ro.note('purge-start', at=t0 + 0.6)
        ro.note('purge-done', at=t0 + 3.9)
        ro.note('allowed', at=t0 + 4.0)
        ro.note('command-start', at=t0 + 4.0)
        ro.note('command-done', at=t0 + 6.1)
        self.reading(ro, t0 + 9, 'untrusted', False, False)
        self.reading(ro, t0 + 11, 'online', False, False)
        ro.note(
            'failed',
            at=t0 + 24,
            stage='verify',
            code='model-load-error',
            why='Darkbloom reported a load error for the selected model.',
            restore=GEMMA,
            figures='19.6 GB free, needs 27.8 GB',
        )
        self.assertEqual(ro.record()['restoreTo'], GEMMA)
        for row_id in ('req', 'pre', 'load', 'roster', 'decode', 'done'):
            with self.subTest(row_id):
                self.assertEqual(self.rows(ro, row_id)[-1], self.golden(failed, row_id)[-1])
        card = sr.payload(ro.record(), t0 + 25, chicago)
        self.assertEqual(
            (card['kind'], states(card), card['now']),
            (
                'failed',
                ['ok', 'ok', 'bad', 'pending', 'pending', 'pending'],
                {
                    'text': 'Not enough memory: 19.6 GB free, needs 27.8 GB',
                    'sub': 'Going back to Gemma 4 26B when safe.',
                },
            ),
        )
        # the restore: a new attempt of the same request, with why the pick was given up
        self.restore(ro, t0 + 31)
        record = ro.record()
        self.assertEqual(
            (record['kind'], record['attempt'], record['outcome']), ('restoring', 2, 'restored')
        )
        self.assertEqual(record['prior'], back['prior'])
        want = list(sr.log_entries(back, math.inf))
        self.assertEqual([(e[1], e[2]) for e in record['log']], [(e[1], e[2]) for e in want])
        self.assertEqual([e[0] for e in record['log']][:3], [e[0] for e in want][:3])
        for row_id in ('req', 'cmd', 'sess', 'load', 'trust', 'roster', 'decode'):
            with self.subTest(row_id):
                self.assertEqual(self.rows(ro, row_id)[-1], self.golden(back, row_id)[-1])
        # the way back checks nothing again and clears no cache: it says so
        self.assertEqual(self.rows(ro, 'pre'), [('ok', 'Going back to the previous model', '')])
        self.assertEqual(self.rows(ro, 'purge')[0][0], 'warn')
        self.assertEqual(self.rows(ro, 'budget'), [('ok', 'Allowed', 'Cleared to go')])
        self.assertEqual(self.rows(ro, 'done')[-1][:2], ('ok', 'Counting ready time again'))
        card = sr.payload(record, t0 + 90, chicago)
        self.assertEqual(
            (card['kind'], states(card), card['stages'][0]['note'], card['prior']),
            ('restored', ['ok'] * 6, True, back['prior']),
        )

    def restore(self, ro, t0):
        ro.note('restore-start', at=t0, to_model=GEMMA)
        ro.note('command-done', at=t0 + 1)
        self.reading(ro, t0 + 6, 'untrusted', False, False, gpu=0.4)
        self.reading(ro, t0 + 8, 'online', False, False, gpu=1.0)
        self.reading(ro, t0 + 11, 'online', False, True, gpu=13.8)
        self.reading(ro, t0 + 39, 'online', True, True, gpu=13.8)
        ro.note('test-sending', at=t0 + 50)
        ro.note('test-answered', at=t0 + 50.4)
        ro.note('verified', at=t0 + 51.1)
        ro.note('finish', at=t0 + 51.2)

    def test_the_kinds_a_switch_goes_through(self):
        """switching, done; switching, held, switching, done; switching, failed, restoring,
        restored: through view(), the way the page polls."""
        ro = readout()
        ready = ready_readings
        t0 = 1792014408
        ro.note('start', at=t0, request_kind='manual', from_model=GEMMA, to_model=GPT, by='you')
        self.assertEqual(ro.view(ready(t0 + 1, GEMMA), t0 + 1)['kind'], 'switching')
        ro.note('purge-held', at=t0 + 2, why='it was cleared less than two minutes ago')
        ro.note('budget-stop', at=t0 + 3, why='Wait.')
        self.assertEqual(ro.view(ready(t0 + 3.5, GEMMA), t0 + 3.5)['kind'], 'held')  # still open
        ro.note('finish', at=t0 + 4)
        self.assertEqual(ro.view(ready(t0 + 5, GEMMA), t0 + 5)['kind'], 'held')
        self.happy(ro, t0 + 100, request_kind='manual')
        card = ro.view(ready(t0 + 160, GPT), t0 + 160)
        self.assertEqual((card['kind'], card['attempt']), ('done', 2))
        # a failure, then the way back
        ro.note(
            'start', at=t0 + 200, request_kind='manual', from_model=GPT, to_model=QWEN, by='you'
        )
        ro.note('command-start', at=t0 + 202)
        ro.note('command-done', at=t0 + 204)
        ro.note('failed', at=t0 + 220, stage='verify', code='model-load-error', restore=GPT)
        self.assertEqual(ro.view(lost_readings(t0 + 221, QWEN), t0 + 221)['kind'], 'failed')
        self.restore_to(ro, t0 + 230, GPT)
        card = ro.view(ready(t0 + 300, GPT), t0 + 300)
        self.assertEqual((card['kind'], card['attempt'], card['to']), ('restored', 2, GPT))

    def restore_to(self, ro, at, model):
        ro.note('restore-start', at=at, to_model=model)
        ro.note('command-done', at=at + 2)
        self.reading(ro, at + 5, 'online', True, True)
        ro.note('served', at=at + 6)
        ro.note('verified', at=at + 7)
        ro.note('finish', at=at + 7.1)

    def test_the_words_of_the_first_row(self):
        for expect, kw in (
            ('You picked GPT-OSS 20B in Manual', {'by': 'you'}),
            ('You picked GPT-OSS 20B', {'by': 'you', 'picked': True}),
            ('You asked for a restart', {'by': 'manager', 'trigger': 'user'}),
            ('Manager chose GPT-OSS 20B', {'by': 'manager', 'demand': 'excursion'}),
            ('Manager is going back to GPT-OSS 20B', {'by': 'manager', 'demand': 'home'}),
            ('Manager is restarting GPT-OSS 20B', {'by': 'manager', 'demand': 'stall-restart'}),
            ('Automatic switch to GPT-OSS 20B', {'by': 'optimizer'}),
            ('Going back to GPT-OSS 20B', {'by': 'bloomgauge'}),
        ):
            with self.subTest(expect):
                ro = readout()
                ro.note('start', at=1000, request_kind='x', from_model=GEMMA, to_model=GPT, **kw)
                self.assertEqual(self.rows(ro, 'req'), [('ok', expect, '')])
                self.assertEqual(self.rows(ro, 'pre'), [('active', 'Checking the pick', '')])
                want = 'restoring' if kw['by'] == 'bloomgauge' else 'switching'
                self.assertEqual(ro.record()['kind'], want)

    def test_a_pick_that_fails_is_blamed_on_the_step_it_was_in(self):
        def at_check(ro):
            ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')

        def at_purge(ro):
            at_check(ro)
            ro.note('purge-start', at=1001)

        def at_budget(ro):
            at_purge(ro)
            ro.note('purge-done', at=1002)

        def at_command(ro):
            at_budget(ro)
            ro.note('allowed', at=1003)
            ro.note('command-start', at=1004)

        def at_session(ro):
            at_command(ro)
            ro.note('command-done', at=1005)

        def at_network(ro):
            at_session(ro)
            self.reading(ro, 1010, 'untrusted', False, True)

        def at_roster(ro):
            at_session(ro)
            self.reading(ro, 1010, 'online', False, True)

        def at_test(ro):
            at_session(ro)
            self.reading(ro, 1010, 'online', True, True)

        stopped = 'The switch was stopped'
        for name, setup, stage, code, row, detail in (
            ('pick', at_check, 'preflight', None, 'pre', stopped),
            ('cache', at_purge, 'preflight', None, 'purge', stopped),
            ('memory', at_budget, 'preflight', None, 'budget', stopped),
            ('command', at_command, 'start', 'startup-timeout', 'cmd', 'Darkbloom did not restart'),
            (
                'session',
                at_session,
                'verify',
                'readiness-timeout',
                'sess',
                'No new session before the deadline',
            ),
            (
                'network',
                at_network,
                'verify',
                'readiness-timeout',
                'trust',
                'The network did not accept this Mac',
            ),
            (
                'roster',
                at_roster,
                'verify',
                'readiness-timeout',
                'roster',
                'The network did not list this Mac',
            ),
            ('test', at_test, 'verify', 'readiness-timeout', 'decode', 'The test did not pass'),
            ('endpoint', at_test, 'verify', 'warmup-transport', 'decode', 'The test did not pass'),
            (
                'unknown',
                at_roster,
                'verify',
                'unknown',
                'roster',
                'The network did not list this Mac',
            ),
            (
                'load error',
                at_network,
                'verify',
                'model-load-error',
                'load',
                'Darkbloom reported a load error',
            ),
            (
                'pair',
                at_network,
                'verify',
                'loaded-model-unconfirmed',
                'load',
                'Not every model is loaded',
            ),
            (
                'late',
                at_test,
                'verify',
                'loaded-model-unconfirmed',
                'load',
                'Not every model is loaded',
            ),
        ):
            with self.subTest(name):
                ro = readout()
                setup(ro)
                ro.note('failed', at=1020, stage=stage, code=code, why='')
                got = ro.record()['rows']
                bad = [r for r in sr.ROW_IDS if got.get(r) and got[r][-1][1] == 'bad']
                self.assertEqual(bad, [row])
                self.assertEqual(got[row][-1][2], detail)
                self.assertEqual(ro.record()['failure']['stage'], sr.LIGHT_OF[row])

    def test_the_restart_that_darkbloom_refused_holds_the_switch_at_the_restart(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        ro.note('allowed', at=1001)
        ro.note('command-start', at=1002)
        ro.note(
            'held', at=1003, why='Darkbloom is in Autopilot. BloomGauge sends no model commands.'
        )
        self.assertEqual(self.rows(ro, 'cmd')[-1][:2], ('held', 'Darkbloom is in Autopilot'))
        ro.note('finish', at=1004)
        card = sr.payload(ro.record(), 1005, chicago)
        self.assertEqual((card['kind'], states(card)[:2]), ('held', ['ok', 'held']))

    def test_only_the_first_outcome_counts(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        ro.note('budget-stop', at=1001, why='Wait.')
        before = ro.record()
        ro.note('failed', at=1002, stage='preflight', why='The switch could not be verified.')
        ro.note('held', at=1002, why='Work arrived.')
        ro.note('verified', at=1003)  # a held switch changed nothing: there is nothing to verify
        self.assertEqual(ro.record()['rows']['budget'], before['rows']['budget'])
        self.assertNotIn('bad', [e[1] for rows in ro.record()['rows'].values() for e in rows])

    def test_a_late_success_takes_the_failure_back(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        ro.note('allowed', at=1001)
        ro.note('command-start', at=1002)
        ro.note('command-done', at=1004)
        self.reading(ro, 1008, 'online', True, False)
        ro.note(
            'failed',
            at=1370,
            stage='verify',
            code='readiness-timeout',
            why='Deadline.',
            restore=GEMMA,
        )
        self.assertEqual(sr.payload(ro.record(), 1371, chicago)['kind'], 'failed')
        ro.note('verified', at=1380)
        ro.note('finish', at=1381)
        record = ro.record()
        card = sr.payload(record, 1382, chicago)
        self.assertEqual(
            (card['kind'], states(card), card['downtimeSeconds']), ('done', ['ok'] * 6, 378.0)
        )
        self.assertEqual(
            (record['outcome'], record['failure'], record['restoreTo']), ('done', None, None)
        )
        self.assertEqual(card['now']['text'], 'Counting ready time again')
        self.assertEqual([e[1] for e in record['log']][-1], 'GPT-OSS 20B is serving')

    def test_steps_nobody_noted_are_over_when_the_switch_is_verified(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        ro.note('verified', at=1050)
        got = {r: self.rows(ro, r)[-1] for r in sr.ROW_IDS}
        self.assertEqual(got['purge'][0], 'na')
        self.assertEqual([got[r][0] for r in sr.ROW_IDS if r != 'purge'], ['ok'] * 10)
        ro.note('finish', at=1051)
        self.assertEqual(ro.record()['outcome'], 'done')

    def test_a_restart_of_the_same_model_has_nothing_to_clear(self):
        ro = readout()
        ro.note(
            'start', at=1000, from_model=GPT, to_model=GPT, by='manager', demand='stall-restart'
        )
        ro.note('purge-held', at=1001, why='', needed=False)
        self.assertEqual(self.rows(ro, 'purge'), [('na', 'Not needed', '')])
        self.assertEqual(self.rows(ro, 'budget'), [('active', sr.BUDGET_CHECK, '')])
        self.assertEqual(self.rows(ro, 'req'), [('ok', 'Manager is restarting GPT-OSS 20B', '')])

    def test_a_skipped_cleanup_says_why_in_a_few_words(self):
        for why, text in (
            ('it was cleared less than two minutes ago', 'Skipped: cleared under 2 min ago'),
            ('automatic cache cleanup is off', 'Skipped: automatic cleanup is off'),
            (
                'Cache cleanup needs authorization. Switching without it.',
                'Skipped: cache cleanup needs authorization',
            ),
            ('', 'Skipped'),
            (None, 'Skipped'),
        ):
            with self.subTest(why):
                ro = readout()
                ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
                ro.note('purge-held', at=1001, why=why)
                self.assertEqual(self.rows(ro, 'purge'), [('warn', text, '')])
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        ro.note('purge-held', at=1001, why='it was cleared less than two minutes ago')
        ro.note('allowed', at=1002)
        ro.note('verified', at=1003)
        ro.note('finish', at=1004)
        card = sr.payload(ro.record(), 1005, chicago)
        self.assertEqual((states(card)[0], card['stages'][0]['note']), ('ok', True))

    def test_a_served_model_needs_no_test_question(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        self.reading(ro, 1010, 'online', True, True)
        ro.note('served', at=1011)
        self.assertEqual(self.rows(ro, 'decode')[-1], ('ok', 'Real requests answered', 'Verified'))
        self.assertEqual(self.rows(ro, 'done')[-1], ('active', 'Recording the switch', ''))

    def test_a_test_that_waits_again_goes_back_to_waiting(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        self.reading(ro, 1010, 'online', True, True)
        ro.note('test-sending', at=1020)
        self.reading(ro, 1022, 'online', True, True)  # work arrived: the wait starts over
        self.assertEqual(self.rows(ro, 'decode')[-1], ('active', sr.QUIET, ''))
        ro.note('test-sending', at=1040)
        ro.note('test-answered', at=1041.5)
        self.assertEqual(self.rows(ro, 'decode')[-1], ('ok', 'Answered in 1.5 s', 'Verified'))
        self.reading(ro, 1043, 'online', True, True)  # nothing goes back once it is answered
        self.assertEqual(self.rows(ro, 'decode')[-1][0], 'ok')

    def test_readings_of_the_old_session_or_stale_ones_say_nothing(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        before = ro.record()
        for facts_ in (
            {'fresh': True, 'new': False, 'trust': 'online', 'listed': True, 'warm': True},
            {'fresh': False, 'new': True, 'trust': 'online', 'listed': True, 'warm': True},
            {'trust': 'online'},
            {'fresh': 'yes', 'new': 1, 'trust': 7, 'listed': 'x', 'warm': None, 'gpu': math.nan},
        ):
            ro.note('reading', at=1010, **facts_)
        self.assertEqual(ro.record(), before)

    def test_a_load_names_what_it_took(self):
        for gpu, text in ((11.9, 'Loaded (+11.6 GB)'), (0.35, 'Loaded'), (None, 'Loaded')):
            with self.subTest(gpu):
                ro = readout()
                ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
                self.reading(ro, 1010, 'online', False, False, gpu=0.3)
                self.reading(ro, 1014, 'online', False, True, gpu=gpu)
                self.assertEqual(self.rows(ro, 'load')[-1][1], text)

    def test_a_pair_loads_as_a_pair(self):
        pair = selection_key([GEMMA, GPT])
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=pair, by='you')
        self.reading(ro, 1010, 'online', False, False)
        self.assertEqual(self.rows(ro, 'load')[-1][1], f'Loading {sr.default_names(pair)}')
        self.assertIn(' + ', self.rows(ro, 'load')[-1][1])

    def test_an_attempt_nobody_runs_any_more_is_let_go(self):
        clock = Ticker(1000)
        ro = sr.SwitchReadout(clock=chicago, now=clock)
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        clock.now = 1000 + sr.STALE_SECONDS - 1
        ro.note('purge-start', at=clock.now)
        self.assertEqual(self.rows(ro, 'purge'), [('active', 'Clearing the file cache', '')])
        clock.now += sr.STALE_SECONDS + 1  # it noted nothing for 30 minutes: its switch is gone
        ro.note('purge-done', at=clock.now)
        self.assertEqual(self.rows(ro, 'purge'), [('active', 'Clearing the file cache', '')])
        self.assertFalse(ro.running())
        self.assertEqual(ro.view(ready_readings(clock.now, GPT), clock.now)['kind'], 'ready')
        self.assertIsNone(ro.record())

    def test_a_warm_up_on_another_thread_records_nothing(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        before = ro.record()
        seen = []

        def passive():
            seen.append(ro.running())
            ro.note('purge-start', at=1001)
            ro.note(
                'reading', at=1002, fresh=True, new=True, trust='online', listed=True, warm=True
            )
            ro.note('test-sending', at=1003)
            ro.note('served', at=1004)
            ro.note('failed', at=1005, stage='verify', code='model-load-error')
            ro.note('held', at=1005, why='x')
            ro.note('verified', at=1006)
            ro.note('restore-start', at=1007, to_model=GEMMA)
            ro.note('next-try', at=1008, when=9999)
            ro.note('finish', at=1009)

        thread = threading.Thread(target=passive)
        thread.start()
        thread.join()
        self.assertEqual(seen, [False])
        self.assertEqual(ro.record(), before)
        self.assertTrue(ro.running())

    def test_nothing_is_noted_without_an_attempt(self):
        ro = readout()
        for step in sr.STEPS:
            if step != 'start':
                ro.note(step, at=1000, when=2000, to_model=GEMMA, stage='verify', why='x')
        self.assertIsNone(ro.record())
        self.assertFalse(ro.running())

    def test_nothing_that_is_noted_can_raise(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        garbage = (None, float('nan'), float('inf'), -1, 'x', b'x', [], {}, object())
        for step in sr.STEPS + ('nonsense', None, 7):
            for value in garbage:
                ro.note(step, at=value)
                ro.note(step, at=1001, why=value, stage=value, code=value, figures=value)
                ro.note(step, at=1001, when=value, to_model=value, estimate=value, gpu=value)
                ro.note(
                    step, at=1001, fresh=value, new=value, trust=value, warm=value, listed=value
                )
        with mock.patch.object(sr.SwitchReadout, '_save', side_effect=OSError('disk full')):
            ro.note('start', at=2000, from_model=GEMMA, to_model=GPT, by='you')
            ro.note('purge-start', at=2001)
        with mock.patch.object(sr, 'payload', side_effect=ValueError('x')):
            ro.note('finish', at=2002)
        ro.note('x', at=2003, bad=object())

    def test_no_note_makes_a_dash_or_a_raw_id(self):
        ro = readout()
        self.happy(ro, 1792014408, request_kind='manual')
        ro.note(
            'start', at=1792015000, request_kind='manual', from_model=GPT, to_model=QWEN, by='you'
        )
        ro.note(
            'failed',
            at=1792015020,
            stage='verify',
            code='model-load-error',
            restore=GPT,
            figures='1.0 GB free, needs 2.0 GB',
        )
        self.restore_to(ro, 1792015030, GPT)
        text = json.dumps(ro.record(), ensure_ascii=False)
        self.assertNotIn('—', text)
        for model in (GEMMA, GPT, QWEN):
            for e in [e for rows in ro.record()['rows'].values() for e in rows]:
                self.assertNotIn(model, e[2])
            for e in ro.record()['log']:
                self.assertNotIn(model, e[1] + e[2])

    def test_the_noted_attempt_is_kept_in_the_file_and_comes_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / sr.FILE
            ro = readout(path)
            ro.note(
                'start', at=1000, request_kind='manual', from_model=GEMMA, to_model=GPT, by='you'
            )
            ro.note('purge-start', at=1001)
            self.reading(ro, 1010, 'online', False, False, gpu=0.3)
            again = readout(path)
            self.assertEqual(again.record()['rows'], ro.record()['rows'])
            self.assertTrue(again.record()['orphan'])
            # readings that say nothing yet leave the card as it was; real ones replace it
            card = again.view(readings({}, {}), 1020)
            self.assertEqual((card['kind'], card['to']), ('switching', GPT))
            self.assertEqual(again.view(ready_readings(1020, GPT), 1020)['kind'], 'ready')

    def test_a_restore_needs_a_failure_to_come_back_from(self):
        ro = readout()
        ro.note('start', at=1000, from_model=GEMMA, to_model=GPT, by='you')
        before = ro.record()
        ro.note('restore-start', at=1001, to_model=GEMMA)
        self.assertEqual(ro.record(), before)

    def failed_pick(self, ro, t0):
        ro.note('start', at=t0, request_kind='manual', from_model=GEMMA, to_model=QWEN, by='you')
        ro.note('purge-start', at=t0 + 1)
        ro.note('purge-done', at=t0 + 2)
        ro.note('allowed', at=t0 + 3)
        ro.note('command-start', at=t0 + 4)
        ro.note('command-done', at=t0 + 5)
        ro.note(
            'failed',
            at=t0 + 10,
            stage='verify',
            code='readiness-timeout',
            why='Late.',
            restore=GEMMA,
        )

    def test_a_way_back_that_is_not_taken_is_not_promised(self):
        """A failed switch says it goes back when safe. When no restart is sent (no safe time, the
        restart limit, a change), the card stops saying so, and stays failed."""
        ro = readout()
        self.failed_pick(ro, 1000)
        self.assertEqual(
            sr.payload(ro.record(), 1011, chicago)['now']['sub'],
            'Going back to Gemma 4 26B when safe.',
        )
        ro.note('restore-skipped', at=1020, why='No safe idle recovery window.')
        record = ro.record()
        self.assertNotIn('restoreTo', record)
        card = sr.payload(record, 1021, chicago)
        self.assertEqual(
            (card['kind'], card['now']),
            ('failed', {'text': 'No new session before the deadline', 'sub': ''}),
        )
        ro.note('restore-skipped', at=1022)  # told twice: nothing more to take back
        self.assertEqual(ro.record(), record)
        # a failure with no way back never had the promise
        ro.note('start', at=2000, request_kind='manual', from_model=GEMMA, to_model=GPT, by='you')
        ro.note('failed', at=2001, stage='preflight', why='x')
        before = ro.record()
        ro.note('restore-skipped', at=2002)
        self.assertEqual(ro.record(), before)
        # a restore that began fails where it was, in the words of the refusal
        other = readout()
        self.failed_pick(other, 3000)
        other.note('restore-start', at=3030, to_model=GEMMA)
        other.note('restore-skipped', at=3031, why='Darkbloom takes no commands now.')
        card = sr.payload(other.record(), 3032, chicago)
        self.assertEqual(
            (card['kind'], card['now'], row_states(card)[:6]),
            (
                'failed',
                {'text': 'Darkbloom takes no commands now', 'sub': ''},
                ['ok', 'ok', 'warn', 'ok', 'bad', 'stop'],
            ),
        )
        # a request of BloomGauge's own (going back) that fails has the same promise to take back
        own = readout()
        own.note(
            'start',
            at=4000,
            request_kind='restore',
            from_model=GEMMA,
            to_model=QWEN,
            by='bloomgauge',
        )
        own.note('failed', at=4001, stage='start', code='startup-command', restore=GEMMA)
        self.assertEqual((own.record()['kind'], own.record()['restoreTo']), ('restoring', GEMMA))
        own.note('restore-skipped', at=4002)
        self.assertNotIn('restoreTo', own.record())
        self.assertEqual(sr.payload(own.record(), 4003, chicago)['now']['sub'], '')
        # nothing to retract once the restore is over, or when nobody runs the attempt
        other.note('finish', at=3033)
        settled = other.record()
        other.note('restore-skipped', at=3034, why='again')
        self.assertEqual(other.record(), settled)

    def test_the_next_try_is_the_business_of_the_thread_that_held_the_switch(self):
        ro = readout()
        ro.note(
            'start', at=1000, request_kind='demand', from_model=GEMMA, to_model=GPT, by='manager'
        )
        ro.note('budget-stop', at=1001, why='Wait.')
        ro.note('next-try', at=1002, when=5000)  # still open: held is not decided by its end
        self.assertIsNone(ro.record()['nextTryAt'])
        ro.note('finish', at=1002)
        thread = threading.Thread(target=lambda: ro.note('next-try', at=1003, when=5000))
        thread.start()
        thread.join()
        self.assertIsNone(ro.record()['nextTryAt'])
        ro.note('next-try', at=1004, when=float('nan'))
        ro.note('next-try', at=1004, when=500)  # in the past: no countdown
        self.assertIsNone(ro.record()['nextTryAt'])
        ro.note('next-try', at=1005, when=5000)
        self.assertEqual(ro.record()['nextTryAt'], 5000)
        self.assertEqual(
            self.rows(ro, 'budget')[-1][1:], ('Not yet: wait', f'Until {chicago(5000)}')
        )
        # a failed switch has no next try
        ro.note('start', at=2000, request_kind='manual', from_model=GEMMA, to_model=GPT, by='you')
        ro.note('failed', at=2001, stage='preflight', why='x')
        ro.note('finish', at=2002)
        ro.note('next-try', at=2003, when=9000)
        self.assertIsNone(ro.record()['nextTryAt'])


class WiringTests(unittest.TestCase):
    """Optimizer serves the readout with the model controls (manual_snapshot)."""

    tearDown = test_optimizer.ControllerTests.tearDown

    def setUp(self):
        test_optimizer.ControllerTests.setUp(self)

    def card(self, remote=False):
        return self.o.manual_snapshot(remote=remote)['switchReadout']

    def test_the_model_controls_carry_the_steady_answer(self):
        for remote in (False, True):
            card = self.card(remote)
            self.assertEqual((card['kind'], card['to'], card['id']), ('ready', 'a', 'steady'))
            self.assertEqual(states(card), ['na', 'ok', 'ok', 'ok', 'ok', 'ok'])
            assert_numbers_are_real(self, card)

    def test_the_whole_response_still_encodes_without_nan(self):
        """GET /api/model-control encodes with allow_nan=False: one NaN would break all of it."""
        view = self.o.manual_snapshot()
        self.assertIn('switchReadout', view)
        json.dumps(view['switchReadout'], allow_nan=False)

    def test_a_switch_pending_without_a_record_says_checking(self):
        self.o.state['pending'] = {'model': 'b', 'previous': 'a', 'kind': 'manual'}
        card = self.card()
        self.assertEqual(card['kind'], 'checking')
        self.assertFalse({'bad', 'held'} & set(states(card)))

    def test_a_clearing_session_says_checking_and_waits_on_the_network(self):
        now = time.time()
        raw = {
            **self.o.raw,
            'trust': {'status': 'online', 'trust_level': 'self_signed'},
            'started_at': now - 100,
            'written_at': now,
        }
        self.assertFalse(daemon_authorized(raw))
        self.o.raw = raw
        self.o.identity_session = (raw['started_at'], raw['pid'])
        self.o.identity_hardware = False
        card = self.card()
        self.assertEqual((card['kind'], states(card)[3]), ('checking', 'active'))

    def test_a_recorded_switch_shows_with_the_model_controls(self):
        self.o.readout.begin(from_model='a', to_model='b', by='you', at=time.time())
        self.o.readout.row('req', 'ok', 'You picked B in Manual')
        for remote in (False, True):
            card = self.card(remote)
            self.assertEqual((card['kind'], card['from'], card['to']), ('switching', 'a', 'b'))

    def test_the_readout_never_breaks_the_model_controls(self):
        want = self.o.manual_snapshot()
        with mock.patch.object(self.o.readout, 'view', side_effect=OSError('x')):
            got = self.o.manual_snapshot()
        self.assertIsNone(got['switchReadout'])
        self.assertEqual(got['models'], want['models'])
        self.assertEqual(got['currentModel'], want['currentModel'])
        # readings that cannot be read are no card either, and no error
        self.assertIsNone(self.o.switch_readout_view(None, time.time()))

    def old_tracking(self, raw, now, cleared):
        """tracking() as it was before the readout shared its arguments."""
        o = self.o
        verified = (
            o.identity_ok
            and now - o.identity_at < 180
            and o.identity_session == (raw.get('started_at'), raw.get('pid'))
        )
        started = raw.get('started_at')
        clearing = bool(
            cleared
            and sr.finite(started)
            and 0 <= now - started < optimizer.CLEARANCE_GRACE_SECONDS
            and not daemon_authorized(raw)
            and not (verified and o.identity_hardware)
        )
        return mr.readiness(
            raw,
            o.warmup,
            now,
            verified,
            bool(o.state.get('pending')),
            authorized=False if clearing else None,
        )

    def test_tracking_reads_what_it_read_before(self):
        now = time.time()
        fresh = {**self.o.raw, 'written_at': now}
        young = {
            **fresh,
            'trust': {'status': 'online', 'trust_level': 'self_signed'},
            'started_at': now - 100,
        }
        for name, raw in (
            ('fresh', fresh),
            ('young', young),
            ('stale', {**fresh, 'written_at': 1}),
        ):
            for pending in (None, {'model': 'b'}):
                for matched in (True, False):
                    for hardware in (True, False):
                        for cleared in (True, False):
                            self.o.state['pending'] = pending
                            self.o.identity_ok = matched
                            self.o.identity_hardware = hardware
                            self.o.identity_session = (raw['started_at'], raw['pid'])
                            with self.subTest(name, pending=pending, matched=matched):
                                self.assertEqual(
                                    self.o.tracking(raw, now, cleared),
                                    self.old_tracking(raw, now, cleared),
                                )

    def test_the_file_lives_next_to_the_history(self):
        self.assertIsNone(self.o.readout.path)  # a history in memory keeps no file
        with tempfile.TemporaryDirectory() as folder:
            history = History(Path(folder) / 'bloom.db')
            self.addCleanup(history.close)
            first = optimizer.Optimizer(
                history, mock.Mock(), folder, threading.Event(), mock.Mock()
            )
            # Resolved on both sides: SQLite reports the real path of the database, and on a Mac the
            # temp folder is /var/folders/... for /private/var/folders/... (a symlink).
            self.assertEqual(first.readout.path.resolve(), (Path(folder) / sr.FILE).resolve())
            first.readout.begin(from_model='a', to_model='b', by='you', at=1000)
            first.readout.row('req', 'ok', 'You picked B in Manual', at=1000)
            again = optimizer.Optimizer(
                history, mock.Mock(), folder, threading.Event(), mock.Mock()
            )
            self.assertEqual(again.readout.record()['to'], 'b')

    def test_a_model_is_named_as_the_app_names_it(self):
        self.o.catalog = [{'id': 'a', 'display_name': 'Alpha 1B'}]
        self.assertEqual(self.o.readout_name('a'), 'Alpha 1B')
        self.assertEqual(
            self.o.readout_name(selection_key(['a', 'b'])).startswith('Alpha 1B + '), True
        )


class Broken:
    """A recorder that fails at everything it is asked."""

    def __getattr__(self, name):
        raise RuntimeError('the recorder cannot ' + name)


def asked(card):
    """(state, detail) of each row of a card, by id."""
    return {row['id']: (row['state'], row['detail']) for row in card['rows']}


class CallSiteTests(unittest.TestCase):
    """Optimizer.switch tells the recorder what it does, driven as test_manual_runtime drives it
    (the provider and the clock are fixtures). Of the switch itself these only assert that it did
    what it did before the recorder; the rest is what the card says."""

    tearDown = test_optimizer.ControllerTests.tearDown
    manual_payload = test_manual_runtime.ManualRuntimeTests.manual_payload
    queue = test_manual_runtime.ManualRuntimeTests.queue
    arm = test_manual_runtime.ManualRuntimeTests.arm

    def setUp(self):
        test_manual_runtime.ManualRuntimeTests.setUp(self)
        self.o.stop = mock.Mock(**{'wait.return_value': False, 'is_set.return_value': False})
        self.o.manual_selection.permission_status = mock.Mock(return_value={'status': 'ready'})
        self.o.recovery_ready.return_value = None  # no safe window to go back in
        purge = mock.patch('optimizer.clear_file_cache')
        self.purge = purge.start()
        self.addCleanup(purge.stop)
        self.purge.side_effect = lambda runner: self.o.live['hardware'].update(at=self.now + 1)

    def switch(self):
        with mock.patch('optimizer.time.time', return_value=self.now):
            self.o.switch('a', 'b', 'acct', self.live['device'])

    def card(self):
        return sr.payload(self.o.readout.record(), self.now + 1, chicago)

    def load_error(self, *args, **kwargs):
        self.o.verification_session = optimizer.session_key(self.o.raw)
        self.o.verification_failure = WarmupError(
            'Darkbloom reported a load error.', code='model-load-error'
        )
        return False

    def test_a_pick_that_goes_through_is_told_step_by_step(self):
        self.queue()
        self.arm()
        self.switch()
        card = self.card()
        self.assertEqual(
            (card['kind'], card['by'], card['from'], card['to']), ('done', 'you', 'a', 'b')
        )
        self.assertEqual(states(card), ['ok'] * 6)
        rows = asked(card)
        self.assertEqual(rows['req'], ('ok', 'You picked B in Manual'))
        self.assertEqual(rows['purge'], ('ok', 'Done in 0.0 s'))
        self.assertEqual(rows['budget'], ('ok', 'Allowed (manual picks always are)'))
        self.assertEqual(rows['cmd'], ('ok', 'Drained in 0.0 s'))
        self.assertEqual(rows['done'], ('ok', 'Counting ready time again'))
        self.assertIsNotNone(self.o.readout.record()['closedAt'])
        # the switch itself: one cleanup, one start command, one verification
        self.purge.assert_called_once()
        self.o.command.assert_called_once_with('b', ['--local-endpoint', '--port', '8000'], {})
        self.assertEqual(self.o.verify_started.call_count, 1)

    def test_the_recorder_is_free_while_the_provider_command_runs(self):
        self.queue()
        self.arm()
        seen = []

        def command(*args):
            probe = threading.Thread(target=lambda: seen.append(self.o.readout.record()['to']))
            probe.start()
            probe.join(2)
            seen.append(probe.is_alive())

        self.o.command.side_effect = command
        self.switch()
        self.assertEqual(seen, ['b', False])

    def test_a_restart_the_limit_refuses_holds_the_pick(self):
        self.queue()
        self.arm()
        reason = 'Two restarts in the last hour, its limit. It can again at 5:10 PM.'
        self.o.guardian_check = mock.Mock(return_value=reason)
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], states(card)[:2]), ('held', ['held', 'pending']))
        rows = asked(card)
        held = 'Not yet: two restarts in the last hour, its limit. It can again at 5:10 PM'
        self.assertEqual(rows['budget'], ('held', held))
        self.assertEqual(rows['cmd'], ('pending', 'Not sent. Nothing changed'))
        self.assertEqual(card['now'], {'text': held, 'sub': 'Nothing changed.'})
        self.o.command.assert_not_called()

    def test_a_start_command_that_fails_is_the_restart_light(self):
        self.queue()
        self.arm()
        self.o.command.side_effect = subprocess.CalledProcessError(
            2, ['/Users/private/darkbloom'], output='/Users/private', stderr='/Users/private'
        )
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], states(card)[:3]), ('failed', ['ok', 'bad', 'pending']))
        rows = asked(card)
        self.assertEqual(rows['cmd'], ('bad', 'Darkbloom’s start command failed'))
        self.assertEqual({rows[r][0] for r in ('sess', 'load', 'roster', 'done')}, {'stop'})
        self.assertEqual(
            [entry['title'] for entry in card['log']],
            ['You picked B', 'Darkbloom did not restart'],
        )
        self.assertNotIn('private', json.dumps(self.o.readout.record()))
        # no way back was found, so none is promised
        self.assertEqual(card['now']['sub'], '')
        self.assertEqual(self.o.state['lastSwitchFailure']['recoveryCode'], 'idle-not-verified')

    def test_a_load_that_ran_out_of_memory_says_how_much(self):
        self.queue()
        self.arm()
        error = {
            'model': 'b',
            'at': self.now - 1,
            'message': 'Insufficient memory (13.5 GB free, need 18.0 GB) to load b',
        }

        def refused(*args, **kwargs):
            self.o.read_state.return_value = {
                **copy.deepcopy(self.raw),
                'last_model_load_error': error,
            }
            return self.load_error()

        self.o.verify_started.side_effect = refused
        self.switch()
        card = self.card()
        self.assertEqual(card['kind'], 'failed')
        self.assertEqual(
            asked(card)['load'], ('bad', 'Not enough memory: 13.5 GB free, needs 18.0 GB')
        )
        self.assertEqual(facts(card)[2], 'Out of memory')

    def test_an_error_nobody_wrote_for_people_stays_off_the_card(self):
        self.queue()
        self.arm()
        self.o.verify_started.side_effect = OSError('/Users/private/darkbloom.log is locked')
        self.switch()
        text = json.dumps(self.o.readout.record())
        self.assertEqual(self.card()['kind'], 'failed')
        self.assertNotIn('private', text)
        self.assertNotIn('locked', text)

    def test_a_darkbloom_that_takes_no_commands_holds_the_pick_at_the_restart(self):
        self.queue()
        self.arm()
        self.o.command.side_effect = DarkbloomCantTakeCommands()
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], states(card)[:2]), ('held', ['ok', 'held']))
        rows = asked(card)
        self.assertEqual(rows['cmd'][0], 'held')
        self.assertEqual(rows['sess'], ('pending', 'Not started'))
        self.assertEqual(card['now']['sub'], 'Nothing changed.')

    def test_work_that_arrives_before_the_restart_holds_the_pick(self):
        self.queue()
        self.arm()
        original = self.o.verify_local_target

        def busy(*args):
            original(*args)
            self.o.read_state.return_value = {**copy.deepcopy(self.raw), 'inference_active': True}

        self.o.verify_local_target = busy
        self.switch()
        card = self.card()
        self.assertEqual(card['kind'], 'held')
        self.assertEqual(card['now']['text'], 'Work arrived before the restart')
        self.o.command.assert_not_called()

    def test_a_provider_that_changed_before_the_restart_fails_the_check(self):
        self.queue()
        self.arm()
        self.o.service_disabled.return_value = True
        self.switch()
        card = self.card()
        self.assertEqual(card['kind'], 'failed')
        self.assertEqual(
            card['now']['text'], 'The provider session or launch settings changed before the switch'
        )
        self.o.command.assert_not_called()

    def test_a_check_that_broke_fails_where_it_was_in_the_apps_words(self):
        self.queue()
        self.arm()
        self.o.verify_local_target = mock.Mock(side_effect=KeyError('/Users/private/models'))
        self.switch()
        card = self.card()
        self.assertEqual(card['kind'], 'failed')
        self.assertEqual(
            card['now']['text'],
            'The provider became busy or its settings changed before the switch',
        )
        self.assertNotIn('private', json.dumps(self.o.readout.record()))

    def test_a_provider_that_stopped_after_the_command_fails_the_restart(self):
        self.queue()
        self.arm()
        stopped = []
        self.o.service_disabled = mock.Mock(side_effect=lambda: bool(stopped))

        def command(*args):
            stopped.append(True)
            raise subprocess.CalledProcessError(2, ['x'])

        self.o.command.side_effect = command
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], states(card)[:2]), ('failed', ['ok', 'bad']))
        self.assertEqual(self.o.state['lastSwitchFailure']['recoveryCode'], 'provider-changed')

    def test_a_pick_that_was_late_but_served_is_done(self):
        self.queue()
        self.arm()

        def slow(*args, **kwargs):
            self.o.verification_session = optimizer.session_key(self.o.raw)
            self.o.verification_failure = WarmupError('Late.', code='readiness-timeout')
            return False

        self.o.verify_started.side_effect = slow
        self.o.target_serving_after_wait = mock.Mock(return_value=True)
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], states(card)), ('done', ['ok'] * 6))

    def test_a_pick_that_served_while_waiting_to_go_back_takes_the_failure_back(self):
        self.queue()
        self.arm()
        self.o.recovery_ready.return_value = copy.deepcopy(self.raw)

        def slow(*args, **kwargs):
            self.o.verification_session = optimizer.session_key(self.o.raw)
            self.o.verification_failure = WarmupError('Late.', code='readiness-timeout')
            return False

        self.o.verify_started.side_effect = slow
        self.o.target_serving_after_wait = mock.Mock(side_effect=[False, True])
        self.switch()
        self.assertEqual(self.o.state['lastSwitchResult']['outcome'], 'switched')
        record = self.o.readout.record()
        card = self.card()
        self.assertEqual((card['kind'], states(card)), ('done', ['ok'] * 6))
        self.assertEqual((record['failure'], record['restoreTo']), (None, None))
        self.assertEqual(
            [(e['title'], e['text']) for e in card['log']][-1],
            ('B is serving', 'Verified after a delay.'),
        )

    def test_a_failing_recorder_changes_nothing_the_switch_does(self):
        def limit():
            self.o.guardian_check = mock.Mock(return_value='Wait.')

        def start():
            self.o.command.side_effect = subprocess.CalledProcessError(2, ['x'])

        def load():
            self.o.verify_started.side_effect = self.load_error

        for name, setup in (('through', None), ('limit', limit), ('start', start), ('load', load)):
            outcomes = []
            for broken in (False, True):
                self.tearDown()
                self.setUp()
                self.queue()
                self.arm()
                if setup:
                    setup()
                if broken:
                    self.o.readout = Broken()
                self.switch()
                outcomes.append(self.outcome())
            self.assertEqual(outcomes[0], outcomes[1], name)
        # and the outcomes were not all the same one
        self.assertEqual(outcomes[0]['result'], 'failed')

    def outcome(self):
        state = self.o.state
        failure = state.get('lastSwitchFailure') or {}
        return {
            'mode': state.get('mode'),
            'expected': state.get('expectedModel'),
            'requested': state.get('requestedModel'),
            'result': (state.get('lastSwitchResult') or {}).get('outcome'),
            'failure': [failure.get(k) for k in ('stage', 'code', 'recovery', 'recoveryCode')],
            'detail': self.o.detail,
            'commands': [c.args[0] for c in self.o.command.call_args_list],
            'verifications': self.o.verify_started.call_count,
            'cleanups': self.purge.call_count,
            'events': [
                r['kind'] for r in self.h.db.execute('SELECT kind FROM opt_events ORDER BY id')
            ],
        }

    def test_the_wrappers_take_whatever_they_are_given(self):
        junk = object()
        for args in ((None,) * 6, (junk,) * 6):
            self.o.readout_start(*args)
        self.o.readout_reading(None, None, None)
        self.o.readout_reading({'written_at': 'x', 'capacity': 5, 'trust': 7}, junk, 'b')
        self.o.readout_failed(junk, junk, junk, junk, junk)
        self.o.readout_restore(junk)
        self.o.readout_restored(False)
        self.o.readout_restore_over(junk)
        self.o.readout_purged(True, None)
        self.o.readout_next_try('demand', float('nan'))
        self.o.readout_next_try(junk, junk)
        self.o.readout_note('verified', at='soon', why=junk)
        self.o.readout_note('nothing-of-the-kind')
        self.assertEqual(self.o.readout_error(junk), ('', ''))
        self.assertEqual(self.o.readout_error(OSError('/Users/private')), ('', ''))
        self.assertEqual(self.o.readout_error(WarmupError('Slow.', code='x')), ('x', 'Slow.'))


class ManagerCallSiteTests(unittest.TestCase):
    """A Manager move through the controller (test_demand_controller's set-up)."""

    setUp = test_optimizer.ControllerTests.setUp
    tearDown = test_optimizer.ControllerTests.tearDown
    setup_demand = test_demand_controller.DemandControllerTests.setup_demand

    def move(self):
        self.setup_demand()
        self.o.state['pending'] = {'model': 'b', 'kind': 'demand'}
        self.o.command = mock.Mock()

    def switch(self):
        self.o.switch('a', 'b', 'acct', self.live['device'])

    def card(self):
        return sr.payload(self.o.readout.record(), self.now + 1, chicago)

    def load_error(self, *, once):
        def verify(*args, **kwargs):
            if once and self.o.verify_started.call_count > 1:
                return True
            self.o.verification_session = optimizer.session_key(self.o.raw)
            self.o.verification_failure = WarmupError(
                'Darkbloom reported a load error.', code='model-load-error'
            )
            return False

        self.o.verify_started = mock.Mock(side_effect=verify)

    def test_a_move_that_waits_names_the_next_try(self):
        self.move()
        self.value['target'] = None  # the opportunity is gone when the final check looks
        self.switch()
        retry = self.o.state['manager']['retryAt']
        card = self.card()
        self.assertEqual(
            (card['kind'], card['by'], card['nextTryAt']), ('held', 'manager', round(retry, 3))
        )
        self.assertEqual(asked(card)['req'], ('ok', 'Manager chose B'))
        self.assertEqual(
            card['now']['text'], 'The net earnings or demand opportunity changed before restart'
        )
        self.assertEqual(facts(card)[0], 'Until ' + sr.local_clock(retry))  # this Mac's clock
        self.o.command.assert_not_called()

    def test_a_refused_move_names_the_next_try_too(self):
        self.move()
        self.o.command.side_effect = DarkbloomCantTakeCommands()
        self.switch()
        retry = self.o.state['manager']['retryAt']
        card = self.card()
        self.assertEqual((card['kind'], card['nextTryAt']), ('held', round(retry, 3)))

    def test_a_start_that_died_in_darkbloom_s_drain_says_so(self):
        """Oct 15: a request outlasted the drain, so the start never began; the card says that,
        not "Darkbloom’s start command failed"."""
        self.move()
        stuck = copy.deepcopy(self.o.raw)
        stuck.update(lifecycle={'outcome': 'timedOut', 'remaining': 1}, inference_active=True)

        def drain_gives_up(*args):
            self.o.read_state.return_value = copy.deepcopy(stuck)
            self.o.service_disabled.return_value = True
            raise subprocess.CalledProcessError(1, ['/Users/private/darkbloom'], stderr='private')

        self.o.command.side_effect = drain_gives_up
        self.switch()
        card = self.card()
        self.assertEqual(card['kind'], 'failed')
        wait = 'A request outlasted Darkbloom’s 10-minute wait, so the switch to b never started'
        self.assertEqual(asked(card)['cmd'], ('bad', wait))
        self.assertNotIn('private', json.dumps(self.o.readout.record()))
        self.assertNotIn('homeRetry', self.o.state['manager'])

    def test_a_failed_load_and_the_way_back_are_two_attempts_of_one_request(self):
        self.move()
        self.load_error(once=True)
        self.switch()
        self.assertEqual([c.args[0] for c in self.o.command.call_args_list], ['b', 'a'])
        card = self.card()
        self.assertEqual((card['kind'], card['attempt'], card['by']), ('restored', 2, 'bloomgauge'))
        self.assertEqual(
            card['prior'],
            {'model': 'b', 'stage': 'load', 'code': 'model-load-error', 'text': 'B did not load'},
        )
        self.assertEqual(
            [entry['title'] for entry in card['log']],
            ['Manager chose B', 'Darkbloom could not load it', 'Going back to A', 'A verified'],
        )
        self.assertEqual(asked(card)['purge'], ('warn', 'Skipped when going back'))
        self.assertEqual(asked(card)['cmd'], ('ok', 'Drained in 0.0 s'))

    def test_a_way_back_that_does_not_load_fails_on_its_own_light(self):
        self.move()
        self.load_error(once=False)
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], card['attempt']), ('failed', 2))
        self.assertEqual(states(card)[:3], ['ok', 'ok', 'bad'])
        self.assertEqual(card['now']['sub'], '')
        self.assertEqual(asked(card)['cmd'], ('ok', 'Drained in 0.0 s'))

    def test_a_way_back_nobody_can_verify_is_not_promised(self):
        self.move()
        self.load_error(once=False)
        self.o.recovery_identity = mock.Mock(return_value=False)  # no error, and no restart
        self.switch()
        self.assertEqual([c.args[0] for c in self.o.command.call_args_list], ['b'])
        card = self.card()
        self.assertEqual((card['kind'], card['attempt']), ('failed', 1))
        self.assertEqual(card['now']['sub'], '')
        self.assertEqual(self.o.state['lastSwitchFailure']['recoveryCode'], 'resource-or-identity')

    def test_a_way_back_that_darkbloom_refuses_says_so(self):
        self.move()
        self.load_error(once=True)
        refusal = DarkbloomCantTakeCommands()
        self.o.command.side_effect = [None, refusal]
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], card['attempt']), ('failed', 2))
        self.assertEqual(asked(card)['cmd'], ('bad', str(refusal).split('. ')[0].rstrip('.')))

    def test_a_way_back_that_cannot_start_fails_on_the_restart_light(self):
        self.move()
        self.load_error(once=True)
        self.o.command.side_effect = [None, subprocess.CalledProcessError(2, ['/Users/private'])]
        self.switch()
        card = self.card()
        self.assertEqual((card['kind'], card['attempt']), ('failed', 2))
        self.assertEqual(asked(card)['cmd'], ('bad', 'Darkbloom did not restart'))
        self.assertNotIn('private', json.dumps(self.o.readout.record()))


class VerificationCallSiteTests(unittest.TestCase):
    """verify_started and perform_prewarm (test_prewarm's fixture) tell the recorder what Darkbloom
    reads and what the test question does."""

    def setUp(self):
        self.fixture = test_prewarm.WarmupControllerTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.o = self.fixture.o
        self.raw = self.fixture.raw
        self.previous = self.raw['started_at'] - 100
        self.o.prewarm_reason = mock.Mock(return_value=None)
        self.o.readout_start('manual', 'r1', 'b', 'a', {'kind': 'manual', 'model': 'a'}, False)

    def card(self):
        return sr.payload(self.o.readout.record(), self.fixture.now + 1, chicago)

    def verify(self):
        with mock.patch('optimizer.prewarm') as question:
            return self.o.verify_started('a', self.previous, timeout=120), question

    def test_a_new_session_is_read_as_it_comes_up(self):
        fixture = self.fixture
        began = fixture.now
        self.o.identity_ok = False

        def reading():
            seconds = fixture.now - began
            raw = {**self.raw, 'written_at': fixture.now}
            if seconds < 4:  # still the old session
                raw.update(started_at=self.previous, warm_models=[])
            elif seconds < 8:
                raw.update(trust={'status': 'untrusted'}, warm_models=[])
                raw['capacity'] = {'gpu_memory_active_gb': 0.3}
            elif seconds < 12:
                raw.update(warm_models=[], capacity={'gpu_memory_active_gb': 3.0})
            else:
                raw.update(warm_models=['a'], capacity={'gpu_memory_active_gb': 11.9})
            if seconds >= 10:
                self.o.identity_ok = True
                self.o.identity_at = fixture.now
            return raw

        self.o.read_state.side_effect = reading
        done, question = self.verify()
        self.assertTrue(done)
        question.assert_called_once()
        rows = asked(self.card())
        self.assertEqual(
            [rows[r] for r in ('sess', 'trust', 'roster', 'load')],
            [
                ('ok', 'Darkbloom is running again'),
                ('ok', 'Accepted'),
                ('ok', 'Listed'),
                ('ok', 'Loaded (+11.6 GB)'),
            ],
        )
        self.assertEqual(rows['decode'], ('ok', 'Answered in 0.0 s'))
        at = {row['id']: row['at'] for row in self.card()['rows']}
        # the network accepts, then lists, before the model has loaded, and the question is last
        self.assertTrue(at['trust'] < at['roster'] < at['load'] < at['decode'], at)

    def test_requests_that_were_served_need_no_test_question(self):
        self.raw['stats'] = {'requests_served': 3, 'tokens_generated': 30}
        done, question = self.verify()
        self.assertTrue(done)
        question.assert_not_called()
        self.assertEqual(asked(self.card())['decode'], ('ok', 'Real requests answered'))

    def test_a_warm_up_that_finds_the_model_served_needs_no_test_question(self):
        self.raw['stats'] = {'requests_served': 3, 'tokens_generated': 30}
        with mock.patch('optimizer.prewarm') as question:
            self.assertTrue(self.o.perform_prewarm('a', self.raw, ['--local-endpoint']))
        question.assert_not_called()
        self.assertEqual(asked(self.card())['decode'], ('ok', 'Real requests answered'))

    def test_a_warm_up_that_cleared_the_file_cache_may_find_the_model_served(self):
        self.o.cache_recovery_needed = mock.Mock(return_value=True)
        self.o.cache_permission_ready = mock.Mock(return_value=True)
        self.o.recover_file_cache = mock.Mock(
            side_effect=lambda *args, **kwargs: self.raw.update(
                stats={'requests_served': 3, 'tokens_generated': 30}
            )
        )
        with mock.patch('optimizer.prewarm') as question:
            self.assertTrue(self.o.perform_prewarm('a', self.raw, ['--local-endpoint']))
        self.o.recover_file_cache.assert_called_once()
        question.assert_not_called()
        self.assertEqual(asked(self.card())['decode'], ('ok', 'Real requests answered'))

    def test_a_warm_up_on_another_thread_does_not_write_the_card(self):
        before = self.o.readout.record()
        self.o.live['at'] = self.fixture.now
        outcome = []

        def elsewhere():
            with mock.patch('optimizer.prewarm'):
                outcome.append(self.o.perform_prewarm('a', self.raw, ['--local-endpoint']))
            self.o.readout_reading({**self.raw, 'written_at': self.fixture.now}, self.previous, 'a')

        thread = threading.Thread(target=elsewhere)
        thread.start()
        thread.join(5)
        self.assertEqual(outcome, [True])  # it did warm up
        self.assertEqual(self.o.readout.record(), before)


if __name__ == '__main__':
    unittest.main()


class StaleServingLineTests(unittest.TestCase):
    """Oct 30: "Qwen 3.5 35B A3B is serving at 10:19:30 PM" sat under "Serving since 7:37 AM"."""

    def line(self, ready_since):
        clock = lambda at, seconds=False: str(int(at))
        record = {
            'startedAt': 100.0,
            'readySince': ready_since,
            'log': [[100.0, 'Switch', ''], [200.0, 'Qwen is serving', 'Ready since 199.']],
        }
        return sr.now_line('ready', record, {}, {}, 1000.0, clock, lambda m: m)

    def test_a_serving_line_from_before_this_stretch_is_dropped(self):
        self.assertEqual(self.line(900.0), {'text': '', 'sub': ''})

    def test_a_serving_line_of_this_stretch_stays(self):
        self.assertEqual(self.line(199.0)['text'], 'Qwen is serving at 200')
