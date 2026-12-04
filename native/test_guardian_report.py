"""Guardian G8: the facts behind "Why not earning?" and the Reliability card
(guardian_report.py, GET /api/guardian/report).

Restart attribution is modelled on Andrew's week to Sep 29: automatic switches, a manual pick
whose journal line says only "now", Stop then a start outside BloomGauge, a watchdog restart, a
self-update and a Mac that was off."""

import json
import math
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
from unittest import mock

import guardian_modes
import guardian_ports
import guardian_report as gr
import guardian_verdict
import network_supply_demand
import stall_recovery
import test_remote
from decision_journal import DecisionJournal
from history import History
from optimizer_store import OptimizerStore
from provider_sessions import ProviderSessions

ACCOUNT, DEVICE, MODEL = 'acct', 'dev', 'gemma-4-26b-qat-4bit'
T0 = 1_790_683_200  # Tue Sep 29 07:00 CDT
M, H, D = 60, 3600, 86400


class FakeVm:
    """guardian_verdict.VM's stand-in: a fixed reading, and how often it was asked."""

    def __init__(self, value=0.713):
        self.value, self.calls = value, 0

    def __call__(self, now):
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return self.value


class FakeLsof:
    """subprocess.run's stand-in for guardian_ports (never Andrew's live processes): lsof's
    -F output for the listeners given as (pid, name, port), and the ports each call asked for."""

    def __init__(self, listeners=()):
        self.listeners, self.calls = list(listeners), []

    def __call__(self, args, **kwargs):
        asked = {int(a.split(':')[1]) for a in args if a.startswith('-iTCP:')}
        self.calls.append(sorted(asked))
        lines = []
        for pid, name, port in self.listeners:
            if port in asked:
                lines += ['p%d' % pid, 'c' + name, 'f5', 'n127.0.0.1:%d' % port]
        out = '\n'.join(lines) + ('\n' if lines else '')
        return subprocess.CompletedProcess(args, 0 if lines else 1, out, '')


def refuse(address, timeout=None):
    raise ConnectionRefusedError(address)


PORT_CHECK = guardian_ports.PortCheck  # the real class (tests patch the module's default)


def fake_ports(lsof=None):
    """guardian_ports.PortCheck with fakes: nothing listens unless `lsof` says so."""
    return PORT_CHECK(run=lsof or FakeLsof(), connect=refuse)


def provider(pid, status='online', model=MODEL, family='M5', tier='Pro', memory=48, **extra):
    return {
        'id': pid,
        'status': status,
        'current_model': model,
        'chip_family': family,
        'chip_tier': tier,
        'memory_gb': memory,
        'trust_level': 'hardware',
        'runtime_verified': True,
        **extra,
    }


def raw_state(now, **over):
    state = {
        'pid': 4242,
        'attestation_public_key': 'secret-key',
        'written_at': now - 1,
        'started_at': now - 2 * H,
        'version': '0.9.11',
        'advertised_models': [MODEL],
        'warm_models': [MODEL],
        'current_model': MODEL,
        'lifecycle': {'outcome': 'serving'},
        'trust': {
            'status': 'online',
            'trust_level': 'hardware',
            'authorization': {'path': 'app_attest', 'reason': 'app_attest_verified'},
        },
        'capacity': {'load_usable_gb': 30.25, 'free_for_load_gb': 12.5},
        'inference_active': False,
    }
    state.update(over)
    return state


