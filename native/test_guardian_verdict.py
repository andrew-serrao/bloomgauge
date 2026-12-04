"""Guardian G3: health from Darkbloom's own verdict (guardian_verdict.py).

Synthetic histories modelled on Andrew's Mac (a base row of 1,852 micro-USD at ~148 s into
every 5-minute cycle, ~20 readings a minute while awake): the Sep 29 lockout (base reward every
epoch, no paid job for hours), the Sep 26 drained night (a failed switch, then no base and no
jobs), and battery sleeps (no readings at all)."""

import itertools
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
from unittest.mock import Mock, patch

import guardian_verdict as gv
import test_remote
from decision_journal import DecisionJournal
from energy import Energy
from history import History
from optimizer_store import OptimizerStore
from provider_sessions import ProviderSessions

ACCOUNT, DEVICE, MODEL = 'acct', 'dev', 'gemma-4-26b-qat-4bit'
OFFSET = 148
T0 = 1_790_683_200  # a whole 5-minute epoch (Tue Sep 29 07:00 CDT)
H, M = 3600, 60


class Mac:
    """A synthetic history.sqlite3 for one Mac. The verdict reads it with SELECTs only."""

    def __init__(self, test, path=':memory:'):
        self.h = History(path)
        self.store = OptimizerStore(self.h)
        Energy(self.store)
        DecisionJournal(self.h)
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        ProviderSessions(self.h, self.tmp.name)
        self.sql(
            'CREATE TABLE IF NOT EXISTS network_incidents(start REAL,end REAL,scope TEXT,key TEXT,'
            'before REAL,during REAL,detail TEXT)'
        )
        self.sql('INSERT INTO opt_identity VALUES(?,?)', (DEVICE, 'p1'))
        self.ids = itertools.count(1)

    def sql(self, statement, args=()):
        with self.h.lock:
            self.h.db.execute(statement, args)
            self.h.db.commit()

    def many(self, statement, rows):
        with self.h.lock:
            self.h.db.executemany(statement, rows)
            self.h.db.commit()

    def covered(self, start, end):
        self.sql('INSERT OR REPLACE INTO opt_coverage VALUES(?,?,?)', (ACCOUNT, start, end))

    def awake(self, start, end, per_minute=20):
        self.many(
            'INSERT OR REPLACE INTO samples(at) VALUES(?)',
            [(m + s,) for m in range(int(start), int(end), 60) for s in range(per_minute)],
        )

    def base(self, start, end, offset=OFFSET, micro=1852):
        first = (int(start) - offset) // 300 * 300 + offset
        times = [t for t in range(first, int(end), 300) if start <= t < end]
        self.many(
            'INSERT INTO credits VALUES(?,?,?,?,?,?)',
            [(ACCOUNT, next(self.ids), t + 0.4, 'base_reward', micro, 0) for t in times],
        )
        return times

    def jobs(self, start, end, every=20, model=MODEL, provider='p1'):
        rows = [(ACCOUNT, next(self.ids), t + 0.7, model, 90, 40) for t in range(start, end, every)]
        self.many('INSERT INTO credits VALUES(?,?,?,?,?,?)', rows)
        self.many(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            [(r[0], r[1], provider, r[2], r[3], r[4], r[5]) for r in rows],
        )

    def power(self, start, end, source):
        self.many(
            'INSERT INTO energy_minutes VALUES(?,?,?,?,?,?,?,?)',
            [(ACCOUNT, DEVICE, m, 1, source, 60, 0.001, None) for m in range(start, end, 60)],
        )

    def ready(self, start, end, model=MODEL):
        self.many(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            [(ACCOUNT, DEVICE, m, model, 60, 0, 0, 0) for m in range(start, end, 60)],
        )

    def event(self, at, kind, detail='', model=MODEL):
        self.store.event(ACCOUNT, DEVICE, at, kind, model, detail)

    def decision(self, at, reason):
        self.sql(
            'INSERT INTO optimizer_decisions(account,device,at,updated,mode,phase,code,reason)'
            ' VALUES(?,?,?,?,?,?,?,?)',
            (ACCOUNT, DEVICE, at, at, 'observe', 'off', 'off', reason),
        )

    def session(self, start, end=None, reason=None):
        data = {'startedAt': start, 'endedAt': end, 'endReason': reason, 'models': [MODEL]}
        self.sql('INSERT INTO provider_sessions(scope,data) VALUES(?,?)', ('s', json.dumps(data)))

    def network(self, start, end, active=80.0, warm=400.0, model=MODEL):
        self.many(
            'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
            [(t, model, active, 0.0, warm, warm) for t in range(start, end, 30)],
        )

    def incident(self, start, end, scope='network', key=None):
        self.sql(
            'INSERT INTO network_incidents VALUES(?,?,?,?,?,?,?)',
            (start, end, scope, key, 1000, 400, 'test'),
        )

    def verdict(self, now, raw=None, sleeps=None, marker=None, watchdog=None, **context):
        return gv.GuardianVerdict(
            self.h,
            context=lambda at: {'account': ACCOUNT, 'device': DEVICE, 'raw': raw or {}, **context},
            sleeps=(lambda at, needed=True: sleeps),
            watchdog=lambda at: watchdog or [],
            marker=lambda: marker,
            clock=lambda: now,
        )


def daemon(now, started, loaded=True, outcome='serving', level='hardware'):
    """daemon-state.json as a running Darkbloom 0.9.11 writes it."""
    return {
        'written_at': now - 2,
        'started_at': started,
        'advertised_models': [MODEL],
        'current_model': MODEL,
        'warm_models': [MODEL] if loaded else [],
        'lifecycle': {'outcome': outcome, 'remaining': 0},
        'trust': {
            'status': 'online',
            'trust_level': level,
            'authorization': {'path': 'none', 'reason': 'app_attest_qualification_required'},
        },
    }


