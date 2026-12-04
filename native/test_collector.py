import json, pathlib, tempfile, threading, time, unittest, urllib.error, urllib.request
from unittest.mock import Mock
from collector import (
    APPLE_EPOCH,
    Collector,
    Handler,
    MonitorReader,
    ThreadingHTTPServer,
    counter_rate,
    earnings_snapshot,
    monitor_snapshot,
    next_sample_delay,
    run_view,
)


class CollectorTests(unittest.TestCase):
    def test_counter_rate_and_restart(self):
        a = {'at': 100, 'session': 1, 'tokens': 1000}
        b = {'at': 103, 'session': 1, 'tokens': 1060}
        self.assertEqual(counter_rate(a, b, 104), 20)
        self.assertIsNone(counter_rate(a, {**b, 'session': 2}, 104))
        self.assertIsNone(counter_rate(a, {**b, 'tokens': 12}, 104))
        self.assertIsNone(counter_rate(a, b, 130))
        self.assertIsNone(counter_rate(a, a, 101))
        self.assertIsNone(counter_rate(None, b, 104))

    def test_microdollars_and_private_fields(self):
        result = earnings_snapshot(
            {
                'account_id': 'private-id',
                'available_balance_micro_usd': 1234567,
                'total_micro_usd': 2345678,
                'count': 2,
                'earnings': [
                    {
                        'id': 3,
                        'model': 'gemma',
                        'amount_micro_usd': 111,
                        'created_at': '2026-09-06T00:00:00Z',
                        'completion_tokens': 33,
                        'provider_key': 'private-key',
                    }
                ],
            },
            123,
        )
        self.assertEqual(result['balance'], 1.234567)
        self.assertEqual(result['entries'][0]['usd'], 0.000111)
        self.assertNotIn('private', json.dumps(result))

    def test_invalid_earnings_is_not_zero(self):
        with self.assertRaises(ValueError):
            earnings_snapshot({'earnings': []}, 123)

    def test_swift_dates(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'history.json'
            path.write_text(
                json.dumps(
                    {
                        'coverageStartedAt': 800000000,
                        'hours': [
                            {
                                'hour': 800002800,
                                'jobs': 3,
                                'microUSD': 654321,
                                'earningsByCategory': {'base_reward': {'microUSD': 100000}},
                            }
                        ],
                    }
                )
            )
            result = monitor_snapshot(path, time.time())
            self.assertEqual(result['coverageStartedAt'], 800000000 + APPLE_EPOCH)
            self.assertEqual(result['hours'][0]['at'], 800002800 + APPLE_EPOCH)
            self.assertEqual(result['hours'][0]['usd'], 0.654321)

    def test_monitor_reader_parses_once_per_file_change(self):
        from unittest.mock import patch

        import collector

        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'history.json'

            def write(hours):
                path.write_text(
                    json.dumps(
                        {
                            'accountID': 'a',
                            'recentEarningIDs': [1, 2],
                            'hours': [
                                {'hour': 800000000 + 3600 * i, 'jobs': 1, 'microUSD': 1000}
                                for i in range(hours)
                            ],
                        }
                    )
                )

            write(2)
            updated = path.stat().st_mtime
            reader = MonitorReader(path)
            with patch.object(collector, 'monitor_snapshot', wraps=collector.monitor_snapshot) as parse:
                first = reader.read(updated + 10)
                again = reader.read(updated + 60)
                self.assertEqual(parse.call_count, 1)
                # Same readings as parsing afresh, apart from the status word that follows `now`.
                self.assertEqual(first['status'], 'ok')
                self.assertEqual(again['status'], 'ok')
                self.assertEqual(reader.read(updated + 500)['status'], 'stale')
                self.assertEqual(parse.call_count, 1)
                fresh = monitor_snapshot(path, updated + 60)
                self.assertEqual(again, fresh)
                # A rewritten file (new size) is parsed again.
                write(3)
                self.assertEqual(len(reader.read(updated + 70)['hours']), 3)
                self.assertEqual(parse.call_count, 2)
                # Callers get their own dict: editing it does not leak into the next reading.
                again['status'] = 'edited'
                self.assertNotEqual(reader.read(updated + 80)['status'], 'edited')
            path.unlink()
            with self.assertRaises(OSError):
                reader.read(updated + 90)

    def test_model_category_counts_and_missing_history(self):
        with tempfile.TemporaryDirectory() as root:
            path = pathlib.Path(root) / 'history.json'
            categories = {
                'a': {'microUSD': 600000, 'entries': 3},
                'b': {'microUSD': 400000, 'entries': 8},
                'base_reward': {'microUSD': 100000, 'entries': 2},
                'old': {'microUSD': 0},
                'invalid': {'microUSD': 0, 'entries': -1},
                'boolean': {'microUSD': 0, 'entries': True},
            }
            path.write_text(
                json.dumps(
                    {
                        'hours': [
                            {
                                'hour': 800002800,
                                'jobs': 11,
                                'microUSD': 1100000,
                                'earningsByCategory': categories,
                            }
                        ]
                    }
                )
            )
            h = monitor_snapshot(path, time.time())['hours'][0]
            self.assertEqual(h['categoryJobs'], {'a': 3, 'b': 8, 'base_reward': 2})
            self.assertEqual(h['jobs'], 11)
            self.assertEqual(h['categories']['a'], 0.6)

    def test_missing_inputs_and_retained_earnings(self):
        with tempfile.TemporaryDirectory() as root:
            c = Collector(root)
            c.collect(500)
            self.assertFalse(c.snapshot['provider']['online'])
            self.assertIsNone(c.snapshot['provider']['tokensPerSecond'])
            self.assertEqual(c.snapshot['monitor']['status'], 'missing')
            c.earnings = {'status': 'ok', 'updatedAt': 490, 'balance': 2, 'error': None}
            c.earnings_error('Offline')
            self.assertEqual(c.earnings['balance'], 2)
            self.assertEqual(c.earnings['status'], 'stale')

    def test_stale_provider_is_not_live(self):
        with tempfile.TemporaryDirectory() as root:
            folder = pathlib.Path(root) / '.darkbloom'
            folder.mkdir()
            state = {
                'written_at': 400,
                'started_at': 300,
                'pid': 10,
                'inference_active': True,
                'stats': {'tokens_generated': 100, 'requests_served': 4},
            }
            (folder / 'daemon-state.json').write_text(json.dumps(state))
            c = Collector(root)
            c.collect(500)
            self.assertFalse(c.snapshot['provider']['active'])
            self.assertFalse(c.snapshot['provider']['online'])
            self.assertIsNone(c.snapshot['provider']['tokensPerSecond'])

    def test_hardware_without_temperature_sensors_is_current(self):
        """Sep 30: a Mac whose SMC temperature keys the helper doesn't read sends null
        temperatures. A fresh reading with memory is still current (macOS's thermal state
        guards heat); the source says temperatures aren't available instead of "missing"."""
        now = time.time()
        with tempfile.TemporaryDirectory() as root:
            c = Collector(root)
            try:

                def source(age=1, **changes):
                    c.hardware = {
                        'memoryUsedGB': 20,
                        'memoryTotalGB': 48,
                        'memoryAvailableGB': 28,
                        'cpuTemp': 50,
                        'gpuTemp': 55,
                        'thermal': 'Nominal',
                        **changes,
                    }
                    c.hardware_at = now - age
                    c.collect(now)
                    (row,) = [s for s in c.snapshot['sources'] if s['name'] == 'macOS hardware']
                    return row['status'], row['detail']

                status, detail = source()
                self.assertEqual(status, 'ok')
                self.assertNotIn('not available', detail)
                status, detail = source(cpuTemp=None, gpuTemp=None)
                self.assertEqual(status, 'ok')
                self.assertIn('temperatures not available on this Mac', detail)
                self.assertEqual(c.snapshot['hardware']['thermal'], 'Nominal')
                blank = dict(cpuTemp=None, gpuTemp=None)
                self.assertEqual(source(memoryAvailableGB=None, **blank)[0], 'missing')
                self.assertEqual(source(thermal='Unknown', **blank)[0], 'missing')
                status, detail = source(age=60, cpuTemp=None, gpuTemp=None)  # a stale helper
                self.assertEqual(status, 'missing')
                self.assertNotIn('not available', detail)
                self.assertEqual(c.snapshot['hardware']['thermal'], 'Unavailable')
            finally:
                c.close()
                c.history.close()

    def test_corrupt_monitor_preserves_history(self):
        with tempfile.TemporaryDirectory() as root:
            folder = pathlib.Path(root) / 'Library/Application Support/Darkbloom Monitor'
            folder.mkdir(parents=True)
            path = folder / 'activity-history.json'
            path.write_text(
                json.dumps(
                    {
                        'coverageStartedAt': 800000000,
                        'hours': [{'hour': 800000000, 'microUSD': 1000000, 'jobs': 7}],
                    }
                )
            )
            c = Collector(root)
            c.collect(time.time())
            path.write_text('{')
            c.collect(time.time())
            self.assertEqual(c.snapshot['monitor']['status'], 'stale')
            self.assertEqual(c.snapshot['monitor']['hours'][0]['usd'], 1)

    def test_a_failing_last_offline_check_in_never_stops_the_quit(self):
        """BK Main's review of Wave 2: an error in the offline notices' last check-in at Quit
        (guardian_heartbeat, private builds) is logged, and the rest of close() still runs, so
        main() still reaches the final database save after it."""
        from types import SimpleNamespace

        alarm = Mock()
        alarm.final.side_effect = RuntimeError('broken on purpose')
        parts = {name: Mock() for name in ('support_reports', 'usage', 'discovery', 'machines')}
        stop = threading.Event()
        quitting = SimpleNamespace(outside_alarm=alarm, stop=stop, helper=None, **parts)
        with self.assertLogs('bloom.collector', 'ERROR') as logs:
            Collector.close(quitting)
        alarm.final.assert_called_once_with()
        self.assertTrue(stop.is_set())
        for part in parts.values():
            part.close.assert_called_once_with()
        (line,) = logs.output
        self.assertIn('Outside alarm final check-in failed', line)
        self.assertIn('RuntimeError: broken on purpose', line)


class SessionSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / '.darkbloom').mkdir()
        self.path = self.root / '.darkbloom/daemon-state.json'
        self.c = Collector(self.root)
        self.c.account = 'account'
        self.c.sessions.probe = Mock(return_value=True)
        self.raw = {
            'pid': 10,
            'started_at': 900,
            'written_at': 1000,
            'attestation_public_key': 'device-key',
            'advertised_models': ['a'],
            'current_model': 'a',
            'inference_active': False,
            'warm_models': ['a', 'b'],
            'trust': {'status': 'online', 'trust_level': 'hardware'},
            'stats': {'requests_served': 10, 'tokens_generated': 100},
        }

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.tmp.cleanup()

    def collect(self, at, **changes):
        self.raw.update(written_at=at, **changes)
        self.path.write_text(json.dumps(self.raw))
        from model_readiness import session_key
        from model_combinations import selection_key

        self.c.optimizer.identity_ok = True
        self.c.optimizer.identity_at = at
        self.c.optimizer.identity_session = (self.raw['started_at'], self.raw['pid'])
        self.c.optimizer.warmup = {
            'session': session_key(self.raw),
            'model': selection_key(self.raw['advertised_models']),
            'status': 'ready',
            'verifiedAt': self.raw['started_at'],
        }
        self.c.collect(at)
        return self.c.snapshot['provider']

    def test_visible_counters_and_throughput_follow_model_session(self):
        a = self.collect(1000)
        self.assertEqual((a['sessionJobs'], a['sessionTokens'], a['uptime']), (0, 0, 0))
        b = self.collect(1003, stats={'requests_served': 15, 'tokens_generated': 160})
        self.assertEqual((b['sessionJobs'], b['sessionTokens'], b['tokensPerSecond']), (5, 60, 20))
        c = self.collect(
            1006,
            advertised_models=['b'],
            current_model='b',
            stats={'requests_served': 18, 'tokens_generated': 220},
        )
        self.assertNotEqual(c['session']['id'], a['session']['id'])
        self.assertEqual((c['sessionJobs'], c['sessionTokens']), (0, 0))
        self.assertIsNone(c['tokensPerSecond'])
        self.assertEqual(self.c.sessions.snapshot(1006)['recent'][1]['requests'], 5)

    def test_a_request_in_flight_holds_only_while_its_darkbloom_runs(self):
        """The restart guards' reading (serving_now.py): a request in flight with Darkbloom's
        process on the GPU holds repairs; once that process is gone (the session probe finds
        no matching pid) a fresh-looking daemon-state saying inference_active holds nothing."""
        import serving_now

        gpu = [
            {'pid': 10, 'name': 'darkbloom', 'gpu': 92.0},
            {'pid': 77, 'name': 'Game', 'gpu': 99.0},
        ]
        for at in range(1000, 1031):
            self.c.hardware = {'at': at, 'gpuProcesses': gpu}
            self.c.hardware_at = at
            self.collect(at, inference_active=True)
        spell = self.c.serving_now.latest(1030)
        self.assertEqual((spell['basis'], spell['since'], spell['gpu']), ('exact', 1000, 92.0))
        self.assertIsNotNone(serving_now.busy(dict(self.raw, written_at=1030), spell, 1030))
        self.c.sessions.probe.return_value = False  # the pid is gone
        self.c.hardware_at = 1031
        self.collect(1031, inference_active=True)
        self.assertIsNone(self.c.serving_now.latest(1031))
        raw = dict(self.raw, written_at=1031)
        self.assertIsNone(serving_now.busy(raw, self.c.serving_now.latest(1031), 1031))

    def test_a_request_in_flight_reaches_the_snapshot_and_the_ladder(self):
        """benb, Oct 2: Darkbloom works on one long request and credits it only at its end.
        Overview, the menu bar and the restart guards read it (serving_now.py); only
        Darkbloom's own process counts on the GPU, never another app."""
        self.assertIs(self.c.optimizer.serving_now, self.c.serving_now)
        gpu = [
            {'pid': 10, 'name': 'darkbloom', 'gpu': 92.0},
            {'pid': 77, 'name': 'Game', 'gpu': 99.0},
        ]
        for at in range(1000, 1031):
            self.c.hardware = {'at': at, 'gpuProcesses': gpu, 'systemWatts': 41.5}
            self.c.hardware_at = at
            p = self.collect(at, inference_active=True)
        view = p['servingNow']
        self.assertEqual((view['basis'], view['since'], view['model']), ('exact', 1000, 'a'))
        self.assertEqual((view['gpuPercent'], view['watts']), (92, 41.5))
        self.assertEqual(view['text'], 'Working on a request now · paid when it finishes')
        self.assertEqual(self.c.serving_now.latest(1030)['progressAt'], 1030)
        self.assertIsNone(self.collect(1031, inference_active=False)['servingNow'])
        # BloomGauge's own warm-up request is no paid work (and no progress).
        self.c.hardware = {'at': 1032, 'gpuProcesses': [], 'systemWatts': 20.0}
        for at in range(1032, 1063):
            self.raw.update(written_at=at, inference_active=True)
            self.path.write_text(json.dumps(self.raw))
            self.c.optimizer.identity_at = at
            self.c.optimizer.warmup = {**self.c.optimizer.warmup, 'status': 'warming'}
            self.c.hardware_at = at
            self.c.collect(at)
            p = self.c.snapshot['provider']
            self.assertTrue(p['online'])
        self.assertIsNone(p['servingNow'])

    def test_the_power_key_survey_stays_out_of_the_snapshot_the_pages_poll(self):
        """Beta 53: a Mac with no power reading carries a one-time survey of candidate keys
        (diagnostics reads it from the collector's own copy). The snapshot every page polls
        each second keeps the key in use, not the survey."""
        survey = [{'key': 'PD0R', 'type': 'flt', 'value': 0.0}]
        self.c.hardware = {'at': 1000, 'systemPowerKey': None, 'powerSurvey': survey}
        self.c.hardware_at = 1000
        self.collect(1000)
        shown = self.c.snapshot['hardware']
        self.assertNotIn('powerSurvey', shown)
        self.assertIn('systemPowerKey', shown)
        self.assertEqual(self.c.hardware['powerSurvey'], survey)

    def test_confirmed_stop_is_offline_even_if_state_file_is_recent(self):
        self.collect(1000)
        a = self.collect(1003, stats={'requests_served': 15, 'tokens_generated': 160})
        self.c.sessions.probe.return_value = False
        b = self.collect(
            1004, inference_active=True, stats={'requests_served': 99, 'tokens_generated': 999}
        )
        self.assertEqual(b['session']['id'], a['session']['id'])
        self.assertEqual(b['session']['status'], 'ended')
        self.assertFalse(b['online'])
        self.assertFalse(b['active'])
        self.assertIsNone(b['tokensPerSecond'])
        self.assertEqual((b['sessionJobs'], b['sessionTokens']), (5, 60))

    def test_startup_preload_with_30_s_writes_reads_starting_never_offline(self):
        # Darkbloom 0.9.10 preloads its models at every start and, until it registers,
        # rewrites daemon-state only every 30 s (ProviderLoop+StartupPreload.swift).
        self.raw.update(
            started_at=995,
            warm_models=[],
            startup_preload_pending_models=['a'],
            stats={'requests_served': 0, 'tokens_generated': 0},
        )
        del self.raw['trust']  # not registered yet
        seen = []
        for at in range(1000, 1150):
            if (at - 1000) % 30 == 0:
                self.raw['written_at'] = at
                self.path.write_text(json.dumps(self.raw))
            self.c.collect(at)
            p = self.c.snapshot['provider']
            seen.append((p['online'], p['starting'], p['session']['status']))
            self.assertFalse(p['tracking']['counting'])
        self.assertEqual(set(seen), {(True, True, 'active')})
        self.assertIn('starting', p['tracking']['detail'])
        # Preload done: the usual ~2 s writes, and the measured 15 s window again.
        self.raw['startup_preload_pending_models'] = []
        p = self.collect(1150)
        self.assertEqual((p['online'], p['starting']), (True, False))
        self.c.collect(1166)
        self.assertFalse(self.c.snapshot['provider']['online'])
        self.assertEqual(self.c.snapshot['provider']['session']['status'], 'stale')

    def test_a_registered_provider_is_not_starting_while_a_slow_preload_lingers(self):
        # Darkbloom registers at the preload timeout and serves, but keeps the pending
        # list until the slow load finishes (StartupPreload.swift): not "starting".
        self.raw.update(startup_preload_pending_models=['b'], written_at=1000)
        self.path.write_text(json.dumps(self.raw))
        self.c.collect(1001)
        p = self.c.snapshot['provider']
        self.assertEqual((p['online'], p['starting']), (True, False))

    def test_a_preload_that_stops_writing_goes_offline(self):
        self.raw.update(startup_preload_pending_models=['a'], written_at=1000)
        self.path.write_text(json.dumps(self.raw))
        self.c.collect(1044)
        self.assertTrue(self.c.snapshot['provider']['online'])
        self.c.collect(1046)
        self.assertFalse(self.c.snapshot['provider']['online'])
        self.assertFalse(self.c.snapshot['provider']['starting'])

    def test_same_model_restart_resets_visible_totals_and_history(self):
        a = self.collect(1000)
        b = self.collect(
            1004, pid=20, started_at=1003, stats={'requests_served': 2, 'tokens_generated': 25}
        )
        self.assertEqual((b['sessionJobs'], b['sessionTokens'], b['uptime']), (0, 0, 0))
        self.assertNotEqual(a['session']['id'], b['session']['id'])
        self.assertIsNone(b['tokensPerSecond'])