class PureTests(unittest.TestCase):
    def test_chain_facts_measure_each_local_link_without_ids(self):
        now = T0
        hardware = {
            'powerSource': 'AC Power',
            'memoryTotalGB': 48.0,
            'memoryAvailableGB': 18.0,
            'thermal': 'Nominal',
        }
        facts = gr.chain_facts(raw_state(now), hardware, now - 1, now, FakeVm(0.713))
        p, mac = facts['provider'], facts['mac']
        self.assertTrue(p['running'])
        self.assertEqual(p['connection'], 'online')
        self.assertEqual((p['trustLevel'], p['authorization']), ('hardware', 'app_attest'))
        self.assertTrue(p['authorized'])
        self.assertEqual(p['warm'], [MODEL])
        self.assertEqual(p['lifecycle'], 'serving')
        self.assertEqual((p['loadUsableGB'], p['freeForLoadGB']), (30.2, 12.5))
        self.assertEqual(mac['power'], 'ac')
        self.assertEqual(mac['thermal'], 'Nominal')
        # Darkbloom's metric from vm_stat (Review B4), not 1 - available/total (0.62 here).
        self.assertEqual((mac['memoryPressure'], mac['memoryPressureSource']), (0.713, 'vm_stat'))
        text = json.dumps(facts)
        self.assertNotIn('secret-key', text)
        self.assertNotIn('4242', text)

    def test_memory_pressure_is_the_verdicts_reading(self):
        """Review B4: one pressure, Darkbloom's own: daemon-state's when Darkbloom reports it,
        else guardian_verdict's vm_stat reading, combined by guardian_verdict.memory_pressure;
        None when it can't be read. The old 1 - available/total estimate is gone."""
        now = T0
        vm = FakeVm(0.83)
        reported = raw_state(now, system={'memory_pressure': 0.61, 'thermal_state': 'critical'})
        mac = gr.chain_facts(reported, {'thermal': 'Nominal'}, now, now, vm)['mac']
        self.assertEqual((mac['memoryPressure'], mac['memoryPressureSource']), (0.61, 'darkbloom'))
        self.assertEqual(mac['thermal'], 'critical')  # Darkbloom's reading first, as G3
        self.assertEqual(vm.calls, 0)  # no vm_stat while daemon-state reports it
        value, source = gr.darkbloom_pressure(raw_state(now), True, now, vm)
        self.assertEqual((value, source), (0.83, 'vm_stat'))
        self.assertEqual(value, guardian_verdict.memory_pressure({}, {'memoryPressure': 0.83}))
        # Darkbloom stopped: its last system block is stale, so vm_stat stands in.
        stale = raw_state(now, written_at=now - 600, system={'memory_pressure': 0.2})
        self.assertEqual(gr.darkbloom_pressure(stale, False, now, vm), (0.83, 'vm_stat'))
        # Not rounded: just under the limit stays under it, as Darkbloom compares.
        self.assertLess(gr.darkbloom_pressure({}, True, now, FakeVm(0.79996))[0], 0.8)
        # Can't be read: None, never an estimate.
        hardware = {'memoryTotalGB': 48.0, 'memoryAvailableGB': 18.0}
        for broken in (FakeVm(None), FakeVm(OSError('vm_stat')), FakeVm(float('nan')), None):
            mac = gr.chain_facts(raw_state(now), hardware, now, now, broken)['mac']
            self.assertEqual((mac['memoryPressure'], mac['memoryPressureSource']), (None, None))
        with mock.patch.object(gr, 'guardian_verdict', None):  # no G3 in this build
            vm = FakeVm(0.5)
            self.assertEqual(gr.darkbloom_pressure(reported, True, now, vm), (None, None))
            self.assertEqual(vm.calls, 0)

    def test_a_stopped_or_drained_provider(self):
        now = T0
        stopped = gr.chain_facts(raw_state(now, written_at=now - 600), {}, None, now)
        self.assertFalse(stopped['provider']['running'])
        self.assertIsNone(stopped['provider']['authorized'])
        self.assertEqual(stopped['provider']['warm'], [])
        self.assertFalse(stopped['mac']['awake'])
        self.assertIsNone(stopped['mac']['power'])
        drained = gr.chain_facts(
            raw_state(
                now,
                lifecycle={'outcome': 'timedOut'},
                warm_models=[],
                last_model_load_error={'message': 'Needs 24.7 GB; 14.3 GB usable'},
            ),
            {'powerSource': 'Battery Power'},
            now,
            now,
        )['provider']
        self.assertEqual(drained['lifecycle'], 'timedOut')
        self.assertEqual(drained['loadError'], 'Needs 24.7 GB; 14.3 GB usable')
        battery = gr.chain_facts({}, {'powerSource': 'Battery Power'}, now, now)['mac']
        self.assertEqual(battery['power'], 'battery')

    def test_cell_counts_compare_this_mac_with_macs_like_it(self):
        providers = [
            provider('me', status='serving'),
            provider('a'),
            provider('b', model=''),  # online, nothing loaded
            provider('c', runtime_verified=False),  # warm, not verified
            provider('d', status='untrusted'),
            provider('e', memory=64),  # another cell
            provider('f', tier='Max'),
            provider(
                'g', trust_level='self_signed', verification={'app_attest': {'state': 'verified'}}
            ),
            'junk',
        ]
        peers, own = gr.cell_counts(providers, 'M5 Pro|48', frozenset({'me'}))
        self.assertEqual(peers, {'online': 4, 'warm': 3, 'ready': 2})
        self.assertEqual(own, {'live': True, 'warm': True, 'ready': True})
        self.assertIsNone(gr.cell_counts(providers, 'M5 Pro|48')[1])
        nothing = ({'online': 0, 'warm': 0, 'ready': 0}, None)
        self.assertEqual(gr.cell_counts(None, 'M5 Pro|48'), nothing)

    def test_warmth_needs_enough_macs_and_snapshots(self):
        row = dict.fromkeys(gr.COUNTS, 0)
        thin = gr.warmth([{**row, 'snapshots': 2, 'online': 6, 'warm': 3, 'self_snapshots': 2}])
        self.assertIsNone(thin['peersWarm'])  # 3 Macs a snapshot
        self.assertIsNone(thin['selfWarm'])  # 2 of this Mac's own snapshots
        full = gr.warmth(
            [
                {**row, 'snapshots': 12, 'online': 480, 'warm': 293, 'ready': 290,
                 'self_snapshots': 12, 'self_warm': 12, 'self_ready': 11},
                {**row, 'snapshots': 12, 'online': 480, 'warm': 293, 'ready': 290,
                 'self_snapshots': 10, 'self_warm': 9, 'self_ready': 9},
            ]
        )  # fmt: skip
        self.assertEqual(full['peerMacs'], 40.0)
        self.assertEqual(full['peersWarm'], 0.61)
        self.assertEqual(full['selfWarm'], 0.955)
        self.assertEqual(full['hours'], 2)
        self.assertIsNone(gr.warmth([])['peerMacs'])

    def test_windows_need_enough_hours_and_say_what_they_cover(self):
        """Review W2-B S1 / W2-C S8: minutes of readings are never "7 d". A window's shares need
        MIN_HOURS hourly rows (6 for 24 h, 48 for 7 d); 'spanHours' is the span the readings
        cover, so the card can say "last 12 h" until a window is full; this Mac's own share
        needs it online in at least half the snapshots."""
        row = dict.fromkeys(gr.COUNTS, 0)

        def hours(n, mine=12, end=T0):
            # n hourly rows ending at `end`: 12 snapshots of 40 peers each (24 warm), this Mac
            # listed online in `mine` of them and warm in all of those.
            return [
                {**row, 'hour': end - (n - k) * H, 'snapshots': 12, 'online': 480, 'warm': 288,
                 'ready': 280, 'self_snapshots': mine, 'self_warm': mine, 'self_ready': mine}
                for k in range(n)
            ]  # fmt: skip

        # Three hours of readings: nothing to compare yet, in either window.
        for name in ('24h', '7d'):
            thin = gr.warmth(hours(3), T0, name)
            self.assertIsNone(thin['peersWarm'], name)
            self.assertIsNone(thin['selfWarm'], name)
            self.assertEqual((thin['hours'], thin['spanHours']), (3, 3))
        self.assertEqual(gr.warmth(hours(3), T0, '7d')['minHours'], 48)
        # Six hours: the 24 h comparison over "the last 6 h"; still not 7 d.
        day = gr.warmth(hours(6), T0, '24h')
        self.assertEqual((day['peersWarm'], day['selfWarm'], day['spanHours']), (0.6, 1.0, 6))
        self.assertEqual(day['minHours'], 6)
        self.assertIsNone(gr.warmth(hours(6), T0, '7d')['peersWarm'])
        # Two days: 7 d over "the last 2 d"; the 24 h window is full (capped at 24).
        week = gr.warmth(hours(48), T0, '7d')
        self.assertEqual((week['peersWarm'], week['spanHours']), (0.6, 48))
        self.assertEqual(gr.warmth(hours(48)[-25:], T0, '24h')['spanHours'], 24)
        self.assertEqual(gr.warmth(hours(200), T0, '7d')['spanHours'], 168)
        # This Mac online in 5 of 12 snapshots: its own bar would cover other hours than its
        # peers', so it isn't shown; the peers' share still is.
        sparse = gr.warmth(hours(6, mine=5), T0, '24h')
        self.assertEqual((sparse['peersWarm'], sparse['selfWarm']), (0.6, None))
        self.assertEqual(sparse['selfCoverage'], 0.417)
        # Too few peers a snapshot: nothing, however long.
        few = [{**r, 'online': 48} for r in hours(48)]
        self.assertIsNone(gr.warmth(few, T0, '7d')['peersWarm'])

    def test_watchdog_lines(self):
        text = '\n'.join(
            [
                '[2026-09-28T03:40:10Z] watchdog: provider down 300s; restart issued',
                '[2026-09-28T03:50:10Z] watchdog: v0.9.11 passed 600s stabilization; promoted',
                '[2026-09-28T04:00:10Z] watchdog: v0.9.12 failed start 1/3',
                '[2026-09-28T04:00:11Z] watchdog: heartbeat ok',
                'garbage',
            ]
        )
        events = gr.parse_watchdog(text)
        self.assertEqual([what for _, what in events], ['watchdog', 'update', 'update'])
        self.assertEqual(events[0][0], 1_790_566_810)  # 2026-09-28T03:40:10Z

    def test_switch_lines_name_who_asked(self):
        marks = [T0 - 2 * M]
        auto = 'Restarting from gpt-oss-20b for a qualified automatic switch.'
        now_line = 'Restarting from gemma-4-26b-qat-4bit now. Darkbloom refuses new work'
        self.assertEqual(gr.switch_who(T0, auto, marks), ('bloomgauge', 'switch'))
        self.assertEqual(
            gr.switch_who(T0, 'Restarting gemma on the same model because work stopped', []),
            ('bloomgauge', 'repair'),
        )
        self.assertEqual(gr.switch_who(T0, now_line, marks), ('you', 'pick'))
        self.assertEqual(gr.switch_who(T0, now_line, []), ('bloomgauge', 'switch'))
        self.assertEqual(gr.switch_who(T0 + H, now_line, marks), ('bloomgauge', 'switch'))
        self.assertEqual(
            gr.switch_who(T0, 'after the authorized five-minute manual idle timeout', []),
            ('you', 'pick'),
        )
        # A restore (the manager's, or Keep this Mac earning's through it) is a repair, even
        # right after a pick: it was a 'switch', or 'you' within PICK_BEFORE of one.
        restore = 'Restoring gemma (readiness watchdog). No accepted work is cancelled.'
        self.assertEqual(gr.switch_who(T0, restore, marks), ('bloomgauge', 'repair'))

    def test_command_evidence_merges_journal_events_and_budget_decisions(self):
        events = [
            (T0, 'switching', MODEL, 'Restarting from X for a qualified automatic switch.'),
            (T0 + 30, 'stall-restart', MODEL, 'Still no work.'),  # same command, 30 s later
            (T0 + H, 'manual-requested', 'gpt-oss-20b', 'Manual selection from Mac.'),
            (T0 + 2 * H, 'recovered', MODEL, 'Watchdog restored gemma.'),
            # The launch-agent wording before BK Main's 6226484, then the background service's.
            (T0 + 3 * H, 'manager-notice', None, 'Darkbloom was not running because its launch '
             'agent was not loaded (a relaunch failed). BloomGauge loaded it again.'),
            (T0 + 3.5 * H, 'manager-notice', None, 'Darkbloom stopped and its background service '
             'did not start again (a restart failed). BloomGauge started it.'),
            (T0 + 3.75 * H, 'manager-notice', None, 'Darkbloom stopped and its background '
             'service did not start again (a restart failed). Starting it did not work yet.'),
            (T0 + 4 * H, 'switched', MODEL, 'warm and ready'),
            # Darkbloom's own availability window opening is not you starting it (G1 logs both).
            (T0 + 8 * H, 'user-resume', MODEL, 'Darkbloom’s availability window opened (off '
             'since 10:00 PM).'),
            (T0 + 8.5 * H, 'user-resume', MODEL, 'Darkbloom is running again (off since 3:00 PM).'),
        ]  # fmt: skip
        decisions = [
            (T0 + 5 * H, 'voluntary', 'switch', MODEL, 1),
            (T0 + 6 * H, 'recovery', 'restart', MODEL, 0),  # refused: no command
            (T0 + 7 * H, 'manual', 'start', MODEL, 1),
            (T0 + 8 * H, 'recovery', 'purge', None, 1),  # not a restart
        ]
        journal = [(T0 + 9 * H, 'Darkbloom started. Waiting for model readiness'),
                   (T0 + 10 * H, 'Darkbloom stopped. Automatic switching is paused.')]  # fmt: skip
        commands = gr.command_evidence(events, decisions, journal)
        self.assertEqual(
            [(round((c[0] - T0) / H, 2), c[1], c[2]) for c in commands],
            [
                (0, 'bloomgauge', 'switch'),
                (1, 'you', 'pick'),
                (2, 'bloomgauge', 'repair'),
                (3, 'bloomgauge', 'repair'),
                (3.5, 'bloomgauge', 'repair'),
                (5, 'bloomgauge', 'switch'),
                (7, 'you', 'start'),
                (8.5, 'you', 'start'),
                (9, 'you', 'start'),
            ],
        )
        schedule = ('Darkbloom’s availability schedule (Mon 22:00-08:00) has this Mac off until '
                    '10:00 PM. BloomGauge leaves it off.')  # fmt: skip
        stops = [(T0, 'user-stop', None, ''), (T0 + H, 'user-stop', None, schedule)]
        self.assertEqual(gr.user_stops(stops, journal), [T0, T0 + 10 * H])

    def test_start_times_are_distinct_process_starts(self):
        sessions = [
            {'providerStartedAt': T0, 'models': [MODEL]},
            {'providerStartedAt': T0, 'models': ['gpt-oss-20b']},  # a switch inside the process
            {'providerStartedAt': T0 - 8 * D, 'models': [MODEL]},
            {'providerStartedAt': 'x'},
            'junk',
        ]
        starts = gr.start_times(sessions, T0 - 7 * D, T0 + H, {'at': T0 + 600, 'models': [MODEL]})
        self.assertEqual([s['at'] for s in starts], [T0, T0 + 600])

    def test_each_start_gets_one_cause(self):
        starts = [{'at': T0 + k * H, 'models': [MODEL]} for k in range(7)]
        commands = [
            (T0 - 5 * M, 'bloomgauge', 'switch', 'gpt-oss-20b'),  # -> start 0
            (T0 + H - 30, 'you', 'pick', MODEL),  # -> start 1
            (T0 + 2 * H - 9 * M, 'bloomgauge', 'repair', MODEL),  # then the watchdog -> start 2
        ]
        watchdog = [(T0 + 2 * H - 60, 'watchdog'), (T0 + 3 * H + 600, 'update')]
        off = {T0 + 5 * H}
        out = gr.attribute_starts(
            starts, commands, watchdog, lambda at: at in off, stops=[T0 + 4 * H - 20 * M]
        )
        self.assertEqual(
            [(r['who'], r['what']) for r in out],
            [
                ('bloomgauge', 'switch'),
                ('you', 'pick'),
                ('darkbloom', 'watchdog'),
                ('darkbloom', 'update'),
                ('you', 'start'),  # started again after the user's stop
                ('mac', 'boot'),
                ('unknown', None),
            ],
        )
        self.assertEqual(out[0]['model'], 'gpt-oss-20b')
        self.assertEqual(out[6]['model'], MODEL)
        summary = gr.restart_summary(out, T0 + 6 * H + 60)
        week = summary['windows']['7d']
        self.assertEqual(
            (week['total'], week['bloomgauge'], week['darkbloom'], week['you'], week['mac']),
            (7, 1, 2, 2, 1),
        )
        self.assertEqual((week['switches'], week['repairs']), (1, 0))
        self.assertEqual([r['at'] for r in summary['recent']][:2], [T0 + 6 * H, T0 + 5 * H])

    def test_a_command_explains_only_the_first_start_after_it(self):
        starts = [{'at': T0, 'models': []}, {'at': T0 + 10 * M, 'models': []}]
        out = gr.attribute_starts(starts, [(T0 - 60, 'bloomgauge', 'switch', MODEL)])
        self.assertEqual([r['who'] for r in out], ['bloomgauge', 'unknown'])

    def test_a_stop_noted_just_after_the_start_is_not_a_later_stop(self):
        starts = [{'at': T0, 'models': []}, {'at': T0 + 5 * H, 'models': []}]
        out = gr.attribute_starts(starts, [], stops=[T0 - 60, T0 + 12])
        self.assertEqual([r['who'] for r in out], ['you', 'unknown'])

    def test_clean_makes_strict_json(self):
        value = gr.clean({'a': float('nan'), 'b': (1, float('inf')), 3: {'c': True}, 'd': object})
        json.dumps(value, allow_nan=False)
        self.assertIsNone(value['a'])
        self.assertEqual(value['b'], [1, None])
        self.assertIs(value['3']['c'], True)


class PeerWarmthTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.cell = 'M5 Pro|48'
        self.peers = gr.PeerWarmth(self.h, lambda: self.cell, lambda: {'me'})

    def stats(self, warm_peers=3, cold_peers=2, me=True):
        providers = [provider('p%d' % i) for i in range(warm_peers)]
        providers += [provider('c%d' % i, model='') for i in range(cold_peers)]
        if me is not None:
            providers.append(provider('me', model=MODEL if me else ''))
        return {'providers': providers}

    def test_samples_every_five_minutes_and_keeps_counts_only(self):
        for k in range(20):  # every minute for 20 minutes: 4 samples at most
            self.peers.on_network('stats', self.stats(), T0 + k * M)
        self.peers.on_network('capacity', self.stats(), T0 + 30 * M)
        with self.h.lock:
            rows = [tuple(r) for r in self.h.db.execute('SELECT * FROM guardian_peer_warmth')]
        self.assertEqual(len(rows), 1)
        hour, cell, snapshots, online, warm, ready, mine, mine_warm, mine_ready = rows[0]
        self.assertEqual((cell, snapshots), (self.cell, 4))
        self.assertEqual((online, warm, ready), (20, 12, 12))
        self.assertEqual((mine, mine_warm, mine_ready), (4, 4, 4))
        self.assertNotIn('p0', json.dumps(rows))

    def test_view_compares_this_mac_with_its_peers(self):
        for k in range(72):
            # Six hours, a sample every 5 minutes. Peers: 3 of 5 warm. This Mac: warm in 54
            # of 72.
            self.peers.on_network('stats', self.stats(me=k >= 18), T0 + k * 300)
        view = self.peers.view(T0 + 72 * 300)
        day = view['windows']['24h']
        self.assertEqual(view['cell'], self.cell)
        self.assertEqual(day['peerMacs'], 5.0)
        self.assertEqual(day['peersWarm'], 0.6)
        self.assertEqual(day['selfWarm'], 0.75)
        self.assertEqual((day['hours'], day['spanHours'], day['selfCoverage']), (6, 6, 1.0))
        # Six hours are no week: its shares wait for two days of readings.
        self.assertIsNone(view['windows']['7d']['peersWarm'])
        self.assertEqual(view['now']['online'], 5)
        self.assertEqual(view['now']['selfWarm'], True)
        # Stale: no "now" after 15 minutes; the hourly rows remain.
        later = self.peers.view(T0 + 72 * 300 + 16 * M)
        self.assertIsNone(later['now'])
        self.assertEqual(later['windows']['24h']['peersWarm'], 0.6)
        # Five minutes in (one sample): no window has enough, whatever it is called.
        fresh = gr.PeerWarmth(History(':memory:'), lambda: self.cell, lambda: {'me'})
        self.addCleanup(fresh.h.close)
        fresh.on_network('stats', self.stats(), T0)
        first = fresh.view(T0 + 5 * M)
        self.assertEqual(
            [first['windows'][w]['peersWarm'] for w in ('24h', '7d')], [None, None]
        )
        self.assertEqual(first['windows']['7d']['spanHours'], 1)
        self.assertEqual(first['now']['online'], 5)  # the card's "right now"

    def test_an_app_restart_continues_the_hour_and_old_rows_go(self):
        with self.h.lock:
            self.h.db.execute(
                'INSERT INTO guardian_peer_warmth VALUES(?,?,?,?,?,?,?,?,?)',
                (T0 - 9 * D, self.cell, 1, 5, 5, 5, 1, 1, 1),
            )
            self.h.db.commit()
        self.peers.on_network('stats', self.stats(), T0)
        again = gr.PeerWarmth(self.h, lambda: self.cell, lambda: {'me'})
        again.on_network('stats', self.stats(), T0 + 400)
        with self.h.lock:
            rows = [
                tuple(r)
                for r in self.h.db.execute(
                    'SELECT hour,snapshots FROM guardian_peer_warmth ORDER BY hour'
                )
            ]
        self.assertEqual(rows, [(T0, 2)])

    def test_nothing_without_this_macs_cell(self):
        self.cell = None
        self.peers.on_network('stats', self.stats(), T0)
        self.assertIsNone(self.peers.view(T0))
        with self.h.lock:
            self.assertEqual(
                self.h.db.execute('SELECT COUNT(*) FROM guardian_peer_warmth').fetchone()[0], 0
            )


class FakeOptimizer:
    def __init__(self, raw, stall=None):
        self.lock = threading.RLock()
        self.raw = raw
        self.state = {'mode': 'demand', 'account': ACCOUNT, 'device': DEVICE}
        self.status = 'watching'
        self.detail = 'Holding home model gemma-4-26b-qat-4bit.'
        self.next_switch = None
        idle = {'status': 'idle', 'fresh': True}
        self.stall = types.SimpleNamespace(snapshot=lambda now: stall or {**idle, 'at': now})


def guardian_view(now, **over):
    """guardian_modes.Guardian.view()'s shape (G1's Optimizer card)."""
    return {
        'enabled': True,
        'scope': 'manual',
        'owner': 'you',
        'selection': MODEL,
        'autopilot': False,
        'keepWarm': True,
        'label': guardian_modes.LABEL,
        'explain': guardian_modes.EXPLAIN,
        'detail': guardian_modes.TEXT['manual'] % MODEL,
        'attention': None,
        'last': None,
        'canChange': True,
        'lastRequestId': None,
        'at': now,
        **over,
    }


