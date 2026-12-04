import json
from pathlib import Path
import re
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import patch

import bloom_events
import bloom_log
from collector import Collector
import diagnostics
from diagnostics import build_report, fit_timeline, MAX_BYTES, Models, SWITCH_FAILURE_CODES, WARNINGS
from model_readiness import session_key
import test_remote


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        # Whole seconds: report ages round timestamps to 1e-4 s, so a fractional now made exact ages flaky.
        self.tmp = tempfile.TemporaryDirectory()
        self.now = float(int(time.time()))
        self.c = Collector(home=self.tmp.name, data_path=Path(self.tmp.name) / 'history.sqlite3')
        self.c.account = 'private-account@example.com'
        self.c.optimizer.live = {'account': self.c.account, 'device': 'private-device-id'}
        self.c.optimizer.identity_ok = True
        self.c.optimizer.identity_at = self.now
        self.c.snapshot = {
            'at': self.now,
            'provider': {
                'online': True,
                'active': True,
                'model': 'gemma-4-26b-qat-4bit',
                'version': '0.8.16',
                'tracking': {'counting': True},
            },
            'monitor': {'status': 'missing'},
        }
        self.c.earnings = {
            'status': 'error',
            'updatedAt': self.now,
            'error': '401 at https://private.ts.net/path?token=DO-NOT-EXPORT',
        }
        self.c.hardware = {
            'chip': 'Apple M5',
            'memoryTotalGB': 48,
            'memoryAvailableGB': 12,
            'thermal': 'Nominal',
            'powerSource': 'AC Power',
            'username': 'DO-NOT-EXPORT',
        }
        self.c.hardware_at = self.now
        self.c.optimizer.state.update(mode='demand', privateKey='DO-NOT-EXPORT')
        # Events stay in memory (no events.log), stamped with the time emit_at() sets.
        self.event_time = self.now
        bloom_events.reset(clock=lambda: self.event_time)

    def tearDown(self):
        bloom_events.reset()
        self.c.close()
        self.c.history.close()
        self.tmp.cleanup()

    def emit_at(self, seconds_ago, event, **fields):
        """Write an event that happened `seconds_ago` before the report's now."""
        self.event_time = self.now - seconds_ago
        bloom_events.emit(event, **fields)

    def record(
        self,
        account=None,
        device='private-device-id',
        model='gemma-4-26b-qat-4bit',
        detail='memory /Users/private/DO-NOT-EXPORT',
    ):
        account = account or self.c.account
        self.c.optimizer.decisions.record(
            account,
            device,
            self.now - 20,
            'demand',
            model,
            'private-model@example.com',
            'waiting',
            detail,
        )
        self.c.optimizer.store.event(account, device, self.now - 10, 'failed', model, detail, 12)

    def test_allowlist_strips_nested_secrets_and_preserves_actionable_categories(self):
        self.record()
        self.record(account='foreign-account', model='foreign-model')
        result = build_report(self.c, now=self.now)
        encoded = json.dumps(result)
        for secret in [
            'private-account',
            'private-device',
            'private.ts.net',
            'DO-NOT-EXPORT',
            '/Users/',
            'private-model@',
            'foreign-model',
            'gemma-4-26b-qat-4bit',
        ]:
            self.assertNotIn(secret, encoded)
        self.assertEqual(result['sources']['earnings']['errorCategory'], 'authentication')
        self.assertEqual(result['hardware']['thermalState'], 'Nominal')
        self.assertEqual(result['optimizer']['recentDecisions'][0]['reasonCategory'], 'memory')
        self.assertEqual(len(result['optimizer']['recentEvents']), 1)
        self.assertEqual(result['provider']['model']['family'], 'Gemma')
        self.assertEqual(result['provider']['model']['parameterBillions'], 26)
        self.assertNotIn('earnings', result)
        self.assertEqual(
            result['optimizer']['recentEvents'][0]['model']['alias'],
            result['provider']['model']['alias'],
        )

    def test_unknown_strings_never_leak_through_enum_or_hardware_fields(self):
        secret = 'DO-NOT-EXPORT@example.com'
        self.c.hardware.update(chip=secret, powerSource=secret, thermal=secret)
        self.c.snapshot['provider'].update(model=secret, version=secret)
        self.c.optimizer.status = secret
        self.c.optimizer.state['mode'] = secret
        self.c.optimizer.warmup['status'] = secret
        self.c.earnings['status'] = secret
        self.record(model=secret, detail=secret)
        self.assertNotIn(secret, json.dumps(build_report(self.c, now=self.now)))

    def test_power_sensor_names_the_key_used_or_carries_the_survey_of_candidate_keys(self):
        """Beta 53 (a Mac Studio M5 Ultra reads 0 W on PSTR/PDTR): the export says which whole-Mac
        power key the helper used, or, with none, which candidate keys the Mac has."""
        report = build_report(self.c, now=self.now)
        self.assertIsNone(report['hardware']['systemPowerKey'])
        self.assertIsNone(report['hardware']['powerSurvey'])
        self.c.hardware.update(systemPowerKey='PD0R', systemWatts=27.4)
        self.assertEqual(build_report(self.c, now=self.now)['hardware']['systemPowerKey'], 'PD0R')
        survey = [{'key': 'PD0R', 'type': 'flt', 'value': 0.0}, {'key': 'PPBR', 'type': 'sp78'}]
        self.c.hardware.update(systemPowerKey=None, powerSurvey=survey)
        hardware = build_report(self.c, now=self.now)['hardware']
        self.assertIsNone(hardware['systemPowerKey'])
        self.assertEqual(
            hardware['powerSurvey'],
            [
                {'key': 'PD0R', 'type': 'flt', 'value': 0.0},
                {'key': 'PPBR', 'type': 'sp78', 'value': None},
            ],
        )

    def test_power_sensor_says_whether_the_helper_counted_this_mac_a_desktop_and_why(self):
        """Beta 57 (a Mac Studio M5 Ultra counted as a laptop, so PD0R was never tried): the export
        carries the helper's desktop decision and the battery test that made it."""
        hardware = build_report(self.c, now=self.now)['hardware']
        self.assertEqual((hardware['desktop'], hardware['desktopBy']), (None, None))
        self.c.hardware.update(desktop=True, desktopBy='battery-not-installed')
        hardware = build_report(self.c, now=self.now)['hardware']
        self.assertEqual(
            (hardware['desktop'], hardware['desktopBy']), (True, 'battery-not-installed')
        )
        secret = 'DO-NOT-EXPORT@example.com'
        for desktop, by in ((secret, secret), (1, 'battery'), ('true', None)):
            self.c.hardware.update(desktop=desktop, desktopBy=by)
            hardware = build_report(self.c, now=self.now)['hardware']
            self.assertEqual((hardware['desktop'], hardware['desktopBy']), (None, None))

    def test_power_sensor_fields_never_pass_free_text_or_unknown_keys(self):
        secret = 'DO-NOT-EXPORT@example.com'
        self.c.hardware.update(
            systemPowerKey=secret,
            powerSurvey=[
                {'key': secret, 'type': 'flt', 'value': 1.0},
                {'key': 'PD0R', 'type': secret, 'value': secret},
                {'key': 'PSTR', 'type': 'flt', 'value': float('nan')},
                {'key': 'PDTR', 'type': 'flt', 'value': float('inf')},
            ],
        )
        report = build_report(self.c, now=self.now)
        self.assertNotIn(secret, json.dumps(report))
        self.assertIsNone(report['hardware']['systemPowerKey'])
        self.assertEqual(
            report['hardware']['powerSurvey'],
            [
                {'key': 'PD0R', 'type': 'other', 'value': None},
                {'key': 'PSTR', 'type': 'flt', 'value': None},
                {'key': 'PDTR', 'type': 'flt', 'value': None},
            ],
        )
        for bad in (secret, 7, {'PD0R': 1}, None):
            self.c.hardware['powerSurvey'] = bad
            self.assertIsNone(build_report(self.c, now=self.now)['hardware']['powerSurvey'])

    def test_legacy_recovery_message_does_not_invent_memory_failure(self):
        detail = (
            'Warm-up or switching failed. A safe, idle recovery could not be verified; '
            'no busy restart or cache purge was forced. Automatic switching is paused; '
            'check Darkbloom on the Mac.'
        )
        self.record(detail=detail)
        report = build_report(self.c, now=self.now)
        self.assertEqual(report['optimizer']['recentEvents'][0]['reasonCategory'], 'failed')
        self.assertIsNone(report['optimizer']['lastSwitchFailure'])
        # The fix is scoped to support exports, not economic decision records.
        self.assertEqual(report['optimizer']['recentDecisions'][0]['reasonCategory'], 'memory')
        self.record(detail='Waiting for enough available memory to pre-warm.')
        self.assertIn(
            'memory',
            [
                row['reasonCategory']
                for row in build_report(self.c, now=self.now)['optimizer']['recentEvents']
            ],
        )

    def test_structured_failure_keeps_primary_cause_separate_from_recovery(self):
        for code in SWITCH_FAILURE_CODES:
            with self.subTest(code=code):
                self.c.optimizer.state['lastSwitchFailure'] = {
                    'at': self.now - 15,
                    'model': 'gemma-4-26b-qat-4bit',
                    'stage': 'verify',
                    'code': code,
                    'recovery': 'blocked',
                    'recoveryCode': 'idle-not-verified',
                    'elapsedSeconds': 372,
                    'detail': '/Users/private/DO-NOT-EXPORT',
                    'account': 'DO-NOT-EXPORT',
                }
                report = build_report(self.c, now=self.now)
                failure = report['optimizer']['lastSwitchFailure']
                self.assertEqual(failure['code'], code)
                self.assertEqual(failure['recoveryCode'], 'idle-not-verified')
                self.assertEqual(failure['recovery'], 'blocked')
                self.assertEqual(failure['ageSeconds'], 15)
                self.assertEqual(failure['elapsedSeconds'], 372)
                self.assertEqual(failure['model']['alias'], report['provider']['model']['alias'])
                self.assertNotIn('DO-NOT-EXPORT', json.dumps(report))

    def test_failure_unknown_fields_and_invalid_numbers_are_not_exported(self):
        secret = 'DO-NOT-EXPORT@example.com'
        self.c.optimizer.state['lastSwitchFailure'] = {
            'at': self.now + 30,
            'model': secret,
            'stage': secret,
            'code': secret,
            'recovery': secret,
            'recoveryCode': secret,
            'elapsedSeconds': float('nan'),
            'detail': secret,
            'privatePath': secret,
        }
        report = build_report(self.c, now=self.now)
        failure = report['optimizer']['lastSwitchFailure']
        self.assertEqual(
            {failure[key] for key in ('stage', 'code', 'recovery', 'recoveryCode')}, {'unknown'}
        )
        self.assertIsNone(failure['ageSeconds'])
        self.assertIsNone(failure['elapsedSeconds'])
        self.assertNotIn(secret, json.dumps(report, allow_nan=False))
        self.c.optimizer.live['account'] = 'other-account'
        self.assertIsNone(build_report(self.c, now=self.now)['optimizer']['lastSwitchFailure'])

    def test_cache_attempt_and_current_capacity_are_redacted_and_not_permission_proof(self):
        raw = {
            'attestation_public_key': 'DO-NOT-EXPORT',
            'pid': 123,
            'started_at': self.now - 100,
            'written_at': self.now - 3,
            'advertised_models': ['gemma-4-26b-qat-4bit'],
            'warm_models': ['gemma-4-26b-qat-4bit'],
            'inference_active': True,
            'capacity': {
                'gpu_memory_active_gb': 14.2,
                'gpu_memory_cache_gb': 0.3,
                'token': 'DO-NOT-EXPORT',
            },
        }
        self.c.optimizer.raw = raw
        self.c.hardware['cachedFilesGB'] = 40
        self.c.optimizer.state['cacheRecovery'] = {
            'at': self.now - 70,
            'session': session_key(raw),
            'status': 'failed',
            'detail': 'Needs authorization /Users/private/DO-NOT-EXPORT',
        }
        report = build_report(self.c, now=self.now)
        cleanup = report['optimizer']['cacheRecovery']
        self.assertEqual(cleanup, {'ageSeconds': 70, 'status': 'failed', 'currentSession': True})
        self.assertEqual(report['hardware']['cachedFilesGB'], 40)
        self.assertEqual(report['provider']['gpuActiveGB'], 14.2)
        self.assertEqual(report['provider']['gpuCacheGB'], 0.3)
        self.assertEqual(report['provider']['selectedModelCount'], 1)
        self.assertEqual(report['provider']['warmModelCount'], 1)
        self.assertTrue(report['provider']['inferenceActive'])
        self.assertEqual(report['provider']['sampleAgeSeconds'], 3)
        encoded = json.dumps(report)
        for private in ('DO-NOT-EXPORT', '/Users/', 'gemma-4-26b-qat-4bit', session_key(raw)):
            self.assertNotIn(private, encoded)
        self.c.optimizer.raw = {**raw, 'pid': 124}
        self.assertFalse(
            build_report(self.c, now=self.now)['optimizer']['cacheRecovery']['currentSession']
        )
        self.c.optimizer.raw = {}
        self.assertIsNone(
            build_report(self.c, now=self.now)['optimizer']['cacheRecovery']['currentSession']
        )
        self.c.optimizer.live['account'] = 'other-account'
        self.assertIsNone(build_report(self.c, now=self.now)['optimizer']['cacheRecovery'])

    def test_missing_or_malformed_capacity_stays_unknown_not_zero(self):
        self.c.optimizer.raw = {
            'written_at': self.now + 60,
            'advertised_models': ['ok', {}],
            'warm_models': None,
            'inference_active': 1,
            'capacity': {'gpu_memory_active_gb': float('inf'), 'gpu_memory_cache_gb': -1},
        }
        self.c.hardware['cachedFilesGB'] = True
        self.c.optimizer.state.update(lastSwitchFailure=[], cacheRecovery='DO-NOT-EXPORT')
        report = build_report(self.c, now=self.now)
        for key in (
            'sampleAgeSeconds',
            'selectedModelCount',
            'warmModelCount',
            'inferenceActive',
            'gpuActiveGB',
            'gpuCacheGB',
        ):
            self.assertIsNone(report['provider'][key], key)
        self.assertIsNone(report['hardware']['cachedFilesGB'])
        self.assertIsNone(report['optimizer']['lastSwitchFailure'])
        self.assertIsNone(report['optimizer']['cacheRecovery'])
        json.dumps(report, allow_nan=False)

    def test_optional_earnings_use_current_scope_signed_credits_and_settlement_tail(self):
        with self.c.history.lock:
            db = self.c.history.db
            db.execute('INSERT INTO opt_identity VALUES(?,?)', ('private-device-id', 'provider-1'))
            for ident, account, provider, model, amount, at in [
                (1, self.c.account, 'provider-1', 'gemma', 100000, self.now - 500),
                (2, self.c.account, 'provider-1', 'gemma', -10000, self.now - 300),
                (3, self.c.account, 'provider-1', 'base_reward', 990000, self.now - 300),
                (4, self.c.account, 'other-device', 'gemma', 990000, self.now - 300),
                (5, 'foreign', 'provider-1', 'gemma', 990000, self.now - 300),
                (6, self.c.account, 'provider-1', 'gemma', 990000, self.now - 20),
                (7, self.c.account, 'provider-1', 'gemma', 990000, self.now - 90000),
            ]:
                db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    (account, ident, provider, at, model, amount, 20),
                )
            db.commit()
        earnings = build_report(self.c, True, now=self.now)['earnings']
        self.assertEqual(earnings['recordedInferenceUsd'], 0.09)
        self.assertEqual(earnings['recordedCreditCount'], 2)
        self.assertIn('Missing periods', earnings['coverage'])

    def test_readiness_codes_for_a_problem_report(self):
        """B57 (Oct 8): which readiness gate holds, as codes the problem report re-projects."""
        import support_reports

        o = self.c.optimizer
        o.raw = {
            'pid': 7,
            'started_at': self.now - 60,
            'written_at': self.now,
            'advertised_models': ['gemma-4-26b-qat-4bit'],
        }
        o.identity_session = (self.now - 60, 7)
        o.warmup = {'session': session_key(o.raw), 'model': 'gemma-4-26b-qat-4bit', 'status': 'ready'}
        o.state['requestedModel'] = 'gemma-4-26b-qat-4bit'
        with patch.object(o, 'autopilot_state', return_value={'phase': 'shadow'}):
            report = build_report(self.c, now=self.now)
        codes = support_reports.readiness(report['optimizer'], report['provider'])
        self.assertEqual(
            codes,
            {
                'warmupStatus': 'ready',
                'pendingModel': False,
                'requestedModel': True,
                'identityVerified': True,
                'autopilotPhase': 'shadow',
                'advertisedCount': '1',
            },
        )
        self.assertNotIn('gemma', json.dumps(codes))
        # Darkbloom restarted: the old result and the old identity aren't this session's.
        o.raw = {**o.raw, 'pid': 8}
        with patch.object(o, 'autopilot_state', side_effect=RuntimeError('unreadable')):
            report = build_report(self.c, now=self.now)
        codes = support_reports.readiness(report['optimizer'], report['provider'])
        self.assertIsNone(codes['warmupStatus'])
        self.assertIs(codes['identityVerified'], False)
        self.assertIsNone(codes['autopilotPhase'])
        json.dumps(report, allow_nan=False)

    def test_mismatch_stale_future_and_missing_stay_unknown(self):
        self.record()
        self.c.optimizer.live['account'] = 'previous-account'
        self.c.snapshot['at'] = self.now + 900
        self.c.hardware['memoryTotalGB'] = float('nan')
        result = build_report(self.c, True, now=self.now)
        self.assertEqual(result['optimizer']['recentDecisions'], [])
        self.assertFalse(result['optimizer']['scopeMatched'])
        self.assertFalse(result['optimizer']['identityVerified'])
        self.assertIsNone(result['sources']['collector']['sampleAgeSeconds'])
        self.assertIsNone(result['hardware']['memoryTotalGB'])
        self.assertFalse(result['earnings']['available'])
        json.dumps(result, allow_nan=False)

    def test_changed_account_during_capture_is_not_exported(self):
        original = self.c.network.snapshot

        def changed():
            self.c.account = 'new-owner'
            return original()

        with patch.object(self.c.network, 'snapshot', changed):
            with self.assertRaisesRegex(ValueError, 'Account changed'):
                build_report(self.c, now=self.now)

    def test_large_history_is_bounded_and_read_only(self):
        for i in range(70):
            self.c.optimizer.store.event(
                self.c.account,
                'private-device-id',
                self.now - i,
                'failed',
                'gpt-oss-20b',
                'private detail ' + str(i),
                3,
            )
        before = self.c.history.db.total_changes
        result = build_report(self.c, now=self.now)
        self.assertEqual(before, self.c.history.db.total_changes)
        self.assertEqual(len(result['optimizer']['recentEvents']), 40)
        self.assertTrue(result['optimizer']['eventsTruncated'])
        self.assertLess(len(json.dumps(result).encode()), MAX_BYTES)
        self.assertIsNone(self.c.optimizer.state.get('pending'))

    def test_timeline_is_empty_when_nothing_has_happened(self):
        self.assertEqual(build_report(self.c, now=self.now)['timeline'], [])

    def test_timeline_lists_recent_activity_newest_first_and_names_models_by_alias(self):
        self.emit_at(300, 'mode.change', **{'from': 'on', 'to': 'off', 'why': 'user-off'})
        self.emit_at(
            200,
            'pick.received',
            model='gemma-4-26b-qat-4bit',
            confirm=True,
            req='83DF8202-1111-2222-3333-444455556666',
            **{'from': 'phone'},
        )
        self.emit_at(
            100,
            'darkbloom.cmd',
            kind='restart-force',
            why='drain-timeout',
            model='Qwen3.5-9B',
            result='ok',
            seconds=4,
        )
        result = build_report(self.c, now=self.now)
        alias = result['provider']['model']['alias']
        events = result['timeline']
        self.assertEqual(
            [(item['event'], item['ageSeconds']) for item in events],
            [('darkbloom.cmd', 100), ('pick.received', 200), ('mode.change', 300)],
        )
        self.assertEqual(events[2]['fields'], {'from': 'on', 'to': 'off', 'why': 'user-off'})
        # The provider's model is the pick's model: one alias, with its family and size.
        self.assertEqual(
            events[1]['fields'],
            {'model': alias + '-Gemma-26B', 'from': 'phone', 'confirm': 'yes', 'req': '83df8202'},
        )
        other = events[0]['fields'].pop('model')
        self.assertRegex(other, r'^model-\d+-Qwen-9B$')
        self.assertNotEqual(other[: other.index('-Qwen')], alias)
        self.assertEqual(
            events[0]['fields'],
            {'kind': 'restart-force', 'why': 'drain-timeout', 'result': 'ok', 'seconds': 4},
        )
        encoded = json.dumps(result)
        for secret in ['gemma-4-26b-qat-4bit', 'Qwen3.5-9B', '83DF8202', '83df8202-1111']:
            self.assertNotIn(secret, encoded)

    def test_timeline_pay_figures_only_come_with_earnings(self):
        self.emit_at(100, 'manager.weigh', model='Qwen3.5-9B', pay=18, ratio=180)
        self.emit_at(90, 'estimate.input', model='Qwen3.5-9B', source='own', rate=42, cents=125)
        plain = build_report(self.c, now=self.now)['timeline']
        self.assertEqual(
            [sorted(item['fields']) for item in plain],
            [['model', 'rate', 'source'], ['model', 'ratio']],
        )
        full = build_report(self.c, include_earnings=True, now=self.now)['timeline']
        self.assertEqual([item['fields'].get('cents') for item in full], [125, None])
        self.assertEqual([item['fields'].get('pay') for item in full], [None, 18])

    def test_timeline_is_rebuilt_from_a_hand_edited_log_without_copying_its_text(self):
        stamp = time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(self.now - 60))
        lines = [
            stamp + ' mode.change from=on to=off why=user-off',
            stamp
            + ' op.blocked code=timeout why=https://private.ts.net/x?token=DO-NOT-EXPORT'
            + ' action=retry earnings=12.50',
            stamp
            + ' pick.received model=person@example.com from=mac confirm=yes'
            + ' req=/Users/private/DO-NOT-EXPORT',
            stamp + ' op.step step=DO-NOT-EXPORT status=active',
            'DO-NOT-EXPORT is free text that is not an event',
        ]
        (Path(self.tmp.name) / 'events.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
        bloom_events.reset(log_dir=self.tmp.name, clock=lambda: self.event_time)
        result = build_report(self.c, now=self.now)
        self.assertEqual(
            result['timeline'],
            [
                {
                    'event': 'op.step',
                    'ageSeconds': 60,
                    'fields': {'step': 'other', 'status': 'active'},
                },
                {
                    'event': 'pick.received',
                    'ageSeconds': 60,
                    'fields': {'from': 'mac', 'confirm': 'yes'},
                },
                {
                    'event': 'op.blocked',
                    'ageSeconds': 60,
                    'fields': {'code': 'timeout', 'why': 'other', 'action': 'retry'},
                },
                {
                    'event': 'mode.change',
                    'ageSeconds': 60,
                    'fields': {'from': 'on', 'to': 'off', 'why': 'user-off'},
                },
            ],
        )
        encoded = json.dumps(result)
        for secret in ['DO-NOT-EXPORT', 'ts.net', 'person@', '/Users/', 'earnings=', '12.50']:
            self.assertNotIn(secret, encoded)

    def test_timeline_keeps_only_what_the_dashboard_accepts(self):
        items = [
            {
                'event': 'op.blocked',
                'ageSeconds': 5,
                'fields': {
                    'code': 'timeout',
                    'why': 'https://private.ts.net/x',
                    'action': 'retry',
                    'extra': 'unlisted',
                },
            },
            {'event': 'mystery.event', 'ageSeconds': 6, 'fields': {}},
            {'event': 'op.step', 'ageSeconds': -1, 'fields': {'step': 'drain'}},
            {'event': 'op.step', 'ageSeconds': float('nan'), 'fields': {'step': 'drain'}},
            {'event': 'op.step', 'ageSeconds': True, 'fields': {'step': 'drain'}},
            {'event': 'op.step', 'ageSeconds': 7, 'fields': 'drain'},
            {
                'event': 'op.wait',
                'ageSeconds': 8,
                'fields': {
                    'step': 'drain',
                    'waited': -3,
                    'running': float('nan'),
                    'waiting': True,
                    'admission': 'a' * 65,
                },
            },
            {
                'event': 'pick.received',
                'ageSeconds': 9,
                'fields': {'model': 12, 'from': 'mac', 'confirm': 'yes', 'req': 'x' * 20},
            },
            {
                'event': 'pick.done',
                'ageSeconds': 10,
                'fields': {'model': 'm' * 2000, 'status': 'completed'},
            },
            {
                'event': 'service.state',
                'ageSeconds': 11,
                'fields': {'loaded': 'yes', 'model': 'DO-NOT-EXPORT private name'},
            },
            'not an event',
            None,
        ]
        with patch.object(bloom_events, 'report_events', return_value=items):
            result = diagnostics.timeline(Models(), self.now)
        self.assertEqual(
            result,
            [
                {'event': 'op.blocked', 'ageSeconds': 5, 'fields': {'code': 'timeout', 'action': 'retry'}},
                {'event': 'op.wait', 'ageSeconds': 8, 'fields': {'step': 'drain'}},
                {'event': 'pick.received', 'ageSeconds': 9, 'fields': {'from': 'mac', 'confirm': 'yes'}},
                {'event': 'pick.done', 'ageSeconds': 10, 'fields': {'status': 'completed'}},
                # A model is only ever its alias, family and size, whatever its name held.
                {
                    'event': 'service.state',
                    'ageSeconds': 11,
                    'fields': {'loaded': 'yes', 'model': 'model-1-Other'},
                },
            ],
        )
        self.assertNotIn('DO-NOT-EXPORT', json.dumps(result))

    def test_timeline_is_trimmed_from_the_oldest_end_to_fit_the_size_limit(self):
        events = [
            {'event': 'op.step', 'ageSeconds': n * 10, 'fields': {'step': 'drain', 'status': 'active'}}
            for n in range(10)
        ]
        base = len(json.dumps({'note': 'x' * 100, 'timeline': []}, allow_nan=False).encode())
        sizes = [len(json.dumps(item, allow_nan=False).encode()) + 2 for item in events]
        for kept, limit in [
            (10, base + sum(sizes)),
            (4, base + sum(sizes[:4])),
            (0, base + sizes[0] - 1),
            (0, base - 1),
        ]:
            with self.subTest(kept=kept):
                report = {'note': 'x' * 100, 'timeline': list(events)}
                with patch.object(diagnostics, 'MAX_BYTES', limit):
                    fit_timeline(report)
                self.assertEqual(report['timeline'], events[:kept])

    def test_a_report_that_cannot_be_measured_goes_out_without_a_timeline(self):
        events = [{'event': 'op.step', 'ageSeconds': 10, 'fields': {'step': 'drain', 'status': 'active'}}]
        for name, odd in (('nan', float('nan')), ('object', object())):
            with self.subTest(name):
                report = {'odd': odd, 'timeline': list(events)}
                fit_timeline(report)
                self.assertEqual(report['timeline'], [])
                self.assertIs(report['odd'], odd)

    def test_a_full_ring_gives_the_newest_200_events_inside_the_size_limit(self):
        for n in range(300):
            self.emit_at(
                300 - n,
                'request.watch',
                model='gemma-4-26b-qat-4bit',
                running=1,
                waiting=0,
                oldest=n,
                gpu=96,
                finished=0,
                admission='open',
            )
        result = build_report(self.c, now=self.now)
        self.assertEqual(len(result['timeline']), 200)
        self.assertEqual(result['timeline'][0]['fields']['oldest'], 299)
        self.assertEqual(result['timeline'][-1]['fields']['oldest'], 100)
        self.assertLess(len(json.dumps(result, allow_nan=False).encode()), MAX_BYTES)

    def test_a_failure_reading_the_timeline_never_stops_the_report(self):
        with patch.object(bloom_events, 'report_events', side_effect=RuntimeError('boom')):
            result = build_report(self.c, now=self.now)
        self.assertEqual(result['timeline'], [])
        self.assertEqual(result['provider']['model']['family'], 'Gemma')

    def test_recent_warnings_hold_the_newest_thirty(self):
        warnings = [
            {
                'at': self.now - (40 - n),
                'level': 'warning',
                'source': 'bloom.test',
                'message': 'warning %d' % n,
                'error': None,
            }
            for n in range(40)
        ]
        with patch.object(bloom_log, 'recent_warnings', return_value=warnings):
            result = build_report(self.c, now=self.now)
        self.assertEqual(WARNINGS, 30)
        self.assertEqual(
            [item['message'] for item in result['recentWarnings']],
            ['warning %d' % n for n in range(10, 40)],
        )


class TimelineContractTests(unittest.TestCase):
    """The report's timeline and the dashboard's checks (lib/support-report.ts) read the same
    tables: a word the Mac app writes must be one the dashboard accepts."""

    source = (Path(__file__).resolve().parent.parent / 'lib' / 'support-report.ts').read_text(
        encoding='utf-8'
    )

    def table(self, name):
        body = re.search(
            r'export const %s: Record<string, readonly string\[\]> = \{(.*?)\n\};' % name,
            self.source,
            re.S,
        ).group(1)
        return {
            event: re.findall(r"'([^']+)'", names)
            for event, names in re.findall(r"'([a-z.]+)':\s*\[(.*?)\]", body, re.S)
        }

    def pattern(self, name):
        found = re.search(r'const %s =\s*/\^(.*?)\$/;' % name, self.source, re.S)
        self.assertIsNotNone(found, name)
        return found.group(1)

    def test_events_and_their_fields_match(self):
        self.assertEqual(
            {event: list(names) for event, names in bloom_events.EVENTS.items()},
            self.table('timelineEvents'),
        )

    def test_model_fields_match(self):
        self.assertEqual(
            {event: list(names) for event, names in bloom_events.MODEL_FIELDS.items() if names},
            self.table('timelineModelFields'),
        )

    def test_the_event_limit_matches(self):
        limit = re.search(r'export const timelineMax = (\d+);', self.source).group(1)
        self.assertEqual(diagnostics.TIMELINE_EVENTS, int(limit))

    def test_the_word_rule_matches(self):
        self.assertEqual(diagnostics.TIMELINE_WORD.pattern, self.pattern('timelineWord'))

    def test_every_word_the_log_can_carry_passes_the_dashboard_rule(self):
        refused = [
            word
            for words in bloom_events.ENUMS.values()
            for word in words
            if diagnostics.timeline_value(word) != word
        ]
        self.assertEqual(refused, [])

    def test_a_model_label_is_one_the_dashboard_accepts(self):
        accepted = re.compile(self.pattern('timelineModel'))
        models = Models()
        for name in [
            'gemma-4-26b-qat-4bit',
            'Gemma-3-12B',
            'gpt-oss-20b',
            'Qwen3.5-9B',
            'nvidia-nemotron-3-nano-30b',
            'Llama-3.1-8B-Instruct',
            'mlx-community/Qwen3.5-9B-4bit',
            'mystery',
        ]:
            label = diagnostics.timeline_model(models, name)
            self.assertRegex(label, accepted)
            self.assertNotIn(name, label)


class DiagnosticsHTTPTests(unittest.TestCase):
    setUp = test_remote.RemoteHTTPTests.setUp
    tearDown = test_remote.RemoteHTTPTests.tearDown
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def test_owner_origin_action_and_body_are_required_and_get_cannot_export(self):
        path = '/api/diagnostics/preview'
        body = b'{"includeEarnings":false}'
        local = {'Content-Type': 'application/json', 'X-Bloom-Action': 'diagnostics'}
        remote = {**local, **self.headers, 'Origin': 'https://' + test_remote.HOST + ':8443'}
        for change in (
            {'Origin': 'null'},
            {'Origin': 'https://evil.example'},
            {'Tailscale-User-Login': 'other@example.com'},
            {'X-Bloom-Action': 'optimizer'},
            {'Sec-Fetch-Site': 'cross-site'},
        ):
            self.denied(self.phone, path, {**remote, **change}, body)
        for key in ('Origin', 'Tailscale-User-Login', 'X-Bloom-Action'):
            self.denied(self.phone, path, {k: v for k, v in remote.items() if k != key}, body)
        self.denied(self.local, path, {'Content-Type': 'application/json'}, body)
        for payload in (
            b'{}',
            b'null',
            b'[]',
            b'{"includeEarnings":1}',
            b'{"includeEarnings":false,"account":"foreign"}',
            b' ' * 257,
        ):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.read(self.local, path, local, payload)
            self.assertEqual(error.exception.code, 400)
        for server, headers in ((self.local, local), (self.phone, remote)):
            with self.read(server, path, headers, body) as response:
                report = json.load(response)
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
                self.assertEqual(report['schema'], 'bloom-diagnostics-v1')
                self.assertNotIn('earnings', report)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.read(self.local, path)
        self.assertEqual(error.exception.code, 404)


if __name__ == '__main__':
    unittest.main()