class RunViewTests(unittest.TestCase):
    def test_run_view_keeps_live_fields_and_drops_the_heavy_ones(self):
        full = {
            'at': 1,
            'mode': 'demand',
            'status': 'watching',
            'detail': 'd',
            'selected': ['a'],
            'controlVersion': 'v',
            'canManage': True,
            'busy': False,
            'currentModel': 'a',
            'models': [{'id': 'a', 'evidence': {'minutes': [0] * 5000}}],
            'events': [{'at': 1, 'detail': 'x'}],
            'demandAuto': {
                'enabled': True,
                'trial': {'runId': 'r2'},
                'runs': [{'id': 'r1'}, {'id': 'r2', 'decision': {}}],
                'history': [0] * 9000,
            },
        }
        view = run_view(full)
        self.assertEqual((view['models'], view['events']), ([], []))
        # No trials since beta 58: the chip needs only whether automatic control is on.
        self.assertEqual(view['demandAuto'], {'enabled': True, 'runs': []})
        self.assertEqual(view['currentModel'], 'a')
        self.assertLess(len(json.dumps(view)), 1000)

    def test_run_view_keeps_what_the_verdict_line_reads(self):
        rec = {
            'model': 'b',
            'usdPerHour': 0.06,
            'ranked': [{'model': 'a', 'serving': True}],
            'advice': {'kind': 'stay', 'model': {'model': 'a'}},
        }
        manager = {
            'strategy': 'manager',
            'active': True,
            'pinned': False,
            'home': {'model': 'a', 'source': 'recommended'},
            'recommended': {**rec, 'calls': [{'at': 1}] * 400},  # graded calls stay on Control
            'following': {'on': True, 'lead': None},
            'evidence': {'rows': [0] * 9000},
            'ledger': {'moves': [0] * 9000},
        }
        view = run_view({'at': 1, 'mode': 'demand', 'demandAuto': {'enabled': True, 'manager': manager}})
        kept = view['demandAuto']['manager']
        self.assertEqual(set(kept), {'strategy', 'active', 'pinned', 'home', 'recommended', 'following'})
        self.assertEqual(kept['recommended'], rec)
        self.assertLess(len(json.dumps(view)), 1000)

    def test_run_view_output_is_the_ui_contract_fixture(self):
        """native/test_optimizer_response.mjs feeds this fixture to the run chip's reader.
        After changing run_view, regenerate it from native/:
        python3 -c "import json, test_collector as t; t.RUN_VIEW_FIXTURE.write_text(json.dumps(t.run_view_outputs(), indent=1) + chr(10))"
        """
        self.assertEqual(json.loads(RUN_VIEW_FIXTURE.read_text()), run_view_outputs())