class ReportTests(unittest.TestCase):
    def setUp(self):
        # The app's vm_stat reading (guardian_verdict.VM) never runs in these tests.
        self.vm = FakeVm(0.713)
        patcher = mock.patch.object(guardian_verdict, 'VM', self.vm)
        patcher.start()
        self.addCleanup(patcher.stop)
        # Nor does lsof (B13): the default port check sees nothing listening.
        self.lsof = FakeLsof()
        patcher = mock.patch.object(guardian_ports, 'PortCheck', lambda: fake_ports(self.lsof))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        DecisionJournal(self.h)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        ProviderSessions(self.h, self.tmp.name)
        self.now = T0 + 6 * H
        self.optimizer = FakeOptimizer(raw_state(self.now))
        self.evidence = types.SimpleNamespace(
            own_cell=lambda: 'M5 Pro|48',
            self_percentile=lambda hours, now: {
                'cell': 'M5 Pro|48', 'model': MODEL, 'dedicated': True, 'at': now - 60,
                'windows': 40, 'req_h': 11.94, 'percentile': 0.383, 'peers': 41,
                'peer_req_h_median': 20.26, 'peer_p_zero': 0.12,
            },
            table=lambda hours, now: {'cell': 'M5 Pro|48', 'models': []},
        )  # fmt: skip
        self.collector = types.SimpleNamespace(
            history=self.h,
            optimizer=self.optimizer,
            network_evidence=self.evidence,
            network_self_ids=lambda: {'me'},
            network=types.SimpleNamespace(listeners=[]),
            home=pathlib.Path(self.tmp.name),
            demand_identity=lambda: (ACCOUNT, DEVICE),
            account=ACCOUNT,
            lock=threading.RLock(),
            hardware={'powerSource': 'AC Power', 'memoryTotalGB': 48.0, 'memoryAvailableGB': 18.0},
            hardware_at=self.now - 1,
        )

    def sql(self, statement, args=()):
        with self.h.lock:
            self.h.db.execute(statement, args)
            self.h.db.commit()

    def session(self, started):
        data = {'startedAt': started, 'providerStartedAt': started, 'models': [MODEL],
                'startReason': 'service_restarted'}  # fmt: skip
        self.sql('INSERT INTO provider_sessions(scope,data) VALUES(?,?)', ('s', json.dumps(data)))

    def event(self, at, kind, detail, model=MODEL):
        self.store.event(ACCOUNT, DEVICE, at, kind, model, detail)

    def test_the_report_names_restarts_actions_peers_and_work(self):
        self.event(T0 - 60, 'switching', 'Restarting from X for a qualified automatic switch.')
        self.session(T0)
        self.event(T0 + 2 * H - 60, 'switching', 'Restarting from X now. It refuses new work.')
        self.sql(
            'INSERT INTO optimizer_decisions(account,device,at,updated,reason) VALUES(?,?,?,?,?)',
            (ACCOUNT, DEVICE, T0 + 2 * H - 90, T0 + 2 * H - 90,
             'Automatic switching is paused. Recording continues.'),
        )  # fmt: skip
        self.session(T0 + 2 * H)
        self.session(T0 + 4 * H)  # the running process: nothing explains it
        self.sql(  # the Mac was awake before it (without readings: "the Mac was off")
            'INSERT INTO samples(at) SELECT value FROM json_each(?)',
            (json.dumps(list(range(T0 + 4 * H - 300, T0 + 4 * H))),),
        )
        self.event(self.now - 600, 'stall-probe', 'Work stopped while network demand held.')
        with mock.patch.dict(guardian_modes._latest, clear=True):  # no control tick yet
            report = gr.attach(self.collector)
            self.assertEqual(self.collector.network.listeners, [report.peers.on_network])
            value = report.report(self.now)
        json.dumps(value, allow_nan=False)
        self.assertEqual(
            set(value),
            {'at', 'facts', 'bloomgauge', 'actions', 'restarts', 'peers', 'work', 'network',
             'darkbloomUpdate'},  # fmt: skip
        )
        self.assertIsNone(value['darkbloomUpdate'])  # no release guard rows, no budget record
        self.assertIsNone(value['network'])  # no reading of Darkbloom's models file yet
        restarts = value['restarts']
        self.assertEqual(
            [(r['who'], r['what']) for r in restarts['recent']],
            [('unknown', None), ('you', 'pick'), ('bloomgauge', 'switch')],
        )
        self.assertEqual(restarts['windows']['24h']['total'], 3)
        self.assertEqual(value['actions'][0]['kind'], 'stall-probe')
        self.assertEqual(
            [a['who'] for a in value['actions'] if a['kind'] == 'switching'], ['you', 'bloomgauge']
        )
        self.assertEqual(value['facts']['provider']['warm'], [MODEL])
        # G1 is in this tree now (this test once asserted None: "no G1"): its scope for the
        # optimizer's settings, demand mode with the Manager, is 'manager'. The no-G1 path:
        # test_without_guardian_modes.
        self.assertEqual(value['facts']['scope'], 'manager')
        self.assertIsNone(value['facts']['keepEarning'])  # this optimizer has no Guardian
        self.assertIsNone(value['facts']['keepLoaded'])  # no G2
        self.assertIsNone(value['facts']['mac']['battery'])  # no G5
        self.assertIsNone(value['bloomgauge']['budget'])  # no G4
        self.assertIs(value['bloomgauge']['manager'], True)  # its ladder holds the home model
        # The soak: the verdict trigger's spells get test requests only (nothing else promised).
        self.assertIs(
            value['bloomgauge']['verdictProbeOnly'], stall_recovery.VERDICT_PROBE_ONLY
        )
        mac = value['facts']['mac']
        self.assertEqual((mac['memoryPressure'], mac['memoryPressureSource']), (0.713, 'vm_stat'))
        self.assertEqual(value['bloomgauge']['detail'], self.optimizer.detail)
        self.assertEqual(value['work']['percentile'], 0.383)
        self.assertEqual(value['work']['peerMedianReqPerHour'], 20.3)
        self.assertEqual(value['peers']['cell'], 'M5 Pro|48')
        self.assertIsNone(value['peers']['windows']['24h']['peersWarm'])  # nothing sampled yet

    def test_work_names_macs_like_this_one_on_another_model(self):
        # Starved home (Oct 1): the 2-h share of this cell's windows on gemma without work, and
        # the other model its dedicated Macs get most work on (stall_recovery.class_work).
        self.evidence.self_percentile = lambda hours, now: {
            'cell': 'M3 Pro|36', 'model': MODEL, 'dedicated': True, 'at': now - 60,
            'windows': 24 if hours == 2 else 48, 'req_h': 0.0, 'percentile': 0.5, 'peers': 4,
            'peer_req_h_median': 0.0, 'peer_p_zero': 0.97,
        }  # fmt: skip
        gpt = {'model': 'gpt-oss-20b', 'source': 'cell', 'dedicated_only': True, 'providers': 6,
               'windows': 20, 'req_h': 84.4}  # fmt: skip
        self.evidence.table = lambda hours, now: {'models': [gpt]} if hours == 2 else None
        work = gr.GuardianReport(self.collector).report(self.now)['work']
        self.assertEqual(
            work['classWork'],
            {'model': MODEL, 'zeroShare': 0.97, 'peers': 4, 'starved': True,
             'other': {'model': 'gpt-oss-20b', 'reqPerHour': 84.4, 'macs': 6}},
        )  # fmt: skip
        # Missing evidence: the rest of the section stands.
        self.evidence.table = lambda hours, now: 1 / 0
        with self.assertLogs('bloom.guardian.report', 'ERROR'):
            work = gr.GuardianReport(self.collector).report(self.now)['work']
        self.assertIsNone(work['classWork'])
        self.assertEqual(work['peers'], 4)

    def test_network_is_each_served_model_s_last_day_across_darkbloom(self):
        day = {
            'model': 'gemma-4-26b',  # the file's id for this Mac's gemma-4-26b-qat-4bit
            'status': 'crowded',
            'demand': {'requests': 1000, 'served': 990,
                       'turned_away': {'no_free_machine': 10}},
            'supply': {'avg_loaded_machines': 300.0, 'busy_share': 0.04},
        }  # fmt: skip
        self.h.cache(network_supply_demand.LATEST, {'models': [day], 'fetchedAt': self.now - 600})
        network = gr.GuardianReport(self.collector).report(self.now)['network']
        self.assertEqual(
            network,
            [{'model': MODEL, 'label': 'crowded', 'turnedAway': 0.01,
              'reason': 'no_free_machine', 'machines': 300.0, 'busy': 0.04,
              'short': {'hours': 0, 'of': 0}}],
        )  # fmt: skip
        # A model the file leaves out, or a reading hours old: nothing to say.
        self.optimizer.raw = raw_state(self.now, advertised_models=['gpt-oss-20b'])
        self.assertIsNone(gr.GuardianReport(self.collector).report(self.now)['network'])
        self.optimizer.raw = raw_state(self.now)
        later = self.now + network_supply_demand.FRESH_SECONDS
        self.assertIsNone(gr.GuardianReport(self.collector).report(later)['network'])

    def test_cached_for_half_a_minute(self):
        report = gr.GuardianReport(self.collector)
        first = report.report(self.now)
        self.assertIs(report.report(self.now + 29), first)
        self.assertIsNot(report.report(self.now + 31), first)

    def test_no_vm_stat_while_darkbloom_reports_its_pressure(self):
        self.optimizer.raw = raw_state(self.now, system={'memory_pressure': 0.55})
        mac = gr.GuardianReport(self.collector).report(self.now)['facts']['mac']
        self.assertEqual((mac['memoryPressure'], mac['memoryPressureSource']), (0.55, 'darkbloom'))
        self.assertEqual(self.vm.calls, 0)
        self.vm.value = None  # vm_stat unreadable, and Darkbloom doesn't report it: unknown
        self.optimizer.raw = raw_state(self.now)
        mac = gr.GuardianReport(self.collector).report(self.now)['facts']['mac']
        self.assertEqual((mac['memoryPressure'], mac['memoryPressureSource']), (None, None))

    def test_without_guardian_modes(self):
        """A build without G1 (the optional import fails): no scope, no Keep this Mac earning."""
        with mock.patch.dict(sys.modules, {'guardian_modes': None}):
            value = gr.GuardianReport(self.collector).report(self.now)
        self.assertIsNone(value['facts']['scope'])
        self.assertIsNone(value['facts']['keepEarning'])
        self.assertIsNotNone(value['facts']['provider'])

    def test_keep_this_mac_earning_in_brief(self):
        """G1's view in brief, in its own words, per scope; a view that doesn't fit is None."""
        cases = {
            'manual on': guardian_view(self.now),
            'manual off': guardian_view(
                self.now, enabled=False, keepWarm=False, detail=guardian_modes.TEXT['off']
            ),
            'autopilot': guardian_view(
                self.now, scope='autopilot', owner='autopilot', keepWarm=False,
                autopilot=True, detail=guardian_modes.TEXT['autopilot'], autopilotPhase='shadow',
            ),
            'stopped': guardian_view(
                self.now, scope='stopped', owner=None, keepWarm=False,
                detail=guardian_modes.TEXT['stopped'],
            ),
            # A pause on purpose (guardian_pause): who holds Darkbloom, only one of the three.
            'paused on battery': guardian_view(
                self.now, scope='stopped', owner=None, keepWarm=False, paused='battery',
                detail=guardian_modes.TEXT['paused'],
            ),
            'paused by you': guardian_view(
                self.now, scope='stopped', owner=None, keepWarm=False, paused='user',
                detail=guardian_modes.TEXT['paused'],
            ),
            'held by an add-on': guardian_view(
                self.now, scope='stopped', owner=None, keepWarm=False, paused='addon',
                detail=guardian_modes.TEXT['paused'],
            ),
            'paused by something unknown': guardian_view(
                self.now, scope='stopped', owner=None, keepWarm=False, paused='phone',
                detail=guardian_modes.TEXT['paused'],
            ),
        }  # fmt: skip
        for name, view in cases.items():
            self.optimizer.guardian = types.SimpleNamespace(view=lambda now, v=view: v)
            brief = gr.GuardianReport(self.collector).report(self.now)['facts']['keepEarning']
            held = view.get('paused')
            paused = held if held in ('battery', 'user', 'addon') else None
            self.assertEqual(
                brief,
                {
                    'enabled': view['enabled'],
                    'scope': view['scope'],
                    'owner': view['owner'],
                    'keepWarm': view['keepWarm'],
                    'autopilot': view['autopilot'],
                    'autopilotPhase': view.get('autopilotPhase'),
                    'paused': paused,
                    'detail': view['detail'],
                    'explain': guardian_modes.EXPLAIN,
                    'attention': None,
                },
                name,
            )
        self.optimizer.guardian = types.SimpleNamespace(view=lambda now: {'scope': 'manual'})
        self.assertIsNone(gr.keep_earning(self.optimizer, self.now))
        self.optimizer.guardian = types.SimpleNamespace(view=lambda now: 1 / 0)
        self.assertIsNone(gr.keep_earning(self.optimizer, self.now))
        manual = FakeOptimizer(raw_state(self.now))
        manual.state['mode'] = 'observe'  # Manual: no Manager, so no home model to hold
        report = gr.GuardianReport(self.collector)
        self.assertIs(report.bloomgauge(manual, self.now)['manager'], False)

    def test_guardian_modules_when_bundled(self):
        self.optimizer.keep_loaded = types.SimpleNamespace(
            view=lambda now: {'enabled': False, 'state': 'off', 'recommended': True,
                              'detail': 'Off. Darkbloom unloads the model after 1 h without '
                              'requests, its default.', 'reason': 'Darkbloom pays the base '
                              'reward only while a model is loaded.', 'recommendation':
                              'Darkbloom unloaded this Mac’s model 2 times in the last 7 days.',
                              'policy': {'minutes': 60, 'chosen': False, 'summary': ''}}
        )  # fmt: skip
        self.optimizer.guardian_budget = types.SimpleNamespace(
            view=lambda now: {'hour': 1, 'day': 4, 'limits': {'hour': 3, 'day': 6, 'reserve': 2},
                              'backoff': {'count': 2, 'retryAt': now + 300},
                              'quarantine': None, 'healthySince': now - 600, 'attempts': []}
        )  # fmt: skip
        self.collector.power = types.SimpleNamespace(
            view=lambda now: {'source': 'battery', 'percent': 42.0, 'runway': 'about 1 h 50 min',
                              'runwayMinutes': 110, 'lid': 'open', 'lidSleeps': True,
                              'fileVault': True, 'hints': [{'id': 'lid', 'text': 'Closing the lid '
                                                            'puts this Mac to sleep.'}]}
        )  # fmt: skip
        self.sql(
            'CREATE TABLE guardian_decisions(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT '
            'NULL, last_at REAL NOT NULL, repeats INTEGER NOT NULL DEFAULT 1, who TEXT, kind '
            'TEXT, action TEXT, target TEXT, allowed INTEGER, code TEXT, reason TEXT, why TEXT, '
            'evidence TEXT)'
        )
        self.sql(
            'INSERT INTO guardian_decisions(at,last_at,repeats,who,kind,action,target,allowed,'
            'code,reason,why,evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
            (self.now - 900, self.now - 300, 20, 'stall.restart', 'recovery', 'restart', MODEL,
             0, 'hour-cap', 'BloomGauge already restarted Darkbloom 3 times in the last hour, '
             'its limit. It can again at 1:05 PM.', 'Work stopped.', '{}'),
        )  # fmt: skip
        value = gr.GuardianReport(self.collector).report(self.now)
        self.assertEqual(
            value['facts']['keepLoaded'],
            {
                'enabled': False,
                'state': 'off',
                'recommended': True,
                'idleMinutes': 60,
                'detail': 'Off. Darkbloom unloads the model after 1 h without requests, its '
                'default.',
                'reason': 'Darkbloom pays the base reward only while a model is loaded.',
                'recommendation': 'Darkbloom unloaded this Mac’s model 2 times in the last 7 '
                'days.',
            },
        )
        budget = value['bloomgauge']['budget']
        self.assertEqual(
            (budget['hour'], budget['day'], budget['limits']), (1, 4, {'hour': 3, 'day': 6})
        )
        self.assertEqual(budget['retryAt'], self.now + 300)
        battery = value['facts']['mac']['battery']
        self.assertEqual(
            (battery['source'], battery['percent'], battery['runwayMinutes']), ('battery', 42, 110)
        )
        # With their ids, so the screen shows G9's macOS-update warning and G5's hint once.
        self.assertEqual(
            battery['hints'], [{'id': 'lid', 'text': 'Closing the lid puts this Mac to sleep.'}]
        )
        refused = value['actions'][0]
        self.assertEqual(
            (refused['source'], refused['ok'], refused['code'], refused['repeats']),
            ('decision', False, 'hour-cap', 20),
        )
        self.assertIn('3 times in the last hour', refused['detail'])

    def test_actions_name_every_kind_the_screen_explains(self):
        """G1's, G2's and the ladder's rows are shown ('stall-unstarted' too); the verdict
        trigger's 'stall-shadow' rows never are (internal)."""
        now = self.now
        schedule = ('Darkbloom’s availability schedule (Mon 22:00-08:00) has this Mac off until '
                    '10:00 PM. BloomGauge leaves it off.')  # fmt: skip
        rows = [
            (now - 60 * M, 'user-stop', schedule),
            (now - 50 * M, 'guardian', 'Keep this Mac earning turned off from the phone.'),
            (now - 40 * M, 'guardian', 'Keep this Mac earning · your model gemma-4-26b-qat-4bit '
             '(Manual): Reloading gemma-4-26b-qat-4bit after Darkbloom unloaded it while idle.'),
            (now - 30 * M, 'keep-loaded', 'Darkbloom restarted and now keeps the model loaded.'),
            (now - 20 * M, 'stall-unstarted', 'The restart could not start for 5 minutes (the '
             'switch checks refused it).'),
            (now - 10 * M, 'stall-shadow', "Only a test request. BloomGauge doesn't restart for "
             'this reason yet (it is still being tested); it would restart Darkbloom now.'),
            (now - 5 * M, 'recovered', 'Darkbloom’s background service was started again.'),
            (now - 4 * M, 'user-resume', 'Darkbloom is running again (off since 3:00 PM).'),
        ]  # fmt: skip
        for at, kind, detail in rows:
            self.event(at, kind, detail)
        actions = gr.GuardianReport(self.collector).report(now)['actions']
        self.assertEqual(
            [(a['kind'], a['who'], a['ok']) for a in actions],
            [
                ('user-resume', 'you', None),
                ('recovered', 'bloomgauge', None),
                ('stall-unstarted', 'bloomgauge', False),
                ('keep-loaded', 'bloomgauge', None),
                ('guardian', 'bloomgauge', None),
                ('guardian', 'you', None),
                ('user-stop', 'darkbloom', None),  # Darkbloom's own schedule, not your stop
            ],
        )
        self.assertNotIn('stall-shadow', json.dumps(actions))

    def test_decisions_are_shown_once_and_refusals_always(self):
        """G4's allowed commands already in the activity log (the same command, the same who,
        within 90 s) and the quarantine its own notice tells are left out; refusals stay."""
        self.sql(
            'CREATE TABLE guardian_decisions(id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT '
            'NULL, last_at REAL NOT NULL, repeats INTEGER NOT NULL DEFAULT 1, who TEXT, kind '
            'TEXT, action TEXT, target TEXT, allowed INTEGER, code TEXT, reason TEXT, why TEXT, '
            'evidence TEXT)'
        )
        now = self.now

        def decide(at, who, kind, action, allowed, code, reason='', why=''):
            self.sql(
                'INSERT INTO guardian_decisions(at,last_at,repeats,who,kind,action,target,'
                'allowed,code,reason,why,evidence) VALUES(?,?,1,?,?,?,?,?,?,?,?,?)',
                (at, at, who, kind, action, MODEL, allowed, code, reason, why, '{}'),
            )

        self.event(now - 50 * M, 'switching', 'Restoring gemma (readiness watchdog). No accepted '
                   'work is cancelled; --force is never used.')  # fmt: skip
        decide(now - 50 * M + 2, 'manager.watchdog', 'recovery', 'restart', 1, 'ok',
               why='Restoring gemma (watchdog).')  # the same command: shown once
        decide(now - 40 * M, 'provider.stop', 'manual', 'stop', 1, 'manual',
               why='Stop in the model controls.')  # yours, nothing else says it
        decide(now - 30 * M, 'stall.restart', 'recovery', 'restart', 0, 'updating',
               reason='Darkbloom is updating itself (v0.9.12 replaced v0.9.11 at 12:40 PM); '
               'BloomGauge waits until 12:50 PM so it can settle.')
        self.event(now - 20 * M, 'manager-notice', 'BloomGauge restarted Darkbloom 3 times in a '
                   'row without any paid work within 30 minutes.')  # fmt: skip
        decide(now - 20 * M, 'guardian.quarantine', 'recovery', 'quarantine', 0, 'quarantine',
               reason='BloomGauge restarted Darkbloom 3 times in a row without any paid work.')
        # Lifted with no notice of its own in the log: said in full, not "an hour of ...".
        decide(now - 10 * M, 'guardian.quarantine', 'recovery', 'lift', 1, 'lifted',
               why='an hour of steady earning')
        actions = gr.GuardianReport(self.collector).report(now)['actions']
        self.assertEqual(
            [(a['source'], a['kind'], a['who'], a['ok']) for a in actions],
            [
                ('decision', 'lift', 'bloomgauge', True),
                ('event', 'manager-notice', 'bloomgauge', None),
                ('decision', 'restart', 'bloomgauge', False),
                ('decision', 'stop', 'you', True),
                ('event', 'switching', 'bloomgauge', None),
            ],
        )
        self.assertEqual(
            actions[0]['detail'],
            'BloomGauge may restart Darkbloom on its own again (an hour of steady earning).',
        )
        self.assertIn('updating itself', actions[2]['detail'])

    def test_a_broken_source_leaves_the_rest(self):
        self.evidence.self_percentile = lambda hours, now: 1 / 0
        stalled = {'status': 'stalled', 'silenceSeconds': float('nan'), 'fresh': True}
        self.optimizer.stall = types.SimpleNamespace(snapshot=lambda now: {**stalled, 'at': now})
        with self.assertLogs('bloom.guardian.report', 'ERROR'):
            value = gr.GuardianReport(self.collector).report(self.now)
        json.dumps(value, allow_nan=False)
        self.assertIsNone(value['work'])
        self.assertIsNone(value['bloomgauge']['stall']['silenceSeconds'])
        self.assertIsNotNone(value['facts'])

    def test_only_the_peer_table_is_written(self):
        self.session(T0)
        report = gr.GuardianReport(self.collector)
        with self.h.lock:
            before = self.h.db.total_changes
        report.report(self.now)
        with self.h.lock:
            self.assertEqual(self.h.db.total_changes, before)

    def test_reads_only_the_watchdog_log(self):
        dark = pathlib.Path(self.tmp.name) / '.darkbloom'
        dark.mkdir()
        (dark / 'watchdog.log').write_text(
            '[2026-09-29T15:00:00Z] watchdog: provider down 300s; restart issued\n'
        )
        self.session(1_790_694_030)  # 30 s after the restart line (15:00:00Z)
        value = gr.GuardianReport(self.collector).report(self.now)
        self.assertEqual(value['restarts']['recent'][-1]['who'], 'darkbloom')
        self.assertEqual(sorted(p.name for p in dark.iterdir()), ['watchdog.log'])

    # -- B13: another app on Darkbloom's port, or beside it (guardian_ports) --

    def verdict(self, code, at=None):
        at = self.now - 30 if at is None else at
        self.collector.guardian_verdict = types.SimpleNamespace(
            result={'at': at, 'verdict': {'at': at, 'code': code}}
        )

    def ports(self, now=None):
        return gr.GuardianReport(self.collector).report(now or self.now)['facts']['ports']

    def test_ports_names_ollama_while_this_mac_is_not_earning(self):
        self.lsof.listeners = [(777, 'ollama', 11434)]
        self.verdict('base_only')
        ports = self.ports()
        self.assertEqual(ports['state'], 'found')
        self.assertEqual(
            ports['conflicts'], [{'code': 'other_ai_app', 'name': 'Ollama', 'port': 11434}]
        )
        self.assertEqual(self.lsof.calls, [[1234, 11434]])

    def test_ports_stay_quiet_while_earning_or_stopped(self):
        self.lsof.listeners = [(777, 'ollama', 11434)]
        self.verdict('earning')
        self.assertIsNone(self.ports())  # Ollama beside a Mac that earns: nothing to say
        self.verdict('base_only')
        self.optimizer.raw = raw_state(self.now - H)  # Darkbloom isn't running
        self.assertIsNone(self.ports())
        self.assertEqual(self.lsof.calls, [])  # and no lsof ran

    def test_ports_check_the_local_endpoint_and_skip_darkbloom_itself(self):
        agent = ['/bin/darkbloom', 'start', '--foreground', '--local-endpoint', '--port', '8080']
        self.optimizer.read_agent = lambda: {'ProgramArguments': agent}
        self.verdict('earning')
        # Darkbloom's own listener (daemon-state's pid) on its port: clear.
        self.lsof.listeners = [(4242, 'provider', 8080)]
        ports = self.ports()
        self.assertEqual((ports['state'], ports['localPort']), ('clear', 8080))
        self.assertEqual(self.lsof.calls, [[8080]])  # earning: the AI ports aren't looked at
        # Another app holds it: the local endpoint is off, whatever the earnings.
        self.lsof.listeners = [(900, 'nginx', 8080)]
        value = fake_ports(self.lsof)
        report = gr.GuardianReport(self.collector, ports=value)
        ports = report.report(self.now)['facts']['ports']
        self.assertEqual(
            ports['conflicts'], [{'code': 'port_in_use', 'name': 'nginx', 'port': 8080}]
        )

    def test_ports_read_at_most_every_three_minutes_and_unknown_on_failure(self):
        self.verdict('not_eligible')
        report = gr.GuardianReport(self.collector)
        report.report(self.now)
        report.report(self.now + 60)  # the report is rebuilt; the port reading is kept
        self.assertEqual(len(self.lsof.calls), 1)
        later = self.now + guardian_ports.CHECK_SECONDS + 1
        self.optimizer.raw = raw_state(later)  # still running then
        self.verdict('not_eligible', later - 30)
        report.report(later)
        self.assertEqual(len(self.lsof.calls), 2)

        def timeout(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs.get('timeout'))

        ports = gr.GuardianReport(self.collector, ports=fake_ports(timeout)).report(later)
        self.assertEqual(ports['facts']['ports']['state'], 'unknown')
        self.assertEqual(ports['facts']['ports']['conflicts'], [])
        # And the rest of the report is unaffected.
        self.assertTrue(ports['facts']['provider']['running'])