class PureTests(unittest.TestCase):
    def test_minute_states_follow_the_research_method(self):
        first = 1000
        # jobs in minutes 1000, 1004 (gap of 3: working) and 1010 (gap of 5: not)
        states = gv.minute_states(first, 14, [1000, 1004, 1010], [])
        self.assertEqual(''.join(states), 'WWWWWDDDDDWDDD')
        # a base row at t marks (t-300, t]; work wins over base
        t = (first + 7) * 60 + 20
        states = gv.minute_states(first, 14, [1010], [t])
        self.assertEqual(''.join(states), 'DDDRRRRRDDWDDD')
        # a job just before the window fills the gap into it
        self.assertEqual(''.join(gv.minute_states(first, 4, [998, 1001], [])), 'WWDD')

    def test_settlement_offset_wraps_and_follows_the_latest_phase(self):
        offset, spread = gv.settlement_offset([T0 + 298, T0 + 302, T0 + 601, T0 + 899])
        self.assertIn(offset, (298, 299, 0, 1, 2))
        self.assertLessEqual(spread, 3)
        self.assertEqual(gv.settlement_offset([T0 + 148]), (None, None))
        self.assertEqual(gv.last_settlement(T0 + 147, 148), T0 - 300 + 148)
        self.assertEqual(gv.last_settlement(T0 + 148, 148), T0 + 148)

    def test_missed_epochs_count_whole_epochs_after_the_anchor(self):
        anchor = T0 + 10  # the epoch that started at T0 began before the anchor
        first_row = T0 + 300 + 300 + OFFSET  # the epoch from T0+300 settles here
        self.assertEqual(gv.missed_epochs(anchor, first_row - 1, OFFSET), (0, T0 + 300))
        self.assertEqual(gv.missed_epochs(anchor, T0 + 600 + OFFSET, OFFSET), (1, T0 + 300))
        self.assertEqual(gv.missed_epochs(anchor, T0 + 900 + OFFSET, OFFSET)[0], 2)
        self.assertEqual(gv.missed_epochs(T0, T0 + 300 + OFFSET, OFFSET)[0], 1)

    def test_runs_merge_blips_split_at_sleep_and_stop_at_unknown(self):
        states = list('DDDRDDDDWWWWDDUDD')
        awake = [True] * 17
        self.assertEqual(
            gv.dark_runs(states, awake, 17), [(0, 8, True), (12, 14, True), (15, 17, True)]
        )
        awake = [True] * 3 + [False] * 5 + [True] * 9
        runs = gv.dark_runs(list('DDDDDDDD') + ['W'] * 9, awake, 17)
        self.assertEqual(runs, [(0, 3, True), (3, 8, False)])
        # a 1-minute wake inside a sleep joins the sleep
        self.assertEqual(gv.segments([False, False, True, False, False]), [[0, 5, False]])

    def test_pmset_and_watchdog_parsing(self):
        text = '\n'.join(
            [
                'PM ASL data store: /var/log/powermanagement',
                '2026-09-26 20:49:10 -0500 Sleep               \tEntering Sleep state due to '
                "'Clamshell Sleep':TCPKeepAlive=active Using AC (Charge:92%) 30 secs",
                '2026-09-26 21:05:00 -0500 Wake Requests       \t[process=dasd request=Sleep]',
                '2026-09-26 21:05:03 -0500 DarkWake            \tDarkWake from Deep Idle due to x',
                "2026-09-26 21:05:48 -0500 Sleep               \tEntering Sleep state due to "
                "'Maintenance Sleep':TCPKeepAlive=active Using Batt (Charge:91%) 45 secs",
                '2026-09-27 00:29:35 -0500 Wake                \tWake from Deep Idle [CDNVA] : due '
                'to lid Using BATT (Charge:88%)',
            ]
        )
        first, sleeps = gv.parse_pmset(text)
        self.assertEqual(len(sleeps), 1)
        start, end, reason = sleeps[0]
        self.assertEqual(reason, 'Clamshell Sleep')
        self.assertAlmostEqual((end - start) / 60, 220.4, places=1)
        self.assertEqual(first, start)  # the first timed line
        log = '\n'.join(
            [
                '[2026-09-22T23:51:19Z] watchdog: v0.9.8 passed 600s stabilization; promoted',
                'Warning: This Mac is running macOS 26.6.0.',
                '[2026-09-05T01:58:06Z] watchdog: provider down > 300s — restart issued',
                '[2026-09-09T22:10:53Z] watchdog: v0.9.1 failed start 1/3',
                '[2026-09-05T00:23:22Z] watchdog: provider recovered — cancelling pending '
                'restart',
            ]
        )
        kinds = [(kind, detail[:5]) for _, kind, detail in gv.parse_watchdog(log)]
        self.assertEqual(
            kinds, [('promoted', '0.9.8'), ('restart', 'provi'), ('failed-start', 'v0.9.')]
        )

    def test_chain_link_names_the_first_broken_link(self):
        now = T0
        raw = daemon(now, now - H)
        cases = [
            ({}, {}, 'provider_offline'),
            ({**raw, 'lifecycle': {'outcome': 'timedOut'}}, {}, 'drained'),
            ({**raw, 'trust': {'status': 'offline'}}, {}, 'coordinator_offline'),
            (daemon(now, now - H, level='self_signed'), {}, 'trust'),
            (daemon(now, now - H, loaded=False), {}, 'model_not_loaded'),
            ({**raw, 'system': {'memory_pressure': 0.85}}, {}, 'memory_pressure'),
            (raw, {'thermal': 'Critical'}, 'thermal'),
            (raw, {'thermal': 'Nominal'}, 'unknown'),
        ]
        for state, hardware, link in cases:
            self.assertEqual(gv.chain_link(state, hardware, now)[0], link)

    def test_memory_pressure_from_vm_stat_when_darkbloom_has_none(self):
        """Review B4: Darkbloom 0.9.11 writes no `system` block. BloomGauge reads the same
        metric from vm_stat; unread, the sentence says so instead of "every link holds"."""
        now = T0
        raw = daemon(now, now - H)
        self.assertNotIn('system', raw)
        link, sentence = gv.chain_link(raw, {'memoryPressure': 0.86}, now)
        self.assertEqual((link, sentence), (
            'memory_pressure', 'Memory pressure is 0.86; Darkbloom needs below 0.80.'))
        link, sentence = gv.chain_link(raw, {'memoryPressure': 0.52}, now)
        self.assertEqual(link, 'unknown')
        self.assertTrue(sentence.startswith('Every link BloomGauge can see holds'))
        link, sentence = gv.chain_link(raw, {}, now)
        self.assertEqual(link, 'unknown')
        self.assertTrue(sentence.startswith('BloomGauge can’t read this Mac’s memory pressure'))
        self.assertNotIn('Every link', sentence)
        # Darkbloom's own figure wins when it reports one.
        both = {**raw, 'system': {'memory_pressure': 0.3}}
        self.assertEqual(gv.chain_link(both, {'memoryPressure': 0.9}, now)[0], 'unknown')

    def test_vm_stat_reads_darkbloom_s_formula(self):
        text = (
            'Mach Virtual Memory Statistics: (page size of 16384 bytes)\n'
            'Pages free:                                   436893.\n'
            'Pages active:                                1048224.\n'
            'Pages inactive:                              1035397.\n'
            'Pages speculative:                             11578.\n'
            'Pages throttled:                                   0.\n'
            'Pages wired down:                             354073.\n'
            'Pages purgeable:                               16243.\n'
            '"Translation faults":                    11100989505.\n'
            'Pages occupied by compressor:                 197023.\n'
        )
        used = 1048224 + 354073 + 197023
        total = used + 1035397 + 11578 + (436893 + 11578)  # free_count = free + speculative
        self.assertAlmostEqual(gv.parse_vm_stat(text), used / total)
        self.assertIsNone(gv.parse_vm_stat('garbage'))
        self.assertIsNone(gv.parse_vm_stat(None))
        runs = []

        def runner(args, **kwargs):
            runs.append(args)
            self.assertEqual((args, kwargs.get('timeout')), (['/usr/bin/vm_stat'], 3))
            return types.SimpleNamespace(returncode=0, stdout=text)

        vm = gv.VmStat(runner=runner)
        self.assertAlmostEqual(vm(T0), used / total)
        self.assertAlmostEqual(vm(T0 + 30), used / total)
        self.assertEqual(len(runs), 1)  # at most once a minute
        failing = gv.VmStat(runner=Mock(side_effect=subprocess.TimeoutExpired('vm_stat', 3)))
        self.assertIsNone(failing(T0))
        collector = types.SimpleNamespace(account='', hardware={'thermal': 'Nominal'})
        with patch.object(gv, 'VM', lambda now: 0.9):
            context = gv.collector_context(collector, T0)
        self.assertEqual(context['hardware'], {'thermal': 'Nominal', 'memoryPressure': 0.9})