RUN_VIEW_FIXTURE = pathlib.Path(__file__).with_name('optimizer_run_view_fixture.json')


def run_view_outputs():
    """run_view() of two full /api/optimizer responses shaped like the live ones (field
    for field, Sep 27): the manager holding its home model, and a legacy trial running."""
    at = 1790555345.5
    run = {
        'id': 141,
        'at': at - 900,
        'previousModel': 'gpt-oss-20b',
        'model': 'gemma-4-26b-qat-4bit',
        'reservedSeconds': 160.6,
        'completedAt': at - 830,
        'result': 'switched',
        'downtime': 69.1,
        'decision': {
            'kind': 'explore',
            'reason': 'Measure gemma-4-26b-qat-4bit while the network is busy.',
            'explorationTrigger': 'demand_spike',
            'planningMinutes': 60,
            'trialMinutes': 15,
            'candidate': {'model': 'gemma-4-26b-qat-4bit', 'signal': {}, 'selected': True},
            'outcome': None,
            'spikeTrial': True,
            'learningTrial': None,
        },
    }
    trial = {
        'runId': 141,
        'model': 'gemma-4-26b-qat-4bit',
        'current': True,
        'status': 'running',
        'paymentSeen': True,
        'competitive': None,
        'clock': {},
        'occupancy': None,
        'learning': None,
        'warmSeconds': 420.0,
        'trialMinutes': 15,
        'warmStartedAt': at - 420,
        'windowEnd': at + 480,
        'firstTrafficSeconds': 61.0,
        'rampSeconds': 61.0,
        'steadyUsdPerHour': 0.09,
        'requests': 13.0,
        'tokens': 858.0,
        'idlePercent': 71.2,
        'paidWarmSeconds': 360.0,
        'usd': 0.009,
        'paidJobs': 13,
        'usdPerHour': 0.081,
        'cooldownUntil': None,
        'pressure': 0.13,
        'load': 51.8,
        'evaluatedAt': at - 5,
        'complete': False,
        'settled': False,
        'coveragePercent': 93.3,
        'settlementDeadline': at + 780,
        'partial': False,
    }

    def full(mode_detail, auto):
        return {
            'at': at,
            'mode': 'demand',
            'status': 'optimizing',
            'detail': mode_detail,
            'selected': ['gemma-4-26b-qat-4bit', 'gpt-oss-20b'],
            'controlVersion': 'c0ffee',
            'canManage': True,
            'busy': False,
            'currentModel': 'gemma-4-26b-qat-4bit',
            'currentModels': ['gemma-4-26b-qat-4bit'],
            'originalModel': 'gpt-oss-20b',
            'requestedModel': None,
            'requestedKind': None,
            'controlError': None,
            'discoveryError': None,
            'nextSwitchAt': None,
            'warmup': {
                'model': 'gemma-4-26b-qat-4bit',
                'status': 'ready',
                'detail': 'Warm and ready · serving output verified.',
                'verifiedAt': at - 60,
                'attempts': 0,
            },
            'reporting': None,
            'lastSwitchResult': {'at': at - 830, 'outcome': 'recovered'},
            'models': [{'id': 'gpt-oss-20b', 'available': True, 'evidence': {'hours': 3}}],
            'events': [{'at': at - 830, 'detail': 'Restored gemma-4-26b-qat-4bit.'}],
            'startedAt': at - 86400,
            'endsAt': None,
            'resumeDemand': {'hasSavedPlan': True, 'available': False, 'selectedCount': 2},
            'memory': {'cacheRecovery': None},
            'demandAuto': {
                'at': at,
                'enabled': True,
                'policy': {'minRunMinutes': 30, 'managerStrategy': 1},
                'limits': {'switchesUsed': 1, 'switchLimit': 24},
                'opportunities': [{'model': 'gpt-oss-20b', 'signal': {}}],
                'execution': {'history': [{'id': n} for n in range(30)]},
                'manager': {'action': 'hold'},
                **auto,
                'runs': [{**run, 'id': 140, 'result': 'recovered'}, run],
            },
        }

    hold = full(
        'Holding home model gemma-4-26b-qat-4bit.',
        {
            'trial': {**trial, 'current': False, 'status': 'productive', 'complete': True},
            'paidAlternative': None,
            'spikeReview': None,
        },
    )
    legacy = full(
        'Measuring gemma-4-26b-qat-4bit.',
        {
            'trial': trial,
            'paidAlternative': {
                'model': 'gpt-oss-20b',
                'eligible': False,
                'reason': 'The trial is still measuring.',
                'at': at - 3,
            },
            'spikeReview': {
                'runId': 141,
                'incumbent': 'gpt-oss-20b',
                'status': 'measuring',
                'reason': 'Measuring paid work during the demand spike.',
                'at': at - 5,
                'deadline': at + 480,
                'referenceRate': 0.05,
                'trialRate': 0.081,
                'liveRate': None,
                'rateBasis': 'settled_inference_per_warm_hour_after_first_work',
            },
        },
    )
    return [run_view(hold), run_view(legacy)]