# Sep 30: Darkbloom updated itself to 0.9.12 at 00:02 CDT (T0 is Sep 29 07:00 CDT).
UPDATE = T0 + 17 * H + 2 * M
GPT = 'gpt-oss-20b'


def capacity(rows, start, end, routable, step=30):
    """opt_network readings every `step` s in [start, end): routable Macs per model."""
    for moment in range(int(start), int(end), step):
        for model, count in routable.items():
            rows.append((moment, model, count))
    return rows


def sep_30_capacity(now, recent=None, days=3):
    """Routable Macs in the public capacity feed: this model at 500 and gpt-oss at 500 around
    `now` on the `days` days before, then `recent` ({model: count}) for the last 20 minutes
    (the 0.9.12 wave, drawn on this Mac's model: 500 -> 380)."""
    rows = []
    for k in range(1, days + 1):
        capacity(rows, now - k * 86400 - H, now - k * 86400 + H, {GPT: 500, MODEL: 500})
    return capacity(rows, now - 20 * M, now + 1, recent or {GPT: 500, MODEL: 380})


def utc(text):
    """Epoch seconds of a UTC time 'MM-DD HH:MM:SS' in 2026."""
    import datetime

    when = datetime.datetime.strptime('2026-' + text, '%Y-%m-%d %H:%M:%S')
    return when.replace(tzinfo=datetime.timezone.utc).timestamp()