class VerdictTests(unittest.TestCase):
    def lockout(self):
        """Sep 29: steady work, a restart, then base reward every epoch and no paid job for 3 h
        while the model's network demand held."""
        now = T0 + 3 * H
        restart = now - 3 * H
        mac = Mac(self)
        mac.covered(now - 12 * H, now - 20)
        mac.awake(now - 12 * H, now)
        mac.power(now - 12 * H, now, 'AC Power')
        mac.jobs(now - 12 * H, restart - 10 * M)
        mac.base(now - 12 * H, now)
        mac.ready(now - 12 * H, restart - 60)
        mac.ready(restart + 60, now)
        mac.network(now - 4 * H, now)
        mac.event(restart - 60, 'switching', 'Restarting from gemma for a qualified switch')
        mac.event(restart + 70, 'switched', 'gemma is warm and ready.')
        mac.session(now - 12 * H, restart - 30, 'service_restarted')
        mac.session(restart)
        return mac, now, restart

    def test_sep29_lockout_is_base_only_with_demand_held(self):
        mac, now, restart = self.lockout()
        guardian = mac.verdict(now, raw=daemon(now, restart))
        health = guardian.health()
        verdict = health['verdict']
        self.assertEqual(verdict['code'], 'base_only')
        self.assertEqual(verdict['since'], restart)
        self.assertGreaterEqual(verdict['minutes'], 175)
        self.assertIn('demand_held', verdict['reasons'])
        self.assertTrue(verdict['demand']['present'] and verdict['demand']['held'])
        self.assertEqual(verdict['confidence'], 'high')
        signal = guardian.stall_signal()
        self.assertTrue(signal['basePaid'] and signal['demandHeld'])
        self.assertEqual(signal['model'], MODEL)
        self.assertGreaterEqual(signal['silenceSeconds'], 175 * 60)
        # Darkbloom counted every awake minute eligible: the SLI is 100%, all of it ready.
        day = health['windows']['24h']
        self.assertEqual(health['sli24h'], 1.0)
        self.assertGreater(day['readyIdle'], 170)
        self.assertEqual(day['dark'], 0)
        self.assertEqual(health['darkRuns'], [])
        self.assertEqual(health['settlementOffsetSec'], OFFSET)
        self.assertEqual(health['settlement']['nextAt'] % 300, OFFSET)
        json.dumps(health, allow_nan=False)

    def test_base_only_without_demand_says_demand_fell(self):
        mac, now, restart = self.lockout()
        mac.sql('DELETE FROM opt_network WHERE at>=?', (now - 20 * M,))
        mac.network(now - 20 * M, now, active=2.0)
        verdict = mac.verdict(now, raw=daemon(now, restart)).current()
        self.assertEqual(verdict['code'], 'base_only')
        self.assertIn('demand_fell', verdict['reasons'])
        self.assertEqual(verdict['confidence'], 'medium')

    def test_earning_while_jobs_flow(self):
        now = T0 + 2 * H
        mac = Mac(self)
        mac.covered(now - 86400, now - 20)
        mac.awake(now - 3 * H, now)
        mac.jobs(now - 3 * H, now - 25)
        mac.base(now - 3 * H, now)
        verdict = mac.verdict(now, raw=daemon(now, now - 5 * H)).current()
        self.assertEqual(verdict['code'], 'earning')
        self.assertLessEqual(verdict['since'], now - 170 * M)

    def test_new_session_is_not_earning_on_the_old_one(self):
        mac, now, restart = self.lockout()
        now = restart + 5 * M  # five minutes after the restart; jobs stopped 10 min before it
        verdict = mac.verdict(now, raw=daemon(now, restart)).current()
        self.assertEqual(verdict['code'], 'unknown')
        self.assertEqual(verdict['reasons'], ['waiting'])

    def drained(self):
        """Sep 26: a switch fails at 01:09 and leaves Darkbloom drained; base continues until
        the idle unload an hour later, then nothing until a person steps in."""
        now = T0 + 10 * H
        stopped = now - 9 * H
        base_end = now - 8 * H
        mac = Mac(self)
        mac.covered(now - 12 * H, now - 20)
        mac.awake(now - 12 * H, now)
        mac.jobs(now - 12 * H, stopped)
        mac.base(now - 12 * H, base_end)
        mac.ready(now - 12 * H, stopped)
        mac.event(stopped + 3 * M, 'switching', 'Restarting from gpt-oss for a qualified switch')
        mac.event(stopped + 5 * M, 'failed', "Darkbloom's start command timed out.")
        raw = daemon(now, stopped - H, outcome='drained')
        return mac, now, raw, base_end

    def test_drained_night_is_not_eligible_and_names_the_link(self):
        mac, now, raw, base_end = self.drained()
        health = mac.verdict(now, raw=raw).health()
        verdict = health['verdict']
        self.assertEqual(verdict['code'], 'not_eligible')
        self.assertEqual(verdict['link'], 'drained')
        self.assertGreaterEqual(verdict['missedEpochs'], 90)
        self.assertLessEqual(abs(verdict['since'] - base_end), 300)
        run = health['darkRuns'][0]
        self.assertEqual(run['cause'], 'bloomgauge')
        self.assertEqual(run['confidence'], 'medium')
        self.assertIn('nothing brought Darkbloom back', run['detail'])
        self.assertTrue(run['ongoing'])
        self.assertLess(health['sli24h'], 0.4)
        self.assertGreater(health['causesMinutes']['bloomgauge'], 460)

    def test_outage_holds_back_not_eligible(self):
        mac, now, raw, _ = self.drained()
        verdict = mac.verdict(now, raw=raw, outage={'scope': 'network'}).current()
        self.assertEqual(verdict['code'], 'unknown')
        self.assertEqual(verdict['reasons'], ['network_outage'])
        self.assertEqual(verdict['link'], 'drained')

    def test_two_missed_epochs_after_a_reload_are_not_eligible(self):
        now = T0 + 2 * H
        mac = Mac(self)
        mac.covered(now - 3 * H, now + 6 * M - 20)
        mac.awake(now - 3 * H, now + 6 * M)
        mac.base(now - 3 * H, now - 40 * M)
        mac.ready(now - 3 * H, now + 6 * M)
        raw = daemon(now, now - 5 * H)
        # the last base row was 40 min ago, but a reload 12 minutes ago restarts the count
        mac.event(now - 12 * M, 'recovered', 'Watchdog restored gemma')
        verdict = mac.verdict(now, raw=raw).current()
        self.assertEqual(verdict['code'], 'unknown')
        self.assertLessEqual(verdict['missedEpochs'], 1)
        later = now + 6 * M
        verdict = mac.verdict(later, raw=daemon(later, now - 5 * H)).current()
        self.assertEqual((verdict['code'], verdict['link']), ('not_eligible', 'unknown'))
        self.assertEqual((verdict['missedEpochs'], verdict['confidence']), (2, 'medium'))
        # The Sep 29 trust state (self_signed, no authorization) is the broken link it names.
        raw = daemon(later, now - 5 * H, level='self_signed')
        verdict = mac.verdict(later, raw=raw).current()
        self.assertEqual((verdict['link'], verdict['confidence']), ('trust', 'high'))
        self.assertIn('app_attest_qualification_required', verdict['linkDetail'])

    def battery(self):
        now = T0 + 8 * H
        slept, woke = now - 7 * H, now - H
        mac = Mac(self)
        mac.covered(now - 12 * H, now - 20)
        mac.awake(now - 12 * H, slept)
        mac.awake(woke, now)
        mac.power(slept - 3 * H, slept, 'Battery Power')
        mac.power(woke, now, 'AC Power')
        mac.jobs(now - 12 * H, slept)
        mac.jobs(woke + 2 * M, now)
        mac.base(now - 12 * H, slept)
        mac.base(woke + 5 * M, now)
        return mac, now, slept, woke

    def test_battery_sleep_is_not_wanted_and_is_blamed_on_sleep(self):
        mac, now, slept, woke = self.battery()
        sleeps = (now - 5 * 86400, [(slept - 30, woke + 20, 'Low Power Sleep')])
        health = mac.verdict(now, raw=daemon(now, now - 13 * H), sleeps=sleeps).health()
        run = health['darkRuns'][0]
        self.assertEqual(run['cause'], 'sleep')
        self.assertEqual(run['confidence'], 'high')
        self.assertIn('battery ran flat', run['detail'])
        self.assertTrue(run['asleep'])
        day = health['windows']['24h']
        self.assertGreaterEqual(day['asleep'], 6 * 60 - 5)
        self.assertGreaterEqual(day['unknown'] + day['asleep'], 18 * 60 - 5)
        self.assertGreater(health['sli24h'], 0.98)
        self.assertGreaterEqual(day['onBattery']['wanted'], 170)
        self.assertEqual(health['verdict']['code'], 'earning')
        self.assertTrue(health['ledger']['sleepLog'])

    def test_sleep_without_the_sleep_log_uses_battery_evidence(self):
        mac, now, slept, woke = self.battery()
        run = mac.verdict(now, raw=daemon(now, now - 13 * H)).health()['darkRuns'][0]
        self.assertEqual((run['cause'], run['confidence']), ('sleep', 'medium'))

    def test_darkwakes_inside_a_closed_lid_sleep_stay_asleep(self):
        now = T0 + 6 * H
        mac = Mac(self)
        mac.covered(now - 8 * H, now - 20)
        mac.awake(now - 8 * H, now - 4 * H)
        for k in range(8):  # maintenance wakes: ~45 s of readings every 15 minutes
            mac.awake(now - 4 * H + k * 15 * M, now - 4 * H + k * 15 * M + 60, per_minute=45)
        mac.awake(now - 2 * H, now)
        mac.base(now - 8 * H, now - 4 * H)
        mac.base(now - 2 * H + 5 * M, now)
        sleeps = (now - 86400, [(now - 4 * H, now - 2 * H, 'Clamshell Sleep')])
        health = mac.verdict(now, raw=daemon(now, now - 9 * H), sleeps=sleeps).health()
        long_runs = [r for r in health['darkRuns'] if r['minutes'] >= 60]
        self.assertEqual(len(long_runs), 1)
        self.assertIn('lid was closed', long_runs[0]['detail'])

    def test_user_stop_is_paused_not_dark(self):
        now = T0 + 4 * H
        stop = now - 2 * H
        mac = Mac(self)
        mac.covered(now - 86400, now - 20)
        mac.awake(now - 6 * H, now)
        mac.jobs(now - 6 * H, stop)
        mac.base(now - 6 * H, stop)
        mac.session(now - 6 * H, stop + 10, 'service_stopped')
        mac.decision(stop + 15, 'Darkbloom stopped. Automatic switching is paused.')
        health = mac.verdict(now, raw={'written_at': stop}).health()
        self.assertEqual(health['verdict']['code'], 'paused')
        self.assertEqual(health['verdict']['confidence'], 'high')
        day = health['windows']['24h']
        self.assertGreaterEqual(day['paused'], 110)
        self.assertEqual(day['dark'], 0)
        self.assertEqual(health['sli24h'], 1.0)
        self.assertEqual(health['darkRuns'][0]['cause'], 'user')
        # Started again an hour later: the pause ends there, the rest is wanted time.
        mac.session(stop + H)
        mac.jobs(stop + H + 2 * M, now)
        mac.base(stop + H + 5 * M, now)
        again = mac.verdict(now, raw=daemon(now, stop + H)).health()
        self.assertEqual(again['verdict']['code'], 'earning')
        self.assertLessEqual(again['windows']['24h']['paused'], 62)

    def test_journal_note_after_the_next_session_started_does_not_pause_forever(self):
        now = T0 + 6 * H
        mac = Mac(self)
        mac.covered(now - 86400, now - 20)
        mac.awake(now - 7 * H, now)
        mac.session(now - 5 * H)  # the restart began seconds before the journal noted the stop
        mac.decision(now - 5 * H + 20, 'Darkbloom stopped. Automatic switching is paused.')
        mac.jobs(now - 5 * H + 2 * M, now)
        mac.base(now - 7 * H, now)
        day = mac.verdict(now, raw=daemon(now, now - 5 * H)).health()['windows']['24h']
        self.assertLessEqual(day['paused'], 3)

    def test_a_stop_outside_bloomgauge_is_paused_unless_bloomgauge_was_switching(self):
        now = T0 + 3 * H
        mac = Mac(self)
        mac.covered(now - 86400, now - 20)
        mac.awake(now - 5 * H, now)
        mac.jobs(now - 5 * H, now - 30 * M)
        mac.base(now - 5 * H, now - 30 * M)
        marker = {'state': 'clean', 'exit_cause': 'lifecycle_command', 'exited_at': now - 30 * M}
        verdict = mac.verdict(now, raw={'written_at': now - 30 * M}, marker=marker).current()
        self.assertEqual(verdict['code'], 'paused')
        self.assertEqual(verdict['since'], now - 30 * M)
        mac.event(now - 31 * M, 'switching', 'Restarting from gemma for a qualified switch')
        verdict = mac.verdict(now, raw={'written_at': now - 30 * M}, marker=marker).current()
        self.assertEqual((verdict['code'], verdict['reasons']), ('offline', ['provider_offline']))
        self.assertEqual(verdict['since'], now - 30 * M)

    def test_a_failed_relaunch_is_no_stop_only_a_disabled_agent_is(self):
        """WP4 W1: a `darkbloom restart` exits as a lifecycle command too. Its relaunch failed
        and left the launch agent enabled: offline (a fault), not your stop. Disabled (Darkbloom's
        Pause, `darkbloom stop`): paused. launchctl unknown: the marker alone, as before."""
        now = T0 + 3 * H
        mac = Mac(self)
        mac.covered(now - 86400, now - 20)
        mac.awake(now - 5 * H, now)
        mac.jobs(now - 5 * H, now - 30 * M)
        mac.base(now - 5 * H, now - 30 * M)
        marker = {'state': 'clean', 'exit_cause': 'lifecycle_command', 'exited_at': now - 30 * M}
        raw = {'written_at': now - 30 * M}
        failed = mac.verdict(now, raw=raw, marker=marker, disabled=False).health()
        self.assertEqual(
            (failed['verdict']['code'], failed['verdict']['reasons']),
            ('offline', ['provider_offline']),
        )
        self.assertEqual(failed['windows']['24h']['paused'], 0)
        self.assertGreaterEqual(failed['windows']['24h']['dark'], 25)
        stopped = mac.verdict(now, raw=raw, marker=marker, disabled=True).current()
        self.assertEqual((stopped['code'], stopped['reasons']), ('paused', ['user_stopped']))
        self.assertEqual(stopped['since'], now - 30 * M)
        for unknown in ({'disabled': None}, {}):
            verdict = mac.verdict(now, raw=raw, marker=marker, **unknown).current()
            self.assertEqual((verdict['code'], verdict['reasons']), ('paused', ['user_stopped']))

    def test_causes_update_network_switch_and_idle_unload(self):
        now = T0 + 12 * H
        mac = Mac(self)
        mac.covered(now - 12 * H, now - 20)
        mac.awake(now - 12 * H, now)
        dark = [  # (start, end) of four dark spells, work and base around them
            (now - 11 * H, now - 11 * H + 12 * M),
            (now - 9 * H, now - 9 * H + 30 * M),
            (now - 7 * H, now - 7 * H + 24 * M),
            (now - 4 * H, now - 4 * H + 40 * M),
        ]
        edges = [now - 12 * H] + [t for spell in dark for t in spell] + [now]
        for k in range(0, len(edges), 2):
            start, end = edges[k], edges[k + 1]
            mac.base(start, end)
            if k != 6:  # an hour and more without jobs before the idle unload
                mac.jobs(start, end)
            else:
                mac.jobs(start, end - 70 * M)
        watchdog = [(dark[0][0] + 19 * M, 'promoted', '0.9.8')]
        mac.incident(dark[1][0] - 60, dark[1][1] + 60)
        mac.event(dark[2][0] + 2 * M, 'switching', 'Restarting from gemma for a qualified switch')
        mac.event(dark[2][0] + 3 * M, 'switched', 'gpt-oss is warm and ready.')
        health = mac.verdict(now, raw=daemon(now, now - 2 * H), watchdog=watchdog).health()
        causes = {
            r['start']: (r['cause'], r['confidence'], r['detail']) for r in health['darkRuns']
        }

        def cause(spell):
            key = min(causes, key=lambda s: abs(s - spell[0]))
            self.assertLessEqual(abs(key - spell[0]), 5 * M)
            return causes[key]

        self.assertEqual(cause(dark[0])[:2], ('darkbloom-update', 'medium'))
        self.assertEqual(cause(dark[1])[:2], ('network', 'high'))
        self.assertEqual(cause(dark[2])[:2], ('bloomgauge', 'high'))
        self.assertIn('after it was loaded', cause(dark[2])[2])
        self.assertEqual(cause(dark[3])[:2], ('idle-unload', 'medium'))
        self.assertEqual(
            set(health['causesMinutes']),
            {'darkbloom-update', 'network', 'bloomgauge', 'idle-unload'},
        )

    def test_triggers_are_what_happened_at_the_start_not_the_repairs(self):
        now = T0 + 8 * H
        mac = Mac(self)
        mac.covered(now - 8 * H, now - 20)
        mac.awake(now - 8 * H, now - 5 * H)
        mac.awake(now - 4 * H, now)  # asleep for an hour, then dark for 20 min after waking
        spells = [(now - 7 * H, now - 7 * H + 20 * M), (now - 4 * H, now - 4 * H + 20 * M)]
        spells.append((now - 2 * H, now - 2 * H + 40 * M))  # an idle unload, then a reload
        edges = [now - 8 * H, spells[0][0], spells[0][1], now - 5 * H]
        edges += [spells[1][1], spells[2][0], spells[2][1], now]
        for k in range(0, len(edges), 2):
            mac.base(edges[k], edges[k + 1])
            mac.jobs(edges[k], edges[k + 1] - (65 * M if k == 4 else 0))
        mac.event(spells[0][0] + 60, 'manual-requested', 'Manual selection from phone.')
        mac.event(spells[2][0] + 15 * M, 'manager', 'Loading gemma through the local endpoint.')
        mac.event(spells[2][0] + 20 * M, 'manual-requested', 'Manual selection from Mac.')
        health = mac.verdict(now, raw=daemon(now, now - 9 * H)).health()
        runs = {r['start']: r for r in health['darkRuns'] if not r['asleep']}
        pick, woke, unload = (runs[min(runs, key=lambda s: abs(s - x[0]))] for x in spells)
        self.assertEqual((pick['cause'], pick['confidence']), ('user', 'high'))
        self.assertEqual((woke['cause'], woke['confidence']), ('sleep', 'medium'))
        self.assertIn('after the Mac woke', woke['detail'])
        self.assertEqual(unload['cause'], 'idle-unload')
        self.assertTrue(any('During it, BloomGauge reloaded' in a for a in unload['alsoSeen']))
        self.assertTrue(any('During it, you picked' in a for a in unload['alsoSeen']))

    def test_uncovered_minutes_are_unknown_not_dark(self):
        now = T0 + 6 * H
        mac = Mac(self)
        mac.covered(now - 6 * H, now - 3 * H)
        mac.covered(now - 2 * H, now - 20)
        mac.awake(now - 6 * H, now)
        mac.jobs(now - 6 * H, now - 3 * H)
        mac.jobs(now - 2 * H, now)
        mac.base(now - 6 * H, now - 3 * H)
        mac.base(now - 2 * H, now)
        health = mac.verdict(now, raw=daemon(now, now - 7 * H)).health()
        day = health['windows']['24h']
        self.assertGreaterEqual(day['unknown'], 55)
        self.assertLessEqual(day['dark'], 2)
        self.assertEqual([r for r in health['darkRuns'] if r['minutes'] > 5], [])

    def test_incremental_refresh_matches_a_full_read(self):
        mac, now, restart = self.lockout()
        guardian = mac.verdict(now, raw=daemon(now, restart))
        guardian.health(now)
        later = now + 30 * M
        mac.awake(now, later)
        mac.base(now, later - 12 * M)
        mac.jobs(now + 5 * M, now + 15 * M)
        guardian.clock = lambda: later
        raw = daemon(later, restart)
        guardian.context = lambda at: {'account': ACCOUNT, 'device': DEVICE, 'raw': raw}
        step = guardian.health(later)
        fresh = mac.verdict(later, raw=daemon(later, restart)).health(later)
        keys = ('sli24h', 'sli7d', 'windows', 'darkRuns', 'causesMinutes', 'settlementOffsetSec')
        for key in keys:
            self.assertEqual(step[key], fresh[key], key)
        self.assertEqual(step['verdict']['code'], fresh['verdict']['code'])
        self.assertLess(step['ledger']['refreshMs'], 2000)

    def test_results_are_cached_for_a_minute_and_the_stall_signal_goes_stale(self):
        mac, now, restart = self.lockout()
        calls = []
        guardian = mac.verdict(now, raw=daemon(now, restart))
        context = guardian.context
        guardian.context = lambda at: calls.append(at) or context(at)
        self.assertIs(guardian.health(now), guardian.health(now + 30))
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(guardian.stall_signal(now + 120))
        self.assertIsNone(guardian.stall_signal(now + 200))
        self.assertIsNot(guardian.health(now + 61), guardian.health(now))

    def test_a_mac_without_base_rewards_has_no_sli_or_dark_runs(self):
        now = T0 + 3 * H
        mac = Mac(self)
        mac.covered(now - 86400, now - 20)
        mac.awake(now - 4 * H, now)
        mac.jobs(now - 4 * H, now - 2 * H)
        health = mac.verdict(now, raw=daemon(now, now - 5 * H)).health()
        self.assertIsNone(health['sli24h'])
        self.assertEqual(health['darkRuns'], [])
        self.assertFalse(health['ledger']['baseReward'])
        self.assertEqual(health['verdict']['reasons'], ['no_base_reward'])

    def test_another_macs_jobs_on_the_account_do_not_count(self):
        """Review B2: another Mac on the account earns jobs and base rewards. Base rows carry no
        device, so they can't make this Mac look eligible: with every link this Mac can see
        holding and no paid job, the verdict is unknown (not base_only), the stall ladder's
        verdict trigger stays unarmed, and R minutes come from this Mac's own readiness."""
        mac, now, restart = self.lockout()
        mac.jobs(now - 2 * H, now, provider='p2')  # another Mac keeps earning
        guardian = mac.verdict(now, raw=daemon(now, restart))
        health = guardian.health()
        self.assertTrue(health['ledger']['accountShared'])
        self.assertEqual(health['ledger']['eligibility'], 'local')
        verdict = health['verdict']
        self.assertEqual(verdict['code'], 'unknown')
        self.assertEqual(verdict['reasons'], ['account_shared', 'no_paid_jobs'])
        self.assertIn('Other Macs on this account', verdict['detail'])
        signal = guardian.stall_signal(now)
        self.assertEqual((signal['basePaid'], signal['accountShared']), (False, True))
        # Its own ready minutes count: the SLI stays high while it was ready.
        self.assertGreater(health['sli24h'], 0.95)

    def test_on_a_shared_account_the_detail_says_what_its_own_checks_found(self):
        """Review B4 on a shared account: "its own checks all pass" only when the memory
        pressure was read and is below 0.80; unread, it says so; high, it names it (the Mac
        is still verified ready, so it stays unknown, never not_eligible from pressure alone)."""
        mac, now, restart = self.lockout()
        mac.jobs(now - 2 * H, now, provider='p2')
        cases = (
            ({}, 'its other checks pass, but it can’t read this Mac’s memory pressure.'),
            ({'memoryPressure': 0.52}, 'its own checks all pass.'),
            (
                {'memoryPressure': 0.91},
                'its own checks say: Memory pressure is 0.91; Darkbloom needs below 0.80.',
            ),
        )
        for hardware, ending in cases:
            verdict = mac.verdict(now, raw=daemon(now, restart), hardware=hardware).current()
            self.assertEqual(verdict['code'], 'unknown', hardware)
            self.assertTrue(verdict['detail'].endswith(ending), verdict['detail'])

    def test_on_a_shared_account_another_mac_s_base_reward_never_proves_this_one_eligible(self):
        """Review B2's probe: this Mac worked until 65 min ago and its model was unloaded 60 min
        ago; a second Mac keeps working and earning base rewards. This Mac is not_eligible
        (model not loaded) by its own records, and its dark hour counts as dark."""
        now = T0 + 6 * H
        mac = Mac(self)
        mac.covered(now - 12 * H, now - 20)
        mac.awake(now - 12 * H, now)
        mac.jobs(now - 12 * H, now - 65 * M)  # this Mac (p1)
        mac.jobs(now - 12 * H, now, provider='p2')  # the other Mac
        mac.base(now - 12 * H, now)
        mac.ready(now - 12 * H, now - 60 * M)
        mac.network(now - 4 * H, now)
        verdict_of = mac.verdict(now, raw=daemon(now, now - 10 * H, loaded=False))
        health = verdict_of.health()
        verdict = health['verdict']
        self.assertTrue(health['ledger']['accountShared'])
        self.assertEqual((verdict['code'], verdict['link']), ('not_eligible', 'model_not_loaded'))
        self.assertLessEqual(abs(verdict['since'] - (now - 60 * M)), 60)
        self.assertFalse(verdict_of.stall_signal(now)['basePaid'])
        self.assertLess(health['sli24h'], 0.97)
        self.assertGreaterEqual(health['windows']['24h']['dark'], 55)

    def test_two_missed_epochs_after_the_last_base_row_are_not_eligible(self):
        """Review B5: the epoch right after a paid row counts, so the second real miss is
        detected (about 11.5 min after the last row), not the third (16.5 min)."""
        last_row = T0 + OFFSET + 0.4  # pays the epoch [T0 - 300, T0)
        self.assertEqual(gv.paid_epoch_end(last_row, OFFSET), T0)
        self.assertEqual(gv.missed_epochs(T0, T0 + 300 + OFFSET, OFFSET)[0], 1)
        self.assertEqual(gv.missed_epochs(T0, T0 + 600 + OFFSET, OFFSET)[0], 2)
        now = T0 + 600 + OFFSET + gv.SETTLE_LAG_SECONDS  # the second missed row is overdue
        mac = Mac(self)
        mac.covered(now - 3 * H, now - 20)
        mac.awake(now - 3 * H, now)
        mac.base(now - 3 * H, T0 + OFFSET + 1)
        mac.ready(now - 3 * H, now)
        verdict = mac.verdict(now, raw=daemon(now, now - 5 * H)).current()
        self.assertEqual((verdict['code'], verdict['missedEpochs']), ('not_eligible', 2))
        verdict = mac.verdict(now - 300, raw=daemon(now - 300, now - 5 * H)).current()
        self.assertEqual(verdict['missedEpochs'], 1)

    def test_stale_readings_and_earnings(self):
        mac, now, restart = self.lockout()
        verdict = mac.verdict(now + 5 * M, raw=daemon(now + 5 * M, restart)).current()
        self.assertEqual(verdict['code'], 'asleep')  # no reading for five minutes
        mac.awake(now, now + 5 * M)
        verdict = mac.verdict(now + 5 * M, raw=daemon(now + 5 * M, restart)).current()
        self.assertEqual((verdict['code'], verdict['reasons']), ('unknown', ['credits_stale']))

    def test_a_stopped_provider_nobody_stopped_is_offline(self):
        mac, now, restart = self.lockout()
        verdict = mac.verdict(now, raw=daemon(now, restart), busy=True).current()
        self.assertEqual((verdict['code'], verdict['reasons']), ('unknown', ['switching']))
        verdict = mac.verdict(now, raw={'written_at': now - 600}).current()
        self.assertEqual((verdict['code'], verdict['reasons']), ('offline', ['provider_offline']))
        self.assertEqual((verdict['link'], verdict['since']), ('provider_offline', now - 600))
        self.assertEqual(verdict['confidence'], 'high')
        self.assertEqual(verdict['minutes'], 10)
        # BloomGauge's own switch in flight, or Darkbloom updating itself: not actionable.
        verdict = mac.verdict(now, raw={'written_at': now - 600}, busy=True).current()
        self.assertEqual((verdict['code'], verdict['reasons']), ('unknown', ['switching']))
        marker = {'state': 'clean', 'exit_cause': 'update', 'exited_at': now - 5 * M}
        verdict = mac.verdict(now, raw={'written_at': now - 5 * M}, marker=marker).current()
        self.assertEqual((verdict['code'], verdict['reasons']), ('unknown', ['darkbloom_updating']))
        marker['exited_at'] = now - 40 * M  # an update that never came back is offline
        verdict = mac.verdict(now, raw={'written_at': now - 40 * M}, marker=marker).current()
        self.assertEqual(verdict['code'], 'offline')

    def test_guardian_stop_events_are_paused_minutes(self):
        now = T0 + 5 * H
        stop, resume = now - 3 * H, now - H
        mac = Mac(self)
        mac.covered(now - 6 * H, now - 20)
        mac.awake(now - 6 * H, now)
        mac.jobs(now - 6 * H, stop)
        mac.base(now - 6 * H, stop)
        mac.event(stop + 20, 'user-stop', 'You paused Darkbloom.')
        health = mac.verdict(now, raw={'written_at': stop}).health()
        verdict = health['verdict']
        self.assertEqual((verdict['code'], verdict['reasons']), ('paused', ['user_stopped']))
        self.assertGreaterEqual(health['windows']['24h']['paused'], 175)
        self.assertEqual(health['windows']['24h']['dark'], 0)
        self.assertEqual(health['darkRuns'][0]['cause'], 'user')
        # 'user-resume' ends the pause even before Darkbloom is paid again.
        mac.event(resume, 'user-resume', 'You resumed Darkbloom.')
        mac.base(resume + 20 * M, now)
        day = mac.verdict(now, raw=daemon(now, resume + M)).health()['windows']['24h']
        self.assertLessEqual(abs(day['paused'] - 120), 2)
        self.assertGreaterEqual(day['dark'], 15)  # after the resume, dark minutes are wanted

    def test_g1_scope_stopped_is_paused(self):
        mac, now, restart = self.lockout()
        verdict = mac.verdict(now, raw=daemon(now, restart), scope='stopped').current()
        self.assertEqual(verdict['code'], 'paused')
        self.assertEqual(verdict['reasons'], ['guardian_scope_stopped'])
        verdict = mac.verdict(now, raw=daemon(now, restart), scope='keep-running').current()
        self.assertEqual(verdict['code'], 'base_only')

    def test_a_pause_on_purpose_is_paused_with_its_own_reason(self):
        mac, now, restart = self.lockout()
        for by, reason in (
            ('battery', 'guardian_paused_battery'),
            ('user', 'guardian_paused_user'),
            ('addon', 'guardian_paused_addon'),
        ):
            with self.subTest(by=by):
                verdict = mac.verdict(
                    now, raw=daemon(now, restart), scope='stopped', paused={'by': by}
                ).current()
                self.assertEqual((verdict['code'], verdict['reasons']), ('paused', [reason]))
                self.assertIn('Darkbloom', verdict['detail'])
        # The pause's own sentence, when G1 has one.
        verdict = mac.verdict(
            now,
            raw=daemon(now, restart),
            scope='stopped',
            paused={'by': 'battery', 'reason': 'Paused on battery since 3:13 PM.'},
        ).current()
        self.assertEqual(verdict['detail'], 'Paused on battery since 3:13 PM.')
        # Anything else behind a stopped scope is your own Stop or Darkbloom's schedule.
        for paused in (None, {}, {'by': 'phone'}, 'battery'):
            with self.subTest(paused=paused):
                verdict = mac.verdict(
                    now, raw=daemon(now, restart), scope='stopped', paused=paused
                ).current()
                self.assertEqual(verdict['reasons'], ['guardian_scope_stopped'])
        # Without the stopped scope a pause entry changes nothing.
        verdict = mac.verdict(
            now, raw=daemon(now, restart), scope='keep-running', paused={'by': 'battery'}
        ).current()
        self.assertEqual(verdict['code'], 'base_only')

    def test_g1_pause_is_read_with_the_scope(self):
        decision = {
            'scope': 'stopped',
            'paused': {'by': 'battery', 'reason': 'Paused on battery.', 'how': 'hold'},
        }
        self.assertEqual(
            gv.pause_of(decision), {'by': 'battery', 'reason': 'Paused on battery.'}
        )
        self.assertEqual(gv.scope_of(decision), 'stopped')
        for value in (None, 'stopped', {}, {'paused': None}, {'paused': {'by': 'phone'}}):
            with self.subTest(value=value):
                self.assertIsNone(gv.pause_of(value))
        self.assertEqual(
            gv.pause_of({'paused': {'by': 'addon', 'reason': 5}}), {'by': 'addon', 'reason': None}
        )
        reader = types.SimpleNamespace(scope=lambda settings: decision)
        with patch.dict(sys.modules, {'guardian_modes': reader}):
            self.assertEqual(gv.guardian_scope({}), 'stopped')
            self.assertEqual(gv.pause_of(gv.scope_value({}))['by'], 'battery')

    def test_the_database_is_only_read(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(pathlib.Path(folder) / 'history.sqlite3')
            mac = Mac(self, path)
            now = T0 + H
            mac.covered(now - 86400, now - 20)
            mac.awake(now - 2 * H, now)
            mac.jobs(now - 2 * H, now - 30 * M)
            mac.base(now - 2 * H, now)
            mac.h.close()

            class ReadOnly:
                db = sqlite3.connect('file:%s?mode=ro' % path, uri=True, check_same_thread=False)
                lock = threading.RLock()

            guardian = gv.GuardianVerdict(
                ReadOnly,
                context=lambda at: {
                    'account': ACCOUNT,
                    'device': DEVICE,
                    'raw': daemon(now, now - 3 * H),
                },
                clock=lambda: now,
            )
            health = guardian.health()
            self.assertEqual(health['verdict']['code'], 'base_only')
            ReadOnly.db.close()


class LostBaseCountTests(unittest.TestCase):
    """B23's count (unpaid_ready_epochs, stall_signal baseMissedEpochs), Sep 30: the last base
    row paid [T0 - 300, T0); Darkbloom's own restart at T0 + 120 began a session its coordinator
    had lost, ready again from T0 + 180 with no base after it. Three epochs are counted when the
    third (T0 + 600 to T0 + 900) is visible, not three after the verdict first said not eligible."""

    def night(self, unloaded=None):
        mac = Mac(self)
        start = T0 - 3 * H
        mac.covered(start, T0 + 2 * H)
        mac.awake(start, T0 + 2 * H)
        mac.base(start, T0 + OFFSET + 1)  # the last row pays [T0 - 300, T0)
        mac.ready(start, T0 + 120)
        ready = [(T0 + 180, T0 + 2 * H)]
        if unloaded:
            ready = [(T0 + 180, unloaded[0]), (unloaded[1], T0 + 2 * H)]
        for a, b in ready:
            mac.ready(a, b)
        mac.session(start, T0 + 118, 'service_stopped')
        mac.session(T0 + 120)
        return mac

    def test_the_count_starts_at_the_last_base_row_not_the_session_start(self):
        self.assertEqual(gv.paid_epoch_end(T0 + OFFSET + 0.4, OFFSET), T0)
        mac = self.night()
        third = T0 + 900 + OFFSET + gv.SETTLE_LAG_SECONDS  # the third epoch's row is overdue
        guardian = mac.verdict(third, raw=daemon(third, T0 + 120))
        verdict = guardian.current()
        self.assertEqual((verdict['code'], verdict['missedEpochs']), ('not_eligible', 2))
        self.assertEqual((verdict['baseMissedEpochs'], verdict['baseSince']), (3, T0))
        signal = guardian.stall_signal(third)
        self.assertEqual(
            {k: signal[k] for k in ('baseMissedEpochs', 'baseSince', 'lastBaseAt', 'providerOnline')},
            {'baseMissedEpochs': 3, 'baseSince': T0, 'lastBaseAt': T0 + OFFSET + 0.4,
             'providerOnline': True},
        )  # fmt: skip
        self.assertEqual(signal['reasons'], ['epochs_missed'])
        verdict = mac.verdict(third - 1, raw=daemon(third - 1, T0 + 120)).current()
        self.assertEqual((verdict['code'], verdict['baseMissedEpochs']), ('unknown', 2))

    def test_an_epoch_without_the_model_loaded_ends_the_run(self):
        """No base reward is due while the model is unloaded (or the Mac asleep or stopped):
        such an epoch isn't a missed one, and the run counts again from after it."""
        mac = self.night(unloaded=(T0 + 300, T0 + 600))
        third = T0 + 900 + OFFSET + gv.SETTLE_LAG_SECONDS
        verdict = mac.verdict(third, raw=daemon(third, T0 + 120)).current()
        self.assertEqual((verdict['baseMissedEpochs'], verdict['baseSince']), (1, T0 + 600))
        # Two ready minutes in an epoch are too few; three count (a restart inside it).
        ready = [False] * 5 + [True, True, False, False, False]
        self.assertEqual(gv.unpaid_ready_epochs(0, ready, 0, 10, 600 + 60, 0), (0, None))
        ready[7] = True
        self.assertEqual(gv.unpaid_ready_epochs(0, ready, 0, 10, 600 + 60, 0), (1, 300))

    def test_earning_or_no_base_rewards_leave_it_out(self):
        mac = self.night()
        mac.jobs(T0 + 700, T0 + 800)
        now = T0 + 900 + OFFSET + gv.SETTLE_LAG_SECONDS
        verdict = mac.verdict(now, raw=daemon(now, T0 + 120)).current()
        self.assertEqual((verdict['code'], verdict['baseMissedEpochs']), ('earning', None))
        mac = Mac(self)  # a Mac under 24 GB: no base reward rows at all
        mac.covered(T0 - H, T0 + H)
        mac.awake(T0 - H, T0 + H)
        mac.ready(T0 - H, T0 + H)
        verdict = mac.verdict(T0 + 1200, raw=daemon(T0 + 1200, T0 - H)).current()
        self.assertIsNone(verdict['baseMissedEpochs'])



def trailing_only(rows):
    """beta 52's live phase: the trailing window's alone (to show what the change fixes)."""
    offset = gv.settlement_offset(rows)[0]
    return [] if offset is None else [offset]


class SettlementPhaseTests(unittest.TestCase):
    """Darkbloom's settlement phase moves whenever its coordinator restarts (8 to 253 s a day on
    Andrew's Mac). G3 and pay summaries read base rows with one rule (row_phases); live, the
    newest row has no rows after it, so G3 also weighs the row's own phase (live_phases)."""

    def mac(self, before, after, rows_end=T0 + 2 * H):
        """Base rows `before` s after each epoch until T0, `after` s from T0 to `rows_end`: an
        awake, ready Mac with no paid job until T0 + 2 h (base_only all along)."""
        mac = Mac(self)
        start, end = T0 - 6 * H, T0 + 2 * H
        mac.covered(start, end)
        mac.awake(start, end)
        mac.ready(start, end)
        mac.power(start, end, 'AC Power')
        rows = mac.base(start, T0, offset=before) + mac.base(T0 + 1, rows_end, offset=after)
        return mac, [t + 0.4 for t in rows]

    def test_the_newest_row_after_a_phase_change_has_two_readings_until_the_rows_move(self):
        _, rows = self.mac(40, 260)
        new = rows.index(T0 + 260.4)
        # With every row known, each keeps its own phase and pays for its own epoch.
        phases = gv.row_phases(rows)
        self.assertEqual(set(phases[:new]), {40})
        self.assertEqual(set(phases[new:]), {260})
        self.assertEqual(
            [gv.paid_epoch_end(t, p) for t, p in zip(rows, phases)],
            [int(t - (40 if i < new else 260)) // 300 * 300 for i, t in enumerate(rows)],
        )
        # Live, the rows before the change read the first new rows one epoch late; the row's
        # own phase reads them right. Both stand until four new rows outvote the old phase.
        live = [gv.live_phases(rows[max(0, i - 5) : i + 1]) for i in range(new - 1, new + 5)]
        self.assertEqual(live, [[40], [40, 260], [40, 260], [40, 260], [260], [260]])
        self.assertEqual(gv.paid_epoch_end(rows[new], 40), T0 + 300)  # the wrong epoch
        self.assertEqual(gv.paid_epoch_end(rows[new], 260), T0)
        # A late row past the 5-minute wrap is no phase change: the rows before it read it.
        steady = [T0 + k * 300 + 257 for k in range(6)]
        late = T0 + 6 * 300 + 300 + 3  # 46 s late, paying for the epoch that ended 303 s ago
        self.assertEqual(gv.live_phases(steady + [late]), [257])
        self.assertEqual(gv.paid_epoch_end(late, 257), T0 + 6 * 300)
        self.assertEqual(gv.live_phases(steady[:2]), [])  # under 3 rows: no phase

    def test_a_phase_change_mid_range_never_counts_a_paid_epoch_as_missed(self):
        """Rows land 260 s after each epoch for hours, then 40 s (a coordinator restart): the
        row at T0 + 40 pays [T0 - 300, T0) and nothing comes after it. Read with the old phase it
        paid the epoch before, so beta 52 said not_eligible 80 s before the second missed
        epoch's row was due; now the second miss counts once it is overdue."""
        mac, _ = self.mac(260, 40, rows_end=T0 + 100)
        early = T0 + 700  # the epoch [T0 + 300, T0 + 600) settles at T0 + 640, overdue at + 730
        verdict = mac.verdict(early, raw=daemon(early, T0 - 5 * H)).current()
        self.assertEqual((verdict['code'], verdict['missedEpochs']), ('base_only', 1))
        with patch.object(gv, 'live_phases', trailing_only):
            verdict = mac.verdict(early, raw=daemon(early, T0 - 5 * H)).current()
        self.assertEqual((verdict['code'], verdict['missedEpochs']), ('not_eligible', 2))
        late = T0 + 640 + gv.SETTLE_LAG_SECONDS
        verdict = mac.verdict(late, raw=daemon(late, T0 - 5 * H)).current()
        self.assertEqual((verdict['code'], verdict['missedEpochs']), ('not_eligible', 2))
        self.assertEqual((verdict['since'], verdict['baseSince']), (T0, T0))

    def test_an_earning_mac_stays_earning_through_a_phase_change_either_way(self):
        """Base every epoch across a coordinator restart, in both directions and across the
        5-minute wrap: never not_eligible, no missed epoch once the first new row is in, and no
        dark minute that the next rows take back (the settled minutes wait for the phase the
        new row may be on). The minute rule's own gap at a later phase (a row at t covers
        (t-300, t], so rows 520 s apart leave 4 minutes) stays: a separate G3 item."""
        for before, after in ((40, 260), (260, 40), (20, 200), (200, 20), (250, 20)):
            mac, rows = self.mac(before, after)
            first = next(t for t in rows if t > T0)
            settled_dark, extra = None, False
            for now in [int(first) + s for s in range(1, 2400, 20)] + [T0 + 2 * H - 60]:
                raw = daemon(now, T0 - 5 * H)
                health = mac.verdict(now, raw=raw).health()
                verdict = health['verdict']
                label = (before, after, now - T0)
                self.assertEqual(verdict['code'], 'base_only', label)
                self.assertEqual(verdict['missedEpochs'], 0, label)
                self.assertEqual(verdict['baseMissedEpochs'], 0, label)
                settled_dark = health['windows']['24h']['dark']
                with patch.object(gv, 'live_phases', trailing_only):
                    old = mac.verdict(now, raw=raw).health()['windows']['24h']['dark']
                extra = extra or old > settled_dark
            self.assertLessEqual(settled_dark, 4, (before, after))
            for now in [int(first) + s for s in range(1, 2400, 20)]:
                dark = mac.verdict(now, raw=daemon(now, T0 - 5 * H)).health()
                self.assertLessEqual(dark['windows']['24h']['dark'], settled_dark, (before, now))
            if (before, after) in ((40, 260), (20, 200)):
                self.assertTrue(extra, 'beta 52 showed dark minutes the next row took back')


class SourceTests(unittest.TestCase):
    def test_pmset_reads_in_the_background_at_most_every_interval(self):
        calls = []
        text = (
            "2026-09-29 00:27:15 -0500 Sleep               \tEntering Sleep state due to 'Low Power"
            " Sleep':TCPKeepAlive=inactive Using Batt (Charge:1%)\n"
            '2026-09-29 06:39:33 -0500 Wake                \tWake from Hibernate due to pwrbtn\n'
        )

        def runner(command, **kwargs):
            calls.append((command, kwargs['timeout']))
            return types.SimpleNamespace(returncode=0, stdout=text)

        sleeps = gv.PmsetSleeps(runner=runner)
        self.assertIsNone(sleeps(T0, needed=False))
        self.assertIsNone(sleeps(T0))
        deadline = time.time() + 5
        while sleeps.data is None and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(sleeps(T0 + 60)[1][0][2], 'Low Power Sleep')
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0][-3:], ['/usr/bin/pmset', '-g', 'log'])
        self.assertEqual(calls[0][0][:3], ['/usr/bin/nice', '-n', '10'])
        sleeps(T0 + gv.PMSET_INTERVAL_SECONDS + 1)
        deadline = time.time() + 5
        while len(calls) < 2 and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(len(calls), 2)

    def test_watchdog_log_is_read_only_when_it_changed(self):
        with tempfile.TemporaryDirectory() as home:
            folder = pathlib.Path(home) / '.darkbloom'
            folder.mkdir()
            log = folder / 'watchdog.log'
            log.write_text(
                '[2026-09-28T04:06:11Z] watchdog: v0.9.11 passed 600s stabilization; promoted\n'
            )
            watchdog = gv.WatchdogLog(home, interval=0)
            self.assertEqual(watchdog(T0)[0][1:], ('promoted', '0.9.11'))
            log.write_text('')
            self.assertEqual(watchdog(T0 + 1), [])
            self.assertEqual(gv.WatchdogLog(pathlib.Path(home) / 'missing')(T0), [])

    def test_g1_scope_is_read_through_an_optional_import(self):
        seen = []

        def scope(settings):
            seen.append(settings)
            return 'stopped'

        with patch.dict(sys.modules, {'guardian_modes': None}):
            self.assertIsNone(gv.guardian_scope({}))  # no G1: nothing to read
        with patch.dict(sys.modules, {'guardian_modes': types.SimpleNamespace(scope=scope)}):
            self.assertEqual(gv.guardian_scope({'mode': 'demand'}), 'stopped')
        self.assertEqual(seen, [{'mode': 'demand'}])
        other = types.SimpleNamespace(guardian_scope=lambda: {'scope': 'keep-running'})
        with patch.dict(sys.modules, {'guardian_modes': other}):
            self.assertEqual(gv.guardian_scope({}), 'keep-running')
        broken = types.SimpleNamespace(scope=Mock(side_effect=RuntimeError('boom')))
        with patch.dict(sys.modules, {'guardian_modes': broken}):
            self.assertIsNone(gv.guardian_scope({}))

    def test_collector_context_reads_defensively(self):
        with tempfile.TemporaryDirectory() as home:
            folder = pathlib.Path(home) / '.darkbloom'
            folder.mkdir()
            (folder / 'daemon-state.json').write_text(json.dumps(daemon(T0, T0 - H)))
            optimizer = types.SimpleNamespace(
                lock=threading.RLock(),
                state={'pending': {'kind': 'switch'}},
                warmup={},
                worker=None,
            )
            collector = types.SimpleNamespace(
                account=ACCOUNT,
                home=pathlib.Path(home),
                optimizer=optimizer,
                demand_identity=lambda: (ACCOUNT, DEVICE),
                hardware={'powerSource': 'AC Power'},
                network_health=types.SimpleNamespace(outage=lambda now: None),
            )
            with patch.dict(
                sys.modules, {'guardian_modes': types.SimpleNamespace(scope=lambda s: 'stopped')}
            ), patch.object(gv, 'VM', lambda now: None):  # never run vm_stat here
                context = gv.collector_context(collector, T0)
            self.assertEqual(context['scope'], 'stopped')
            self.assertEqual((context['account'], context['device']), (ACCOUNT, DEVICE))
            self.assertTrue(context['busy'])
            self.assertEqual(context['raw']['current_model'], MODEL)
            self.assertNotIn('peers', context)  # no network_evidence: unknown, not an error
            self.assertNotIn('disabled', context)  # no G1 reading: unknown
            # The launch agent as G1's latest tick read it (no launchctl of its own).
            for seen, want in (({'disabled': False}, False), ({'disabled': True}, True)):
                g1 = types.SimpleNamespace(latest_inputs=lambda: dict(seen))
                with patch.dict(sys.modules, {'guardian_modes': g1}), patch.object(
                    gv, 'VM', lambda now: None
                ):
                    self.assertIs(gv.collector_context(collector, T0)['disabled'], want)
            unknown = lambda: {'disabled': None}  # noqa: E731
            for read in (unknown, Mock(side_effect=RuntimeError('boom'))):
                g1 = types.SimpleNamespace(latest_inputs=read)
                with patch.dict(sys.modules, {'guardian_modes': g1}), patch.object(
                    gv, 'VM', lambda now: None
                ):
                    self.assertNotIn('disabled', gv.collector_context(collector, T0))


class CollectorRouteTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.c.guardian_verdict.sleeps = lambda now, needed=True: None  # never run pmset here
        vm = patch.object(gv, 'VM', lambda now: None)  # nor vm_stat
        vm.start()
        self.addCleanup(vm.stop)

    def tearDown(self):
        super().tearDown()
        self.c.close()
        self.c.history.close()

    def test_route_serves_the_health_on_the_mac_and_the_phone(self):
        guardian = self.c.guardian_verdict
        self.assertIsNotNone(guardian)
        self.assertIs(self.c.optimizer.guardian_verdict, guardian)
        with self.read(self.local, '/api/guardian/health') as response:
            value = json.load(response)
        keys = {'sli24h', 'sli7d', 'verdict', 'settlementOffsetSec', 'darkRuns', 'causesMinutes'}
        self.assertLessEqual(keys, set(value))
        self.assertEqual(value['verdict']['reasons'], ['no_account'])
        with self.read(self.phone, '/api/guardian/health', self.headers) as response:
            self.assertIn('verdict', json.load(response))
        self.denied(self.phone, '/api/guardian/health')

    def test_route_is_absent_without_guardian(self):
        self.c.guardian_verdict = None
        with self.assertRaises(urllib.error.HTTPError) as failure:
            self.read(self.local, '/api/guardian/health')
        self.assertEqual(failure.exception.code, 404)


class PublicBuildTests(unittest.TestCase):
    def test_the_public_build_imports_without_guardian(self):
        native = pathlib.Path(__file__).resolve().parent
        script = (
            'import sys; sys.modules["guardian_verdict"] = None; import collector; '
            'assert collector.guardian_verdict is None; print("ok")'
        )
        result = subprocess.run(
            [sys.executable, '-c', script], cwd=native, capture_output=True, text=True, timeout=120
        )
        self.assertEqual(result.stdout.strip(), 'ok', result.stderr[-2000:])


if __name__ == '__main__':
    unittest.main()