class SampleScheduleTests(unittest.TestCase):
    def test_each_wait_lands_just_after_the_next_second(self):
        for now, work in [(1000.1, 0.05), (1000.1, 0.85), (1000.1, 1.3), (999.95, 0)]:
            done = now + work
            tick = done + next_sample_delay(done)
            self.assertAlmostEqual(tick % 1, 0.1, places=6)
            self.assertGreater(int(tick), int(now) if now % 1 >= 0.1 else int(now) - 1)
            self.assertLessEqual(next_sample_delay(done), 1)


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / 'index.html').write_text('dashboard')
        Handler.collector = Collector(self.root)
        Handler.collector.collect(time.time())
        Handler.static_root = self.root
        Handler.dev = False
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        )
        self.thread.start()
        self.base = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_same_origin_read_and_no_secrets(self):
        with urllib.request.urlopen(self.base + '/api/snapshot') as r:
            data = r.read()
            self.assertEqual(r.headers['Cache-Control'], 'no-store')
            self.assertNotIn(b'auth_token', data)
            self.assertNotIn(b'api_key', data)

    def test_snapshot_omits_hours_only_for_the_current_revision(self):
        c = Handler.collector
        with urllib.request.urlopen(self.base + '/api/snapshot') as r:
            full = json.load(r)
        revision = full['monitor']['hoursRevision']
        self.assertIsInstance(full['monitor']['hours'], list)
        with urllib.request.urlopen(self.base + '/api/snapshot?hours=' + revision) as r:
            slim = json.load(r)
        self.assertNotIn('hours', slim['monitor'])
        self.assertEqual(slim['monitor']['hoursRevision'], revision)
        self.assertIn('hours', c.snapshot['monitor'])  # the shared snapshot itself is untouched
        with urllib.request.urlopen(self.base + '/api/snapshot?hours=0.0') as r:
            self.assertIn('hours', json.load(r)['monitor'])
        # Same list again keeps the revision; a changed list bumps it.
        c.collect(time.time())
        self.assertEqual(c.snapshot['monitor']['hoursRevision'], revision)
        c.hours_list = [{'at': 0}]
        c.collect(time.time())
        self.assertNotEqual(c.snapshot['monitor']['hoursRevision'], revision)

    def test_session_history_has_scoped_public_records_and_rejects_foreign_origin(self):
        c = Handler.collector
        now = time.time()
        c.sessions.probe = Mock(return_value=True)
        c.sessions.observe(
            'account',
            {
                'pid': 10,
                'started_at': now - 10,
                'written_at': now,
                'attestation_public_key': 'device-key',
                'advertised_models': ['a'],
                'stats': {'requests_served': 5, 'tokens_generated': 10},
            },
            now,
        )
        with urllib.request.urlopen(self.base + '/api/sessions') as r:
            self.assertEqual(r.headers['Cache-Control'], 'no-store')
            result = json.load(r)
            self.assertEqual(result['recent'][0]['id'], result['current']['id'])
            self.assertEqual(result['current']['requests'], 0)
            for private in (
                'device-key',
                '_baseline',
                '_process',
                '_signature',
                '"scope": "account"',
            ):
                self.assertNotIn(private, json.dumps(result))
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(
                urllib.request.Request(
                    self.base + '/api/sessions', headers={'Origin': 'https://example.com'}
                )
            )
        self.assertEqual(error.exception.code, 403)

    def test_foreign_origin_and_host_blocked(self):
        for headers in [
            {'Origin': 'https://example.com'},
            {'Host': 'example.com'},
            {'Sec-Fetch-Site': 'cross-site'},
        ]:
            with self.assertRaises(urllib.error.HTTPError) as result:
                urllib.request.urlopen(
                    urllib.request.Request(self.base + '/api/snapshot', headers=headers)
                )
            self.assertEqual(result.exception.code, 403)

    def test_traversal_blocked(self):
        with self.assertRaises(urllib.error.HTTPError) as result:
            urllib.request.urlopen(self.base + '/%2e%2e/collector.py')
        self.assertEqual(result.exception.code, 404)

    def test_no_mutation_endpoint(self):
        with self.assertRaises(urllib.error.HTTPError) as result:
            urllib.request.urlopen(
                urllib.request.Request(self.base + '/api/snapshot', method='POST', data=b'{}')
            )
        self.assertEqual(result.exception.code, 501)