# Andrew's Mac, Oct 1 (CDT = UTC-5): 0.9.14 -> 0.9.15 at 18:08:56, a same-version relaunch at
# 18:14, three failed starts, the watchdog's rollback to 0.9.14 at 18:25, then 0.9.16 at 19:31
# and 0.9.17 at 21:08 (guardian_release_events as G9 wrote them).
OCT_1 = [
    ('09-30 20:39:35', 'darkbloom', '0.9.14', '0.9.13', 'recovered', {'change': 'update'}),
    ('09-30 20:51:18', 'promoted', '0.9.14', None, None, {'stabilization': 600}),
    ('10-01 23:08:56', 'darkbloom', '0.9.15', '0.9.14', 'superseded',
     {'change': 'update', 'model': 'gemma-4-26b-qat-4bit'}),
    ('10-01 23:14:15', 'failed-start', '0.9.15', None, None, {'attempt': 1, 'limit': 3}),
    ('10-01 23:14:19', 'darkbloom', '0.9.15', '0.9.14', 'recorded',
     {'change': 'update', 'firstRun': True}),
    ('10-01 23:19:37', 'failed-start', '0.9.15', None, None, {'attempt': 2, 'limit': 3}),
    ('10-01 23:25:02', 'failed-start', '0.9.15', None, None, {'attempt': 3, 'limit': 3}),
    ('10-01 23:25:06', 'rollback', '0.9.15', None, None, {'restored': '0.9.14'}),
    ('10-01 23:25:06', 'quarantined', '0.9.15', None, None, {}),
    ('10-01 23:25:11', 'darkbloom', '0.9.14', '0.9.15', 'passed', {'change': 'rollback'}),
    ('10-02 00:31:18', 'darkbloom', '0.9.16', '0.9.14', 'passed', {'change': 'update'}),
    ('10-02 00:43:01', 'promoted', '0.9.16', None, None, {'stabilization': 600}),
    ('10-02 02:08:38', 'darkbloom', '0.9.17', '0.9.16', 'passed', {'change': 'update'}),
    ('10-02 02:20:20', 'promoted', '0.9.17', None, None, {'stabilization': 600}),
]  # fmt: skip