if __name__ == '__main__':
    unittest.main()


class NetworkCountsTests(unittest.TestCase):
    def test_this_macs_counts_with_sharing_and_its_own_use(self):
        import types
        import collector
        import expected_pay
        counts = {'feeds': 'type', 'type': (6, 4), 'chip': (9, 5), 'solid': 40, 'hours': 24}
        mac = types.SimpleNamespace(
            hardware={'chip': 'Apple M5 Pro', 'memoryTotalGB': 48},
            shared_pay=types.SimpleNamespace(network=lambda cell: counts if cell == 'M5 Pro|48' else None),
            activity_sharing=types.SimpleNamespace(on=lambda: True),
        )
        before = expected_pay.shared_used_at
        try:
            expected_pay.shared_used_at = None
            got = collector.Collector.network_counts(mac, now=1000.0)
            self.assertEqual((got['chipName'], got['memoryGb'], got['sharing'], got['selfUsed']), ('M5 Pro', 48, True, False))
            expected_pay.shared_used_at = 1000.0 - 23 * 3600
            self.assertTrue(collector.Collector.network_counts(mac, now=1000.0)['selfUsed'])
            expected_pay.shared_used_at = 1000.0 - 25 * 3600
            self.assertFalse(collector.Collector.network_counts(mac, now=1000.0)['selfUsed'])
            mac.hardware = {}
            self.assertIsNone(collector.Collector.network_counts(mac, now=1000.0))
        finally:
            expected_pay.shared_used_at = before