def release_db(rows):
    db = sqlite3.connect(':memory:')
    db.execute(
        'CREATE TABLE guardian_release_events(id INTEGER PRIMARY KEY, at REAL, kind TEXT, '
        'version TEXT, previous TEXT, status TEXT, detail TEXT)'
    )
    for when, kind, version, previous, status, detail in rows:
        db.execute(
            'INSERT INTO guardian_release_events(at,kind,version,previous,status,detail) '
            'VALUES(?,?,?,?,?,?)',
            (utc(when), kind, version, previous, status, json.dumps(detail)),
        )
    return lambda sql, args=(): db.execute(sql, args).fetchall()


class UpdateMomentTests(unittest.TestCase):
    """B30's update moment (guardian_report.update_moment, WILT-CROSSCHECK section 5.2): every
    version this Mac moved to counts, failed and rolled back too, from its first sign."""

    WITHIN = 18 * H  # B30: UPDATE_RECENT_SECONDS + BASE_NIGHT_SECONDS

    def moment(self, rows, now, **kwargs):
        query, cache = release_db(rows), lambda key: None
        found = gr.update_moment(query, cache, utc(now), self.WITHIN, **kwargs)
        return found and (found['at'], found['version'], found['change'])

    def test_oct_1_failed_update_rollback_then_two_more(self):
        at = utc('10-01 23:08:56')
        for now in ('10-01 23:10:00', '10-01 23:20:00', '10-01 23:30:00', '10-02 00:30:00'):
            with self.subTest(now=now):  # the relaunch and the rollback move nothing
                self.assertEqual(self.moment(OCT_1, now), (at, '0.9.15', 'update'))
        self.assertEqual(self.moment(OCT_1, '10-02 00:35:00'),
                         (utc('10-02 00:31:18'), '0.9.16', 'update'))  # fmt: skip
        self.assertEqual(self.moment(OCT_1, '10-02 02:10:00'),
                         (utc('10-02 02:08:38'), '0.9.17', 'update'))  # fmt: skip
        # What B30 read before: the rollback at 18:25, its baseline inside the wave.
        old = gr.darkbloom_change(release_db(OCT_1), lambda key: None, utc('10-01 23:30:00'),
                                  self.WITHIN)  # fmt: skip
        self.assertEqual((old['at'], old['version'], old['change']),
                         (utc('10-01 23:25:11'), '0.9.14', 'rollback'))  # fmt: skip

    def test_a_version_seen_only_failing_or_promoted(self):
        failed = [r for r in OCT_1 if r[1] != 'darkbloom']
        first = (utc('10-01 23:14:15'), '0.9.15')  # the first failed start
        self.assertEqual(self.moment(failed, '10-01 23:30:00')[:2], first)
        promoted = [r for r in OCT_1 if r[1] == 'promoted']
        self.assertEqual(self.moment(promoted, '10-02 02:30:00')[:2],
                         (utc('10-02 02:20:20') - 600, '0.9.17'))  # fmt: skip

    def test_the_publish_time_when_known_and_earlier(self):
        published = {'0.9.15': utc('10-01 22:50:00'), '0.9.2': utc('09-11 05:37:00')}
        self.assertEqual(self.moment(OCT_1, '10-01 23:30:00', published=published)[0],
                         utc('10-01 22:50:00'))  # fmt: skip
        # A version this Mac skipped is known only by its publish time.
        self.assertEqual(self.moment([], '09-11 06:00:00', published=published)[:2],
                         (utc('09-11 05:37:00'), '0.9.2'))  # fmt: skip

    def test_a_downgrade_is_its_own_moment_and_old_ones_age_out(self):
        rows = OCT_1[:2] + [('10-01 10:00:00', 'darkbloom', '0.9.13', '0.9.14', 'passed',
                             {'change': 'downgrade'})]  # fmt: skip
        self.assertEqual(self.moment(rows, '10-01 10:30:00'),
                         (utc('10-01 10:00:00'), '0.9.13', 'downgrade'))  # fmt: skip
        self.assertIsNone(self.moment(OCT_1, '10-02 21:00:00'))  # 0.9.17 is 18 h 51 min old


class DarkbloomUpdateTests(unittest.TestCase):
    def test_one_answer_shared_with_b30(self):
        import network_health

        # S1 (review of B30): B30's hold and othersAffected ask the same question the same way.
        self.assertIs(gr.others_affected, network_health.others_affected)
        self.assertIs(gr.fleet_now, network_health.fleet_now)
        self.assertEqual(network_health.FLEET_DROP, 0.10)  # work/b30-2026-09-30/THRESHOLD.md


class DarkbloomUpdateReportTests(unittest.TestCase):
    """The report's darkbloomUpdate: G9's change row (or the restart budget's), with whether
    other Macs lost work at the same time."""

    sql = ReportTests.sql

    def setUp(self):
        ReportTests.setUp(self)  # the same collector, without ReportTests' own tests
        self.now = UPDATE + 3 * H + 20 * M  # 03:22 CDT
        self.optimizer.raw = raw_state(self.now, version='0.9.12', started_at=UPDATE)

    def g9_row(self, at=UPDATE, status='recorded', change='update'):
        import guardian_release_guard

        guardian_release_guard.ensure_table(self.h)
        detail = {'change': change, 'model': MODEL, 'firstRun': True}
        self.sql(
            'INSERT INTO guardian_release_events(at,kind,version,previous,status,detail) '
            'VALUES(?,?,?,?,?,?)',
            (at, 'darkbloom', '0.9.12', '0.9.11', status, json.dumps(detail)),
        )

    def capacity(self, rows):
        with self.h.lock:
            self.h.db.executemany(
                'INSERT INTO opt_network(at,model,active,queued,warm,routable) VALUES(?,?,0,0,0,?)',
                rows,
            )
            self.h.db.commit()

    def update(self):
        return gr.GuardianReport(self.collector).report(self.now)['darkbloomUpdate']

    def test_the_sep_30_update_with_other_macs_affected(self):
        self.g9_row()
        self.capacity(sep_30_capacity(self.now))
        value = self.update()
        json.dumps(value, allow_nan=False)
        self.assertEqual(
            {k: value[k] for k in ('at', 'version', 'previous', 'change', 'source')},
            {'at': UPDATE, 'version': '0.9.12', 'previous': '0.9.11', 'change': 'update',
             'source': 'release guard'},
        )  # fmt: skip
        self.assertEqual(
            {k: value['fleet'][k] for k in ('scope', 'state', 'baseline', 'now')},
            {'scope': 'model', 'state': 'down', 'baseline': 500, 'now': 380},
        )
        self.assertIs(value['othersAffected'], True)

    def test_other_macs_recovering_are_seen_now_not_frozen_at_the_update(self):
        """S1: othersAffected is read now, as B30 reads it. Andrew's gemma night (-8.6%, inside
        its noise) is False, as B30 restarts; after the fleet recovers it is False again; while
        B30's notice for this update holds, a recovery under 15 minutes old still counts."""
        self.g9_row()
        self.capacity(sep_30_capacity(self.now, {GPT: 380, MODEL: 457}))
        self.assertIs(self.update()['othersAffected'], False)  # this model: 8.6%
        self.sql('DELETE FROM opt_network')
        rows = sep_30_capacity(self.now, {GPT: 500, MODEL: 380})
        rows = [r for r in rows if not (r[0] > self.now - 5 * M and r[1] == MODEL)]
        self.capacity(capacity(rows, self.now - 5 * M + 1, self.now + 1, {MODEL: 495}))
        value = self.update()
        self.assertEqual(value['fleet']['state'], 'easing')
        self.assertIs(value['othersAffected'], False)
        self.sql(
            'INSERT INTO opt_events(account,device,at,kind,model,detail) VALUES(?,?,?,?,?,?)',
            (ACCOUNT, DEVICE, UPDATE + 25 * M, 'stall-hold', MODEL,
             'Darkbloom updated itself to 0.9.12 at 12:02 AM and many Macs lost work too. '
             + stall_recovery.UPDATE_HOLD_WORDS + ' (Macs serving %s: 380, usually 500.)' % MODEL),
        )  # fmt: skip
        self.assertIs(self.update()['othersAffected'], True)  # B30 still holds

    def notice(self, at=UPDATE + 25 * M):
        """B30's notice for this update (a 'stall-hold' with UPDATE_HOLD_WORDS)."""
        self.sql(
            'INSERT INTO opt_events(account,device,at,kind,model,detail) VALUES(?,?,?,?,?,?)',
            (ACCOUNT, DEVICE, at, 'stall-hold', MODEL,
             'Darkbloom updated itself to 0.9.12 at 12:02 AM and many Macs lost work too. '
             + stall_recovery.UPDATE_HOLD_WORDS + ' (Macs serving %s: 380, usually 500.)' % MODEL),
        )  # fmt: skip

    def test_a_feed_gap_while_the_notice_holds_still_waits(self):
        """R2 (review of B30): the capacity feed can't tell (no readings), and B30 keeps holding
        through the gap (update_hold, UPDATE_UNKNOWN_SECONDS) until its one restart after the
        notice. The screen keeps waiting with it, then drops it once that restart is on record."""
        self.g9_row()
        value = self.update()
        self.assertIsNone(value['fleet'])
        self.assertIsNone(value['othersAffected'])  # no notice: nothing to judge by
        self.assertIs(value['holding'], False)
        self.notice()
        value = self.update()
        self.assertIs(value['othersAffected'], True)  # B30 holds through the gap
        self.assertIs(value['holding'], True)
        self.sql(
            'INSERT INTO opt_events(account,device,at,kind,model,detail) VALUES(?,?,?,?,?,?)',
            (ACCOUNT, DEVICE, self.now - 2 * M, 'stall-restart', MODEL,
             stall_recovery.BASE_RESTART_NOTE + '3 checks.'),
        )  # fmt: skip
        value = self.update()
        self.assertIsNone(value['othersAffected'])  # B23 restarted: the gap no longer holds
        self.assertIs(value['holding'], True)
        # A feed that can tell still decides, restart or not (update_hold checks it first).
        self.capacity(sep_30_capacity(self.now))
        self.assertIs(self.update()['othersAffected'], True)

    def test_the_hold_names_the_update_past_6_hours(self):
        """R3 (review of B30): once its notice is out, B30 judges by other Macs for a night,
        whatever the update's age; 'holding' lets the screen keep naming the update."""
        self.g9_row()
        self.now = UPDATE + 8 * H
        self.capacity(sep_30_capacity(self.now))
        value = self.update()
        self.assertIs(value['othersAffected'], True)
        self.assertIs(value['holding'], False)  # no notice: the screen's 6 h apply
        self.notice()
        value = self.update()
        self.assertIs(value['othersAffected'], True)
        self.assertIs(value['holding'], True)
        # A night after the notice B30 lets go, and so does 'holding'.
        self.now = UPDATE + 25 * M + stall_recovery.BASE_NIGHT_SECONDS + M
        self.sql('DELETE FROM opt_network')
        self.capacity(sep_30_capacity(self.now))
        self.assertIs(self.update()['holding'], False)

    def test_the_update_alone(self):
        self.g9_row()
        self.capacity(sep_30_capacity(self.now, {GPT: 498, MODEL: 497}))
        self.assertIs(self.update()['othersAffected'], False)
        self.sql('DELETE FROM opt_network')
        self.assertIsNone(self.update()['othersAffected'])  # nothing to judge by

    def test_within_2_h_against_the_half_hour_before_the_update_as_b30(self):
        """B30-signal: an hour after the update, the worse of this model and all models against
        the half hour before it (Andrew's night: all models 2,580 -> 2,300), where the same hour
        on the days before (2,300 then too) sees nothing; B30 reads the very same value."""
        import network_health

        self.g9_row()
        self.now = UPDATE + H
        rows = []
        for k in range(1, 4):
            day = self.now - k * 86400
            capacity(rows, day - H, day + H, {GPT: 1828, MODEL: 472})
        capacity(rows, UPDATE - H, UPDATE, {GPT: 2055, MODEL: 525})
        capacity(rows, UPDATE, self.now + 1, {GPT: 1828, MODEL: 472})
        self.capacity(rows)
        value = self.update()
        self.assertEqual(
            {k: value['fleet'][k] for k in ('basis', 'scope', 'state', 'baseline', 'now')},
            {'basis': 'update', 'scope': 'all', 'state': 'down', 'baseline': 2580, 'now': 2300},
        )
        self.assertIs(value['othersAffected'], True)

        def query(sql, args):
            with self.h.lock:
                return self.h.db.execute(sql, args).fetchall()

        self.assertEqual(network_health.fleet_now(query, [MODEL], self.now, UPDATE), value['fleet'])

    def test_other_macs_are_judged_from_b30_s_update_moment(self):
        """The version's first sign (a superseded row, as 0.9.15's on Oct 1) is B30's moment, so
        othersAffected reads the half hour before it, as B30 does; the screen still shows the
        newest change. A coordinator restart's readings stay out of that half hour."""
        self.g9_row(at=UPDATE, status='superseded')
        self.g9_row(at=UPDATE + 6 * M, status='recorded')
        self.now = UPDATE + H
        rows = []
        for k in range(1, 4):
            day = self.now - k * 86400
            capacity(rows, day - H, day + H, {GPT: 1828, MODEL: 472})
        capacity(rows, UPDATE - H, UPDATE, {GPT: 2055, MODEL: 525})
        capacity(rows, UPDATE, self.now + 1, {GPT: 1828, MODEL: 472})
        self.capacity(rows)
        value = self.update()
        self.assertEqual(value['at'], UPDATE + 6 * M)
        self.assertEqual((value['fleet']['basis'], value['fleet']['since']), ('update', UPDATE))
        self.assertIs(value['othersAffected'], True)
        spans = [(UPDATE - 20 * M, UPDATE - 20 * M + 15 * M)]
        self.collector.network_health = types.SimpleNamespace(restart_spans=lambda now: spans)
        self.assertEqual(self.update()['fleet']['basis'], 'days')  # too little left before it

    def test_the_restart_budget_s_record_without_the_release_guard(self):
        self.h.cache(
            gr.BUDGET_KEY,
            {'version': {'value': '0.9.12',
                         'change': {'at': UPDATE + 0.35, 'what': 'v0.9.12 replaced v0.9.11'}}},
        )  # fmt: skip
        self.capacity(sep_30_capacity(self.now))
        value = self.update()
        self.assertEqual(
            (value['version'], value['previous'], value['change'], value['source']),
            ('0.9.12', '0.9.11', 'update', 'restart budget'),
        )
        self.assertIs(value['othersAffected'], True)  # this Mac's model from daemon-state

    def test_old_or_superseded_changes_are_left_out(self):
        self.g9_row(at=self.now - gr.UPDATE_SHOWN - 60)
        self.assertIsNone(self.update())
        self.g9_row(at=UPDATE, status='superseded')
        self.assertIsNone(self.update())


class CollectorRouteTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        patcher = mock.patch.object(guardian_verdict, 'VM', FakeVm(0.5))  # no real vm_stat
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(guardian_ports, 'PortCheck', fake_ports)  # no real lsof
        patcher.start()
        self.addCleanup(patcher.stop)
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector

    def tearDown(self):
        super().tearDown()
        self.c.close()
        self.c.history.close()

    def test_route_serves_the_report_on_the_mac_and_the_phone(self):
        report = self.c.guardian_report
        self.assertIsNotNone(report)
        self.assertIn(report.peers.on_network, self.c.network.listeners)
        with self.read(self.local, '/api/guardian/report') as response:
            value = json.load(response)
        self.assertLessEqual({'facts', 'restarts', 'actions', 'peers', 'work'}, set(value))
        # The real G1 (Optimizer.guardian): its view in brief, on by default.
        brief = value['facts']['keepEarning']
        self.assertIs(brief['enabled'], True)
        self.assertIn(brief['scope'], gr.SCOPES)
        self.assertEqual(brief['explain'], guardian_modes.EXPLAIN)
        self.assertIn(value['bloomgauge']['manager'], (True, False))
        with self.read(self.phone, '/api/guardian/report', self.headers) as response:
            self.assertIn('facts', json.load(response))
        self.denied(self.phone, '/api/guardian/report')

    def test_route_is_absent_without_guardian(self):
        self.c.guardian_report = None
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.read(self.local, '/api/guardian/report')
        self.assertEqual(failure.exception.code, 404)


class PublicBuildTests(unittest.TestCase):
    def test_the_public_build_imports_without_guardian(self):
        native = pathlib.Path(__file__).resolve().parent
        script = (
            'import sys; sys.modules["guardian_report"] = None; import collector; '
            'assert collector.guardian_report is None; print("ok")'
        )
        result = subprocess.run(
            [sys.executable, '-B', '-c', script],
            cwd=native,
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(result.stdout.strip(), 'ok', result.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
