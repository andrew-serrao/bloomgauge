"""Synthetic explicit-consent reporting tests; all outbound transport is mocked."""

import copy
import http.client
import io
import json
import re
from pathlib import Path
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

import support_reports as reports
from collector import Collector, Handler, ThreadingHTTPServer
from remote import Remote


INPUT = {'category': 'manual', 'context': 'help', 'description': '', 'contact': ''}
SENSITIVE = 'private@example.invalid /Users/private https://private.ts.net/token=PRIVATE'


def captured():
    return {
        'app': {'version': '1.36.7', 'macOS': '26.6.2'},
        'hardware': {'chip': 'Apple M1 Ultra', 'memoryTotalGB': 128, 'private': SENSITIVE},
        'provider': {'online': True, 'version': '0.9.6', 'model': SENSITIVE},
        'optimizer': {
            'mode': 'demand',
            'status': 'warming',
            'recentEvents': [SENSITIVE],
            'lastSwitchFailure': {
                'code': 'readiness-timeout',
                'recoveryCode': 'idle-not-verified',
                'detail': SENSITIVE,
            },
        },
        'sources': {
            'earnings': {'status': 'error', 'errorCategory': 'authentication', 'raw': SENSITIVE},
            'monitor': {'status': 'ok', 'errorCategory': None},
            'network': {'status': 'stale'},
        },
        'earnings': {'usd': 45.879123},
        'account': SENSITIVE,
        'license': SENSITIVE,
        'rawLog': SENSITIVE,
    }


class SupportTests(unittest.TestCase):
    def setUp(self):
        self.now = 1790000000
        self.clock = 1000
        self.calls = []
        self.source = captured()
        self.capture = Mock(side_effect=lambda remote: copy.deepcopy(self.source))
        self.shadow_field = None  # what the shadow loop's report_field() gives (G11)
        self.update_field = None  # what NativeUpdateState.report_field() gives (beta 51)
        self.timing_field = None  # what NativeUpdateState.timing_field() gives (beta 57)
        self.reporter = reports.SupportReports(
            None,
            transport=self.transport,
            now=lambda: self.now,
            monotonic=lambda: self.clock,
            capture=self.capture,
            shadow=lambda: copy.deepcopy(self.shadow_field),
            updates=lambda: copy.deepcopy(self.update_field),
            update_timing=lambda: copy.deepcopy(self.timing_field),
        )

    def transport(self, url, body, headers, timeout):
        self.calls.append((url, body, headers, timeout))
        return 200, {'status': 'sent', 'reportId': json.loads(body)['id']}

    def preview(self, data=None, remote=False):
        return self.reporter.preview(INPUT if data is None else data, remote)

    @staticmethod
    def consent(preview):
        return {
            'reportId': preview['report']['id'],
            'reviewToken': preview['reviewToken'],
            'confirmed': True,
        }

    def error(self, expected, callback):
        with self.assertRaises(reports.SupportError) as result:
            callback()
        self.assertEqual(result.exception.status, expected)
        self.assertNotIn(SENSITIVE, str(result.exception))
        return result.exception

    def test_initialization_and_preview_never_send_or_create_persistent_state(self):
        self.assertEqual(self.calls, [])
        self.assertEqual(self.reporter.previews, {})
        preview = self.preview()
        self.capture.assert_called_once_with(False)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.reporter.submissions, [])
        self.assertRegex(preview['report']['id'], r'^[0-9a-f]{32}$')
        self.assertRegex(preview['reviewToken'], r'^[0-9a-f]{64}$')

    def test_coarse_allowlist_excludes_earnings_identifiers_logs_and_urls(self):
        preview = self.preview()
        report = preview['report']
        self.assertEqual(
            set(report),
            {
                'schema',
                'id',
                'generatedAt',
                'appVersion',
                'surface',
                'category',
                'context',
                'description',
                'contact',
                'diagnostics',
            },
        )
        diag = report['diagnostics']
        self.assertEqual(
            set(diag),
            {
                'available',
                'osMajor',
                'chipFamily',
                'memoryBand',
                'providerOnline',
                'providerVersion',
                'optimizerMode',
                'optimizerStrategy',
                'optimizerStatus',
                'failureCode',
                'recoveryCode',
                'sources',
                'warmupStatus',
                'pendingModel',
                'requestedModel',
                'identityVerified',
                'autopilotPhase',
                'advertisedCount',
            },
        )
        self.assertEqual(
            (diag['chipFamily'], diag['osMajor'], diag['memoryBand']), ('M1 Ultra', 26, '65-128')
        )
        self.assertEqual(diag['failureCode'], 'readiness-timeout')
        self.assertEqual(
            diag['sources'][0], {'name': 'earnings', 'status': 'error', 'error': 'authentication'}
        )
        encoded = json.dumps(report)
        for secret in (
            SENSITIVE,
            '45.879123',
            'private.ts.net',
            'license',
            'rawLog',
            'recentEvents',
        ):
            self.assertNotIn(secret, encoded)
        self.assertEqual(report['contact'], '')
        self.assertEqual(report['description'], '')

    def readiness(self, optimizer=None, provider=None):
        self.source['optimizer'] = {**self.source['optimizer'], **(optimizer or {})}
        self.source['provider'] = {**self.source['provider'], **(provider or {})}
        self.reporter.previews.clear()  # many previews in one test; the limit has its own
        diag = self.preview()['report']['diagnostics']
        return {key: diag[key] for key in reports.READINESS_KEYS}

    def test_readiness_codes_map_onto_the_sites_exact_sets(self):
        """B57 (Oct 8): six codes the site accepts exactly (BK Release); anything else maps to
        null, or 'unknown' for the Autopilot phase, so a report is never rejected."""
        for status in ('ready', 'waiting', 'warming', 'cold', 'failed'):
            with self.subTest(status=status):
                value = self.readiness({'warmupStatus': status, 'warmupCurrentSession': True})
                self.assertEqual(value['warmupStatus'], status)
                # A result for another provider session says nothing about this one.
                value = self.readiness({'warmupStatus': status, 'warmupCurrentSession': False})
                self.assertIsNone(value['warmupStatus'])
        for status in ('unknown', 'optimizing', 'paused', '', None, 3, ['ready']):
            with self.subTest(status=status):
                value = self.readiness({'warmupStatus': status, 'warmupCurrentSession': True})
                self.assertIsNone(value['warmupStatus'])
        for pending, requested, expected in (
            (True, {'alias': 'model-1', 'family': 'Gemma'}, (True, True)),
            ({'model': SENSITIVE}, None, (False, False)),  # build_report sends a bool
            (None, None, (False, False)),
            (True, SENSITIVE, (True, True)),
            ('yes', 0, (False, False)),
        ):
            with self.subTest(pending=pending, requested=requested):
                value = self.readiness({'pendingCommand': pending, 'requestedModel': requested})
                self.assertEqual((value['pendingModel'], value['requestedModel']), expected)
        for identity, session, expected in (
            (True, True, True),
            (True, False, False),
            (False, True, False),
            (None, True, None),
            (True, None, None),
            ('true', True, None),
        ):
            with self.subTest(identity=identity, session=session):
                value = self.readiness(
                    {'identityVerified': identity, 'identityCurrentSession': session}
                )
                self.assertIs(value['identityVerified'], expected)
        for phase in reports.AUTOPILOT_PHASES:
            with self.subTest(phase=phase):
                self.assertEqual(self.readiness({'autopilotPhase': phase})['autopilotPhase'], phase)
        for phase, expected in (('waiting_inventory', 'unknown'), ('lease', 'unknown'), ('', 'unknown'), (None, None), (1, None)):
            with self.subTest(phase=phase):
                self.assertEqual(
                    self.readiness({'autopilotPhase': phase})['autopilotPhase'], expected
                )
        for count, expected in ((None, '0'), (0, '0'), (1, '1'), (2, '2'), (3, '3+'), (40, '3+'), (-1, '0'), (1.0, '0'), (True, '0')):
            with self.subTest(count=count):
                value = self.readiness(provider={'selectedModelCount': count})
                self.assertEqual(value['advertisedCount'], expected)
        # Never a model name, whatever the capture holds.
        self.readiness({'requestedModel': SENSITIVE, 'autopilotPhase': SENSITIVE, 'warmupStatus': SENSITIVE})
        self.reporter.previews.clear()
        self.assertNotIn(SENSITIVE, json.dumps(self.preview()['report']))

    def test_readiness_codes_without_a_capture_are_the_unknown_values(self):
        self.capture.side_effect = RuntimeError(SENSITIVE)
        diag = self.preview()['report']['diagnostics']
        self.assertEqual(
            {key: diag[key] for key in reports.READINESS_KEYS},
            {
                'warmupStatus': None,
                'pendingModel': False,
                'requestedModel': False,
                'identityVerified': None,
                'autopilotPhase': None,
                'advertisedCount': '0',
            },
        )

    def test_readiness_codes_are_always_sent_never_dropped_for_an_older_site(self):
        # The site accepts them (live Oct 8): the 400 fallback drops only OPTIONAL fields.
        self.assertFalse(set(reports.READINESS_KEYS) & set(reports.OPTIONAL))
        preview = self.preview()
        entry = self.reporter.previews[preview['report']['id']]
        legacy = json.loads(entry['legacyBody'])
        for key in reports.READINESS_KEYS:
            self.assertIn(key, legacy['diagnostics'])

    def test_malformed_diagnostic_fields_cannot_escape_projection(self):
        self.source = {
            key: {nested: SENSITIVE for nested in value} if isinstance(value, dict) else value
            for key, value in self.source.items()
        }
        diag = self.preview()['report']['diagnostics']
        self.assertNotIn(SENSITIVE, json.dumps(diag))
        self.assertEqual(diag['osMajor'], 0)
        self.assertEqual(diag['chipFamily'], 'Other')
        self.assertEqual(diag['memoryBand'], 'unknown')
        self.assertIsNone(diag['providerOnline'])
        self.assertEqual(diag['failureCode'], 'none')

    def test_switch_failures_older_than_a_day_are_not_reported(self):
        failure = self.source['optimizer']['lastSwitchFailure']
        failure['ageSeconds'] = 86000
        self.assertEqual(
            self.preview()['report']['diagnostics']['failureCode'], 'readiness-timeout'
        )
        failure['ageSeconds'] = 90000
        diag = self.preview()['report']['diagnostics']
        self.assertEqual((diag['failureCode'], diag['recoveryCode']), ('none', 'none'))

    def test_capture_failure_still_produces_reviewable_unknown_diagnostics(self):
        self.capture.side_effect = RuntimeError(SENSITIVE)
        result = self.preview()['report']
        self.assertFalse(result['diagnostics']['available'])
        self.assertIsNone(result['diagnostics']['providerOnline'])
        self.assertEqual(result['diagnostics']['failureCode'], 'unknown')
        self.assertNotIn(SENSITIVE, json.dumps(result))
        self.assertEqual(self.calls, [])

    def test_typed_diagnostics_ranges_and_future_chips(self):
        for raw, expected in (
            (16, 'up-to-16'),
            (24, '17-32'),
            (48, '33-64'),
            (128, '65-128'),
            (256, 'over-128'),
            (float('inf'), 'unknown'),
            (True, 'unknown'),
            (-1, 'unknown'),
        ):
            with self.subTest(memory=raw):
                self.assertEqual(
                    reports.summary({'hardware': {'memoryTotalGB': raw}})['memoryBand'], expected
                )
        self.assertEqual(
            reports.summary({'hardware': {'chip': 'Apple M12 Max'}})['chipFamily'], 'M12 Max'
        )
        self.assertEqual(reports.summary({'provider': {'online': 1}})['providerOnline'], None)

    def test_preview_inputs_exact_typed_and_bounded(self):
        bad = [
            None,
            [],
            {},
            {**INPUT, 'earnings': True},
            {**INPUT, 'diagnostics': captured()},
            {**INPUT, 'category': 'unknown'},
            {**INPUT, 'category': {}},
            {**INPUT, 'context': None},
            {**INPUT, 'description': False},
            {**INPUT, 'description': 'a' * 2001},
            {**INPUT, 'contact': 'a' * 255},
            {**INPUT, 'contact': 'x\ny'},
            {**INPUT, 'description': '\x00'},
            {**INPUT, 'description': '\ud800'},
        ]
        for value in bad:
            with self.subTest(value=str(value)[:70]), self.assertRaises((ValueError, UnicodeError)):
                self.reporter.preview(value)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.capture.call_count, 0)

    def test_only_deliberate_user_text_is_preserved_and_unicode_fits(self):
        preview = self.preview({**INPUT, 'description': '👩' * 2000, 'contact': SENSITIVE})
        self.assertEqual(preview['report']['description'], '👩' * 2000)
        self.assertEqual(preview['report']['contact'], SENSITIVE)
        self.reporter.send(self.consent(preview))
        self.assertLessEqual(len(self.calls[0][1]), reports.MAX_BYTES)

    def test_frozen_review_not_later_state_or_changed_preview_is_sent(self):
        preview = self.preview()
        expected = copy.deepcopy(preview['report'])
        self.source['optimizer']['status'] = 'ready'
        preview['report']['diagnostics']['failureCode'] = SENSITIVE
        preview['report']['description'] = 'edited without new preview'
        result = self.reporter.send(self.consent(preview))
        self.assertEqual(result, {'status': 'sent', 'reportId': expected['id']})
        url, body, headers, timeout = self.calls[0]
        self.assertEqual(json.loads(body), expected)
        self.assertEqual(url, reports.ENDPOINT)
        self.assertEqual(timeout, 15)
        self.assertNotEqual(headers['Authorization'], 'Bearer ' + preview['reviewToken'])
        self.assertEqual(self.capture.call_count, 1)

    def test_strategy_is_reported_and_an_older_site_gets_the_report_without_it(self):
        self.source['optimizer']['strategy'] = 'manager'
        preview = self.preview()
        self.assertEqual(preview['report']['diagnostics']['optimizerStrategy'], 'manager')
        replies = [(400, None), (200, None)]

        def older_site(url, body, headers, timeout):
            self.calls.append((url, body, headers, timeout))
            status, _ = replies.pop(0)
            report = json.loads(body)
            return status, ({'status': 'sent', 'reportId': report['id']} if status == 200 else None)

        self.reporter.transport = older_site
        self.assertEqual(self.reporter.send(self.consent(preview))['status'], 'sent')
        full, legacy = (json.loads(call[1]) for call in self.calls)
        self.assertEqual(full, preview['report'])
        self.assertNotIn('optimizerStrategy', legacy['diagnostics'])
        full['diagnostics'].pop('optimizerStrategy')
        self.assertEqual(legacy, full)
        self.assertEqual(self.calls[0][2], self.calls[1][2])
        # A retry would resend what the site may have stored, not the refused body.
        entry = self.reporter.previews[preview['report']['id']]
        self.assertEqual(json.loads(entry['body']), legacy)
        self.assertIsNone(entry['legacyBody'])

    @staticmethod
    def shadow():
        """The Guardian shadow loop's counts (G11), as guardian_shadow.report_field makes them."""
        return {
            'v': 'g11.1',
            'on': True,
            'days': 3,
            'steps': 17280,
            'agree': 4,
            'timing': 1,
            'shadowOnly': 2,
            'liveOnly': 1,
            'different': 0,
            'excluded': 5,
            'top': [['health.dark', 2], ['gate.outage', 1]],
            'p99ms': 12,
            'autoOff': False,
        }

    def test_shadow_counts_ride_along_and_an_older_site_gets_the_report_without_them(self):
        """G11's counts (private builds; Andrew, Sep 29) go only inside a report being sent. A
        site whose exact schema predates them answers 400: the same report goes once more
        without that one field, keeping optimizerStrategy, which the site already accepts."""
        self.source['optimizer']['strategy'] = 'manager'
        self.shadow_field = self.shadow()
        preview = self.preview()
        diagnostics = preview['report']['diagnostics']
        self.assertEqual(diagnostics['guardianShadow'], self.shadow())
        replies = [(400, None), (200, None)]

        def older_site(url, body, headers, timeout):
            self.calls.append((url, body, headers, timeout))
            status, _ = replies.pop(0)
            report = json.loads(body)
            return status, ({'status': 'sent', 'reportId': report['id']} if status == 200 else None)

        self.reporter.transport = older_site
        self.assertEqual(self.reporter.send(self.consent(preview))['status'], 'sent')
        full, legacy = (json.loads(call[1]) for call in self.calls)
        self.assertEqual(full, preview['report'])
        self.assertNotIn('guardianShadow', legacy['diagnostics'])
        self.assertEqual(legacy['diagnostics']['optimizerStrategy'], 'manager')
        full['diagnostics'].pop('guardianShadow')
        self.assertEqual(legacy, full)
        self.assertEqual(self.calls[0][2], self.calls[1][2])  # one report: same id and secret

    def test_shadow_counts_of_any_other_shape_are_left_out(self):
        self.assertEqual(reports.shadow_field(self.shadow()), self.shadow())
        for change in (
            {'model': 'gemma-4-26b'},
            {'top': [['/Users/private', 1]]},
            {'top': [['Provider-1F2E', 1]]},
            {'top': [['health.dark', 1], ['health.dark', 2]]},
            {'top': [['health.' + c, 1] for c in 'abcdef']},
            {'top': [['health.dark', 0]]},
            {'days': 31},
            {'steps': -1},
            {'steps': 1.5},
            {'agree': True},
            {'liveOnly': 1_000_001},
            {'p99ms': 60001},
            {'v': 'g12.1'},
            {'on': 1},
        ):
            with self.subTest(change=change):
                self.reporter.previews.clear()  # at most MAX_PREVIEWS open at once
                self.shadow_field = {**self.shadow(), **change}
                self.assertIsNone(reports.shadow_field(self.shadow_field))
                self.assertNotIn('guardianShadow', self.preview()['report']['diagnostics'])
        self.shadow_field = SENSITIVE
        self.assertNotIn(SENSITIVE, json.dumps(self.preview()))

    def test_no_shadow_counts_while_reports_cannot_be_sent(self):
        off = reports.SupportReports(
            None, network_enabled=False, capture=self.capture, shadow=self.shadow
        )
        self.assertNotIn('guardianShadow', off.preview(INPUT)['report']['diagnostics'])
        self.assertNotIn('guardianShadow', self.preview()['report']['diagnostics'])

    def test_shadow_counts_only_in_a_report_reviewed_on_the_mac(self):
        """Review S5: G11's counts are built for the problem report alone. A report started on
        the phone leaves them out (its review sheet shows on the phone), and a count that found
        its way into the diagnostics capture is never forwarded; a loop that fails adds none."""
        self.shadow_field = self.shadow()
        self.assertIn('guardianShadow', self.preview()['report']['diagnostics'])
        self.assertNotIn('guardianShadow', self.preview(remote=True)['report']['diagnostics'])
        self.shadow_field = None
        self.source['guardianShadow'] = self.shadow()
        self.assertNotIn('guardianShadow', self.preview()['report']['diagnostics'])

        def broken():
            raise RuntimeError('the shadow loop failed')

        self.reporter.shadow = broken
        self.assertNotIn('guardianShadow', self.preview()['report']['diagnostics'])

    def test_the_default_source_is_the_collectors_shadow_loop(self):
        self.assertIsNone(reports.shadow_report(None))
        self.assertIsNone(reports.shadow_report(SimpleNamespace(guardian_shadow=None)))
        loop = SimpleNamespace(report_field=self.shadow)
        collector = SimpleNamespace(guardian_shadow=loop)
        self.assertEqual(reports.shadow_report(collector), self.shadow())
        loop.report_field = lambda: {**self.shadow(), 'model': 'gemma-4-26b'}
        self.assertIsNone(reports.shadow_report(collector))
        loop.report_field = lambda: 1 / 0
        self.assertIsNone(reports.shadow_report(collector))

    ACTION = {**INPUT, 'category': 'action', 'context': 'models'}

    def test_action_reason_rides_only_on_an_action_report(self):
        """Oct 1: an action report says why its request failed (diagnostics.actionReason, the
        site's list). The site rejects the whole report for the key on any other category, so
        it is refused here, and a report that wasn't asked for one never has it."""
        for reason in sorted(reports.ACTION_REASONS):
            with self.subTest(reason=reason):
                self.reporter.previews.clear()
                diag = self.preview({**self.ACTION, 'actionReason': reason})['report'][
                    'diagnostics'
                ]
                self.assertEqual(diag['actionReason'], reason)
        # An automatic report may carry one too (its limit is checked as before).
        self.reporter.previews.clear()
        with patch.object(self.reporter, '_auto_allowed', return_value=True):
            automatic = self.preview({**self.ACTION, 'actionReason': 'timeout', 'automatic': True})
        self.assertEqual(automatic['report']['diagnostics']['actionReason'], 'timeout')
        for category in sorted(reports.CATEGORIES):
            with self.subTest(category=category):
                self.reporter.previews.clear()
                data = {**INPUT, 'category': category, 'context': 'models'}
                self.assertNotIn('actionReason', self.preview(data)['report']['diagnostics'])
                if category != 'action':
                    with self.assertRaises(ValueError):
                        self.preview({**data, 'actionReason': 'timeout'})
        for bad in ('bogus', '', None, 1, ['timeout'], 'TIMEOUT'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.preview({**self.ACTION, 'actionReason': bad})
        # The diagnostics capture can't add one either.
        self.reporter.previews.clear()
        self.source['actionReason'] = 'timeout'
        self.source['optimizer']['actionReason'] = 'timeout'
        self.assertNotIn('actionReason', self.preview(self.ACTION)['report']['diagnostics'])

    def test_action_reason_survives_a_failed_capture(self):
        self.capture.side_effect = RuntimeError(SENSITIVE)
        diag = self.preview({**self.ACTION, 'actionReason': 'server-error'})['report']
        diag = diag['diagnostics']
        self.assertFalse(diag['available'])
        self.assertEqual(diag['actionReason'], 'server-error')

    def older_site(self, replies):
        def transport(url, body, headers, timeout):
            self.calls.append((url, body, headers, timeout))
            status = replies.pop(0)
            report = json.loads(body)
            return status, ({'status': 'sent', 'reportId': report['id']} if status == 200 else None)

        return transport

    def test_a_site_without_action_reason_gets_the_report_without_it(self):
        self.source['optimizer']['strategy'] = 'manager'
        preview = self.preview({**self.ACTION, 'actionReason': 'timeout'})
        self.reporter.transport = self.older_site([400, 200])
        self.assertEqual(self.reporter.send(self.consent(preview))['status'], 'sent')
        full, legacy = (json.loads(call[1]) for call in self.calls)
        self.assertEqual(full, preview['report'])
        self.assertNotIn('actionReason', legacy['diagnostics'])
        self.assertEqual(legacy['diagnostics']['optimizerStrategy'], 'manager')
        full['diagnostics'].pop('actionReason')
        self.assertEqual(legacy, full)

    def test_with_shadow_counts_the_fallback_keeps_the_action_reason(self):
        """The site lists actionReason but not guardianShadow yet: a 400 for both drops the
        shadow loop's counts and keeps the reason."""
        self.source['optimizer']['strategy'] = 'manager'
        self.shadow_field = self.shadow()
        preview = self.preview({**self.ACTION, 'actionReason': 'incomplete'})
        self.reporter.transport = self.older_site([400, 200])
        self.assertEqual(self.reporter.send(self.consent(preview))['status'], 'sent')
        legacy = json.loads(self.calls[1][1])
        self.assertNotIn('guardianShadow', legacy['diagnostics'])
        self.assertEqual(legacy['diagnostics']['actionReason'], 'incomplete')
        self.assertEqual(legacy['diagnostics']['optimizerStrategy'], 'manager')

    @staticmethod
    def update():
        """The app's update state, as update_guard.NativeUpdateState.report_field makes it."""
        return {
            'status': 'ready-to-install',
            'automatic': True,
            'waitingHours': 31,
            'lastRefusal': 'model-switch',
            'refusals': 12,
            'location': 'applications',
        }

    def test_update_state_rides_along_on_both_surfaces(self):
        """Beta 51: a report says why an update hasn't installed. Codes, a switch and two
        bounded counts; the phone's report is about the same Mac, so it has them too."""
        self.update_field = self.update()
        for remote in (False, True):
            with self.subTest(remote=remote):
                diagnostics = self.preview(remote=remote)['report']['diagnostics']
                self.assertEqual(diagnostics['updateState'], self.update())
        self.update_field = {**self.update(), 'waitingHours': None, 'lastRefusal': 'none'}
        self.assertEqual(
            self.preview()['report']['diagnostics']['updateState'], self.update_field
        )
        # None (an app without updates, or one that hasn't told the collector): no key.
        self.update_field = None
        self.assertNotIn('updateState', self.preview()['report']['diagnostics'])

    def test_update_state_of_any_other_shape_is_left_out(self):
        self.assertEqual(reports.update_field(self.update()), self.update())
        for change in (
            {'version': '1.36.69'},
            {'status': 'downloading'},
            {'automatic': 'yes'},
            {'waitingHours': -1},
            {'waitingHours': 1.5},
            {'waitingHours': 10_000},
            {'waitingHours': True},
            {'lastRefusal': None},
            {'lastRefusal': 'BloomGauge is switching models'},
            {'refusals': -1},
            {'refusals': 100_001},
            {'location': '/Volumes/BloomGauge'},
        ):
            with self.subTest(change=change):
                self.reporter.previews.clear()
                self.update_field = {**self.update(), **change}
                self.assertIsNone(reports.update_field(self.update_field))
                self.assertNotIn('updateState', self.preview()['report']['diagnostics'])
        missing = self.update()
        del missing['location']
        self.assertIsNone(reports.update_field(missing))
        self.update_field = SENSITIVE
        self.assertNotIn(SENSITIVE, json.dumps(self.preview()))

        def broken():
            raise RuntimeError(SENSITIVE)

        self.reporter.updates = broken
        self.assertNotIn('updateState', self.preview()['report']['diagnostics'])

    def test_the_default_update_source_is_the_collectors_copy_of_the_apps_state(self):
        from update_guard import NativeUpdateState

        self.assertIsNone(reports.update_report(None))
        state = NativeUpdateState(lambda: 1_790_000_000)
        collector = SimpleNamespace(update_state=state)
        self.assertIsNone(reports.update_report(collector))
        state.receive(
            {
                'action': 'state',
                'status': 'blocked',
                'automatic': False,
                'waitingSince': 1_790_000_000 - 50 * 3600,
                'lastRefusal': 'installer-silent',
                'refusals': 3,
                'location': 'disk-image',
                'lastCheck': None,
                'blockingRule': None,
            }
        )
        self.assertEqual(
            reports.update_report(collector),
            {
                'status': 'blocked',
                'automatic': False,
                'waitingHours': 50,
                'lastRefusal': 'installer-silent',
                'refusals': 3,
                'location': 'disk-image',
            },
        )
        state.report_field = lambda now=None: 1 / 0
        self.assertIsNone(reports.update_report(collector))

    def test_a_site_without_update_state_gets_the_report_without_only_that(self):
        """The site's exact schema doesn't list updateState yet: a 400 drops it alone and keeps
        the fields the site knows (guardianShadow, actionReason, optimizerStrategy)."""
        self.source['optimizer']['strategy'] = 'manager'
        self.shadow_field = self.shadow()
        self.update_field = self.update()
        preview = self.preview({**self.ACTION, 'actionReason': 'timeout'})
        self.reporter.transport = self.older_site([400, 200])
        self.assertEqual(self.reporter.send(self.consent(preview))['status'], 'sent')
        full, legacy = (json.loads(call[1]) for call in self.calls)
        self.assertEqual(full, preview['report'])
        self.assertNotIn('updateState', legacy['diagnostics'])
        full['diagnostics'].pop('updateState')
        self.assertEqual(legacy, full)
        self.assertEqual(legacy['diagnostics']['guardianShadow'], self.shadow())
        self.assertEqual(legacy['diagnostics']['actionReason'], 'timeout')
        self.assertEqual(self.calls[0][2], self.calls[1][2])

    SURVEY = [
        {'key': 'PSTR', 'type': 'flt', 'value': 0.0},
        {'key': 'PDTR', 'type': 'flt', 'value': 0.0},
        {'key': 'PD0R', 'type': 'ui32', 'value': 12.0},
        {'key': 'PZD1', 'type': 'ioft', 'value': None},
    ]

    def test_power_survey_rides_along_only_when_the_helper_sent_one(self):
        """Beta 53: a Mac with no power reading says which candidate power keys it has (key,
        SMC type, value), so the next report names the right one. Both surfaces: the phone's
        report is about the same Mac. A Mac that reads power sends no key at all."""
        self.source['hardware']['powerSurvey'] = copy.deepcopy(self.SURVEY)
        for remote in (False, True):
            with self.subTest(remote=remote):
                diagnostics = self.preview(remote=remote)['report']['diagnostics']
                self.assertEqual(diagnostics['powerSurvey'], self.SURVEY)
        self.source['hardware']['powerSurvey'] = []  # no key exists at all: that is news too
        self.assertEqual(self.preview()['report']['diagnostics']['powerSurvey'], [])
        del self.source['hardware']['powerSurvey']
        self.assertNotIn('powerSurvey', self.preview()['report']['diagnostics'])

    def test_power_survey_of_any_other_shape_is_trimmed_to_known_keys_types_and_numbers(self):
        junk = [
            {'key': 'PSTR', 'type': 'flt', 'value': 1e9},
            {'key': 'PD0R', 'type': SENSITIVE, 'value': SENSITIVE},
            {'key': SENSITIVE, 'type': 'flt', 'value': 5.0},
            {'key': 'TC0P', 'type': 'flt', 'value': 40.0},
            {'key': 'PDTR', 'type': 'flt'},
            {'key': 'PMVR', 'type': 'flt', 'value': 3.0, 'extra': SENSITIVE},
            {'key': 'PPBR', 'type': 'sp78', 'value': -2.5},
            {'key': 'PPBR', 'type': 'sp78', 'value': 9.0},  # a key once
            SENSITIVE,
            None,
        ]
        self.source['hardware']['powerSurvey'] = junk
        survey = self.preview()['report']['diagnostics']['powerSurvey']
        self.assertEqual(
            survey,
            [
                {'key': 'PSTR', 'type': 'flt', 'value': None},
                {'key': 'PD0R', 'type': 'other', 'value': None},
                {'key': 'PDTR', 'type': 'flt', 'value': None},
                {'key': 'PMVR', 'type': 'flt', 'value': 3.0},
                {'key': 'PPBR', 'type': 'sp78', 'value': -2.5},
            ],
        )
        self.assertNotIn(SENSITIVE, json.dumps(survey))
        for bad in (SENSITIVE, {'PSTR': 1}, 7, True, None):
            with self.subTest(bad=bad):
                self.source['hardware']['powerSurvey'] = bad
                self.assertNotIn('powerSurvey', self.preview()['report']['diagnostics'])
        too_many = [{'key': 'PSTR', 'type': 'flt', 'value': 1.0}] * 200
        self.assertEqual(len(reports.diagnostics.power_survey(too_many)), 1)

    def test_a_full_survey_stays_well_inside_the_report_size_limit(self):
        self.source['hardware']['powerSurvey'] = [
            {'key': key, 'type': 'ui32', 'value': -123456.789}
            for key in reports.diagnostics.POWER_SURVEY_KEYS
        ]
        self.shadow_field = self.shadow()
        self.update_field = self.update()
        preview = self.preview()
        self.assertEqual(
            len(preview['report']['diagnostics']['powerSurvey']),
            len(reports.diagnostics.POWER_SURVEY_KEYS),
        )
        body = self.reporter.previews[preview['report']['id']]['body']
        self.assertLess(len(body), reports.MAX_BYTES - 4096)

    def test_a_site_without_power_survey_gets_the_report_without_only_that(self):
        """The site's exact schema doesn't list powerSurvey yet: a 400 drops it alone (it is the
        newest field) and keeps the update state and shadow counts the site knows."""
        self.source['hardware']['powerSurvey'] = copy.deepcopy(self.SURVEY)
        self.shadow_field = self.shadow()
        self.update_field = self.update()
        preview = self.preview()
        self.reporter.transport = self.older_site([400, 200])
        self.assertEqual(self.reporter.send(self.consent(preview))['status'], 'sent')
        full, legacy = (json.loads(call[1]) for call in self.calls)
        self.assertEqual(full, preview['report'])
        self.assertNotIn('powerSurvey', legacy['diagnostics'])
        full['diagnostics'].pop('powerSurvey')
        self.assertEqual(legacy, full)
        self.assertEqual(legacy['diagnostics']['updateState'], self.update())
        self.assertEqual(legacy['diagnostics']['guardianShadow'], self.shadow())

    def test_update_timing_rides_along_in_its_own_field(self):
        """Beta 57: when the app last checked and which of its rules holds a waiting update, in
        updateTiming, so updateState keeps the exact shape the site checks."""
        self.update_field = self.update()
        self.timing_field = {'hoursSinceCheck': 34, 'blockingRule': 'idle'}
        for remote in (False, True):
            with self.subTest(remote=remote):
                self.reporter.previews.clear()
                diagnostics = self.preview(remote=remote)['report']['diagnostics']
                self.assertEqual(diagnostics['updateTiming'], {'hoursSinceCheck': 34, 'blockingRule': 'idle'})
                self.assertEqual(diagnostics['updateState'], self.update())
        self.assertEqual(reports.timing_field({'hoursSinceCheck': None, 'blockingRule': 'none'}), {'hoursSinceCheck': None, 'blockingRule': 'none'})
        for bad in (
            None,
            {'hoursSinceCheck': 1},
            {'hoursSinceCheck': -1, 'blockingRule': 'idle'},
            {'hoursSinceCheck': 1.5, 'blockingRule': 'idle'},
            {'hoursSinceCheck': True, 'blockingRule': 'idle'},
            {'hoursSinceCheck': 10_000, 'blockingRule': 'idle'},
            {'hoursSinceCheck': 1, 'blockingRule': 'the cache dialog at /Users/x'},
            {'hoursSinceCheck': 1, 'blockingRule': None},
            {'hoursSinceCheck': 1, 'blockingRule': 'idle', 'version': '1.36.80'},
            SENSITIVE,
        ):
            with self.subTest(bad=bad):
                self.reporter.previews.clear()
                self.timing_field = bad
                self.assertIsNone(reports.timing_field(bad))
                preview = self.preview()
                self.assertNotIn('updateTiming', preview['report']['diagnostics'])
                self.assertNotIn(SENSITIVE, json.dumps(preview))

        def broken():
            raise RuntimeError(SENSITIVE)

        self.reporter.update_timing = broken
        self.reporter.previews.clear()
        self.assertNotIn('updateTiming', self.preview()['report']['diagnostics'])

    def test_the_default_timing_source_is_the_collectors_copy(self):
        from update_guard import NativeUpdateState

        self.assertIsNone(reports.update_timing_report(None))
        state = NativeUpdateState(lambda: 1_790_000_000)
        collector = SimpleNamespace(update_state=state)
        self.assertIsNone(reports.update_timing_report(collector))
        state.receive(
            {
                'action': 'state',
                'status': 'ready-to-install',
                'automatic': True,
                'waitingSince': 1_790_000_000 - 34 * 3600,
                'lastRefusal': None,
                'refusals': 0,
                'location': 'applications',
                'lastCheck': 1_790_000_000 - 34 * 3600 - 60,
                'blockingRule': 'idle',
            }
        )
        self.assertEqual(reports.update_timing_report(collector), {'hoursSinceCheck': 34, 'blockingRule': 'idle'})
        self.assertEqual(reports.update_report(collector)['waitingHours'], 34)
        state.timing_field = lambda now=None: 1 / 0
        self.assertIsNone(reports.update_timing_report(collector))

    def test_a_site_without_update_timing_gets_the_report_without_only_that(self):
        """The site's exact schema doesn't list updateTiming yet: a 400 drops it alone (the
        newest field) and keeps powerSurvey, updateState and the shadow counts it knows."""
        self.source['hardware']['powerSurvey'] = copy.deepcopy(self.SURVEY)
        self.shadow_field = self.shadow()
        self.update_field = self.update()
        self.timing_field = {'hoursSinceCheck': 2, 'blockingRule': 'none'}
        preview = self.preview()
        self.reporter.transport = self.older_site([400, 200])
        self.assertEqual(self.reporter.send(self.consent(preview))['status'], 'sent')
        full, legacy = (json.loads(call[1]) for call in self.calls)
        self.assertEqual(full, preview['report'])
        self.assertNotIn('updateTiming', legacy['diagnostics'])
        full['diagnostics'].pop('updateTiming')
        self.assertEqual(legacy, full)
        self.assertIn('powerSurvey', legacy['diagnostics'])
        self.assertEqual(legacy['diagnostics']['updateState'], self.update())
        self.assertEqual(reports.OPTIONAL[0], 'updateTiming')

    def test_update_codes_match_the_app(self):
        """Updates.swift's refusal codes and locations, and the page's statuses, are the
        collector's lists."""
        import update_guard

        root = Path(__file__).resolve().parent
        swift = (root / 'Updates.swift').read_text()
        codes = swift.split('let bloomQuietRefusalCodes: Set<String> = [', 1)[1].split(']', 1)[0]
        self.assertEqual(set(re.findall(r'"([a-z-]+)"', codes)), update_guard.REFUSALS)
        cases = swift.split('enum BloomAppLocation: String {', 1)[1].split('}', 1)[0]
        raw = set()
        for item in cases.split('case', 1)[1].split(','):
            name = re.fullmatch(r'(\w+)(?:\s*=\s*"([a-z-]+)")?', item.strip())
            raw.add(name.group(2) or name.group(1))
        self.assertEqual(raw, update_guard.LOCATIONS)
        page = (root.parent / 'lib' / 'update-status.ts').read_text()
        block = page.split('status:', 1)[1].split(';', 1)[0]
        self.assertEqual(set(re.findall(r"'([a-z-]+)'", block)), update_guard.UPDATE_STATUSES)
        # The report preview's own lists (lib/support-report.ts).
        report = (root.parent / 'lib' / 'support-report.ts').read_text()
        for name, expected in (
            ('updateRefusals', update_guard.REFUSALS),
            ('appLocations', update_guard.LOCATIONS),
            ('updateStatuses', update_guard.UPDATE_STATUSES),
            ('blockingRules', update_guard.BLOCKING_RULES),
        ):
            listed = report.split('const %s = [' % name, 1)[1].split(']', 1)[0]
            self.assertEqual(set(re.findall(r"'([a-z-]+)'", listed)), expected, name)

    def test_readiness_codes_match_the_page(self):
        report = (Path(__file__).resolve().parent.parent / 'lib' / 'support-report.ts').read_text()
        for name, expected in (
            ('warmupStatuses', reports.WARMUP_STATUSES),
            ('autopilotPhases', reports.AUTOPILOT_PHASES),
            ('advertisedCounts', ('0', '1', '2', '3+')),
            ('readinessKeys', reports.READINESS_KEYS),
        ):
            listed = report.split('export const %s = [' % name, 1)[1].split(']', 1)[0]
            self.assertEqual(re.findall(r"'([a-zA-Z0-9+-]+)'", listed), list(expected), name)

    def test_action_reasons_match_the_page(self):
        page = (Path(__file__).resolve().parent.parent / 'lib' / 'support-issues.ts').read_text()
        block = page.split('export const actionReasons = [', 1)[1].split(']', 1)[0]
        self.assertEqual(set(re.findall(r"'([a-z-]+)'", block)), reports.ACTION_REASONS)

    def test_other_refusals_are_not_resent(self):
        preview = self.preview()

        def limited(url, body, headers, timeout):
            self.calls.append((url, body, headers, timeout))
            return 429, None

        self.reporter.transport = limited
        with self.assertRaises(reports.SupportError):
            self.reporter.send(self.consent(preview))
        self.assertEqual(len(self.calls), 1)

    def test_unknown_strategy_is_reported_as_unknown(self):
        for value in (None, 'clever', 3):
            with self.subTest(value=value):
                self.source['optimizer']['strategy'] = value
                self.assertEqual(self.preview()['report']['diagnostics']['optimizerStrategy'], 'unknown')

    def test_each_new_report_has_independent_identifier_and_secrets(self):
        first, second = self.preview(), self.preview()
        self.assertNotEqual(first['report']['id'], second['report']['id'])
        self.assertNotEqual(first['reviewToken'], second['reviewToken'])
        self.reporter.send(self.consent(first))
        self.reporter.send(self.consent(second))
        self.assertNotEqual(self.calls[0][2]['Authorization'], self.calls[1][2]['Authorization'])

    def test_send_requires_exact_frozen_review_token_and_true_consent(self):
        preview = self.preview()
        consent = self.consent(preview)
        for value in (
            None,
            {},
            {**consent, 'confirmed': 1},
            {**consent, 'confirmed': False},
            {**consent, 'report': preview['report']},
            {**consent, 'reportId': '../x'},
            {**consent, 'reviewToken': True},
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.reporter.send(value)
        self.error('expired', lambda: self.reporter.send({**consent, 'reviewToken': '0' * 64}))
        self.error('expired', lambda: self.reporter.send(consent, remote=True))
        self.assertEqual(self.calls, [])

    def test_sent_retries_are_idempotent_and_unsent_retries_reuse_bytes_and_secret(self):
        preview = self.preview()
        consent = self.consent(preview)

        def lost_ack(url, body, headers, timeout):
            self.transport(url, body, headers, timeout)
            raise TimeoutError(SENSITIVE)

        self.reporter.transport = lost_ack
        self.error('unconfirmed', lambda: self.reporter.send(consent))
        self.assertEqual(len(self.calls), 1)
        self.reporter.transport = self.transport
        result = self.reporter.send(consent)
        self.assertEqual(self.calls[0], self.calls[1])
        self.assertEqual(self.reporter.send(consent), result)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.reporter.submissions), 1)

    def test_only_matching_complete_ack_is_success(self):
        preview = self.preview()
        consent = self.consent(preview)
        for status, ack in (
            (202, {'status': 'sent', 'reportId': consent['reportId']}),
            (200, None),
            (200, {'status': 'sent', 'reportId': '0' * 32}),
            (200, {'status': 'sent', 'reportId': consent['reportId'], 'error': SENSITIVE}),
            (200, {'reportId': consent['reportId']}),
        ):
            self.reporter.transport = Mock(return_value=(status, ack))
            self.error('unconfirmed', lambda: self.reporter.send(consent))
        self.assertFalse(self.reporter.previews[consent['reportId']]['sent'])

    def test_review_expiry_does_not_extend_on_retry_or_wall_clock_change(self):
        consent = self.consent(self.preview())
        self.now -= 86400
        self.clock += reports.PREVIEW_SECONDS
        self.error('expired', lambda: self.reporter.send(consent))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.reporter.previews, {})

    def test_memory_bound_and_expired_previews_are_pruned(self):
        for _ in range(reports.MAX_PREVIEWS):
            self.preview()
        self.error('preview_limit', self.preview)
        self.assertEqual(len(self.reporter.previews), reports.MAX_PREVIEWS)
        self.clock += reports.PREVIEW_SECONDS
        self.preview()
        self.assertEqual(len(self.reporter.previews), 1)

    def test_five_new_reports_hourly_but_explicit_retry_same_report_allowed(self):
        self.reporter.transport = Mock(return_value=(503, None))
        previews = [self.preview() for _ in range(6)]
        for preview in previews[:5]:
            self.error('unconfirmed', lambda: self.reporter.send(self.consent(preview)))
        self.error('rate_limited', lambda: self.reporter.send(self.consent(previews[5])))
        self.error('unconfirmed', lambda: self.reporter.send(self.consent(previews[0])))
        self.clock += 3600
        self.error('unconfirmed', lambda: self.reporter.send(self.consent(self.preview())))
        self.assertEqual(len(self.reporter.submissions), 1)

    def automatic(self, category='connection', context='models'):
        data = {**INPUT, 'category': category, 'context': context, 'automatic': True}
        return self.reporter.send(self.consent(self.reporter.preview(data)))

    def test_validation_is_its_own_kind_of_problem(self):
        """A response a validator rejected is not filed as a connection problem, and its
        automatic reports are limited separately (lib/support-issues.ts)."""
        self.reporter.set_auto({'autoSend': True})
        self.assertEqual(self.automatic('validation', 'models')['status'], 'sent')
        self.assertEqual(json.loads(self.calls[0][1])['category'], 'validation')
        self.assertEqual(self.automatic('connection', 'models')['status'], 'sent')
        with self.assertRaises(ValueError):
            self.reporter.preview({**INPUT, 'category': 'validation', 'source': 'run-status'})

    def test_automatic_reports_need_the_opt_in_and_carry_no_user_text(self):
        self.error('rate_limited', self.automatic)
        self.reporter.set_auto({'autoSend': True})
        for extra in ({'description': 'hi'}, {'contact': '@me'}, {'automatic': 1}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.reporter.preview({**INPUT, 'automatic': True, **extra})
        self.assertEqual(self.automatic()['status'], 'sent')
        self.assertEqual(len(self.calls), 1)

    def test_same_problem_sends_once_a_day_whatever_the_page_or_window(self):
        self.reporter.set_auto({'autoSend': True})
        self.automatic(context='models')
        # Another page, a phone view or a reloaded window: still the same problem.
        refused = self.error('rate_limited', lambda: self.automatic(context='overview'))
        self.assertEqual(refused.response['error'], reports.AUTO_LIMITED)
        self.now += reports.AUTO_SAME_CATEGORY_SECONDS
        self.error('rate_limited', lambda: self.automatic(context='earnings'))
        self.now += reports.AUTO_SAME_PROBLEM_SECONDS
        self.assertEqual(self.automatic()['status'], 'sent')
        self.assertEqual(len(self.calls), 2)
        # A manual report is never held back by automatic ones.
        self.assertEqual(self.reporter.send(self.consent(self.preview()))['status'], 'sent')

    def test_a_changed_problem_waits_six_hours_and_three_a_day_at_most(self):
        self.reporter.set_auto({'autoSend': True})
        self.automatic()
        self.source['optimizer']['lastSwitchFailure']['code'] = 'startup-timeout'
        self.error('rate_limited', self.automatic)
        self.automatic(category='model')
        self.now += reports.AUTO_SAME_CATEGORY_SECONDS
        self.automatic()
        self.source['provider']['online'] = False
        self.now += reports.AUTO_SAME_CATEGORY_SECONDS
        self.error('rate_limited', self.automatic)
        self.assertEqual(len(self.calls), 3)

    def test_a_failed_automatic_send_does_not_use_up_the_limit(self):
        self.reporter.set_auto({'autoSend': True})
        ok = self.transport
        self.reporter.transport = lambda *args: (self.calls.append(args), (503, None))[1]
        data = {**INPUT, 'category': 'connection', 'context': 'models', 'automatic': True}
        failed = self.reporter.preview(data)
        self.error('unconfirmed', lambda: self.reporter.send(self.consent(failed)))
        self.assertEqual(self.reporter._auto_sent(), [])
        # Delivery works again: the same problem is still sent, and only once.
        self.reporter.transport = ok
        self.assertEqual(self.reporter.send(self.consent(failed))['status'], 'sent')
        self.error('rate_limited', self.automatic)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(self.reporter._auto_sent()), 1)

    def test_automatic_reports_leave_the_manual_hourly_limit_alone(self):
        self.reporter.set_auto({'autoSend': True})
        for category in ('connection', 'model', 'setup'):
            self.automatic(category=category)
        for _ in range(reports.MAX_NEW_PER_HOUR):
            self.assertEqual(self.reporter.send(self.consent(self.preview()))['status'], 'sent')
        self.error('rate_limited', lambda: self.reporter.send(self.consent(self.preview())))
        self.assertEqual(len(self.calls), 3 + reports.MAX_NEW_PER_HOUR)

    def test_the_limit_survives_a_restart_and_two_windows_at_once(self):
        store = reports._MemoryStore()
        self.reporter.store = store
        self.reporter.set_auto({'autoSend': True})
        data = {**INPUT, 'category': 'connection', 'context': 'models', 'automatic': True}
        first, second = self.reporter.preview(data), self.reporter.preview(data)
        self.reporter.send(self.consent(first))
        self.error('rate_limited', lambda: self.reporter.send(self.consent(second)))
        restarted = reports.SupportReports(
            None,
            transport=self.transport,
            now=lambda: self.now,
            monotonic=lambda: self.clock,
            capture=self.capture,
            store=store,
        )
        with self.assertRaises(reports.SupportError):
            restarted.preview(data)
        self.assertEqual(len(self.calls), 1)

    def test_disabled_and_setup_preview_and_closed_never_contact_service(self):
        consent = self.consent(self.preview())
        self.error('unavailable', lambda: self.reporter.send(consent, preview_only=True))
        self.reporter.network_enabled = False
        self.error('unavailable', lambda: self.reporter.send(consent))
        self.reporter.network_enabled = True
        self.reporter.close()
        self.error('unavailable', lambda: self.reporter.send(consent))
        self.error('unavailable', self.preview)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.reporter.previews, {})

    def test_inflight_serializes_duplicate_and_other_reports_and_bounds_caller(self):
        started, release, completed = threading.Event(), threading.Event(), threading.Event()

        def blocked(url, body, headers, timeout):
            started.set()
            release.wait(2)
            result = self.transport(url, body, headers, timeout)
            completed.set()
            return result

        self.reporter.transport = blocked
        first, second = self.consent(self.preview()), self.consent(self.preview())
        with patch.object(reports, 'TIMEOUT', 0.025):
            self.error('unconfirmed', lambda: self.reporter.send(first))
        self.assertTrue(started.is_set())
        self.error('busy', lambda: self.reporter.send(first))
        self.error('busy', lambda: self.reporter.send(second))
        self.assertEqual(len(self.reporter.submissions), 1)
        release.set()
        self.assertTrue(completed.wait(2))
        deadline = time.monotonic() + 2
        while self.reporter.inflight and time.monotonic() < deadline:
            time.sleep(0.001)
        self.assertEqual(self.reporter.send(first)['status'], 'sent')
        self.assertEqual(len(self.calls), 1)


class TransportTests(unittest.TestCase):
    def test_explicit_depth_budget_rejects_before_interpreter_json_decoder(self):
        for depth in (reports.MAX_JSON_DEPTH + 1, 2000):
            for body in (
                b'[' * depth + b'0' + b']' * depth,
                b'{"a":' * depth + b'0' + b'}' * depth,
            ):
                with (
                    self.subTest(depth=depth, body=body[:20]),
                    patch.object(reports.json, 'loads') as decoder,
                ):
                    with self.assertRaises(ValueError):
                        reports.loads(body)
                    decoder.assert_not_called()

    def test_depth_boundary_and_brackets_in_escaped_user_text(self):
        body = b'[' * reports.MAX_JSON_DEPTH + b'0' + b']' * reports.MAX_JSON_DEPTH
        self.assertEqual(reports.loads(body), json.loads(body))
        value = {
            'description': (
                'Brackets [{]} and quote " and backslash \\ and escaped quote \\" ' * 40
            ),
            'contact': 'slack-user',
        }
        body = json.dumps(value).encode()
        self.assertEqual(reports.loads(body), value)
        # Escaped quotes must not hide nesting that begins after the string ends.
        deep = (
            json.dumps('quoted " \\ } [').encode()
            + b','
            + b'[' * reports.MAX_JSON_DEPTH
            + b'0'
            + b']' * reports.MAX_JSON_DEPTH
        )
        with self.assertRaises(ValueError):
            reports.loads(b'[' + deep + b']')

    def test_strict_json_rejects_duplicates_invalid_unicode_constants_and_oversize(self):
        for value in (
            b'{"a":1,"a":2}',
            b'{"x":{"a":1,"a":2}}',
            b'NaN',
            b'Infinity',
            b'\xff',
            b' ' * (reports.MAX_BYTES + 1),
            b'[' * 2000 + b']' * 2000,
        ):
            with self.subTest(value=value[:40]), self.assertRaises(ValueError):
                reports.loads(value)
        self.assertEqual(reports.loads(b'{"a":1}'), {'a': 1})

    def test_transport_fixed_https_destination_no_proxy_redirect_or_unbounded_ack(self):
        opener = Mock()
        response = Mock(status=200)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{}'
        opener.open.return_value = response
        with patch.object(urllib.request, 'build_opener', return_value=opener) as build:
            self.assertEqual(
                reports._transport(
                    reports.ENDPOINT, b'{}', {'Authorization': 'Bearer synthetic'}, 15
                ),
                (200, {}),
            )
            handlers = build.call_args.args
            self.assertEqual(handlers[0].proxies, {})
            self.assertIsInstance(handlers[1], reports._NoRedirect)
            self.assertIsNone(handlers[1].redirect_request(None))
            request = opener.open.call_args.args[0]
            self.assertEqual(request.full_url, reports.ENDPOINT)
            self.assertEqual(request.get_method(), 'POST')
            response.read.assert_called_with(reports.MAX_ACK_BYTES + 1)
            response.read.return_value = b'x' * (reports.MAX_ACK_BYTES + 1)
            self.assertEqual(reports._transport(reports.ENDPOINT, b'{}', {}, 15), (200, None))
        for url in (
            'http://bloomformac.com/api/support/v1',
            'https://evil.invalid/',
            reports.ENDPOINT + '?redirect=x',
        ):
            with self.assertRaises(ValueError):
                reports._transport(url, b'{}', {}, 15)

    def test_http_errors_return_no_untrusted_body_or_followup(self):
        opener = Mock()
        error = urllib.error.HTTPError(
            reports.ENDPOINT, 302, SENSITIVE, {}, io.BytesIO(SENSITIVE.encode())
        )
        opener.open.side_effect = error
        with patch.object(urllib.request, 'build_opener', return_value=opener):
            self.assertEqual(reports._transport(reports.ENDPOINT, b'{}', {}, 15), (302, None))
        opener.open.assert_called_once()


class SupportHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.collector = Collector(
            home=root,
            usage_network_enabled=False,
            discovery_enabled=False,
            support_network_enabled=False,
        )
        self.calls = []

        def transport(url, body, headers, timeout):
            self.calls.append((url, body))
            return 200, {'status': 'sent', 'reportId': json.loads(body)['id']}

        self.collector.support_reports = reports.SupportReports(self.collector, transport=transport)
        remote = Remote(root / 'remote.json')
        remote.trusted = {'host': 'bloom.example.ts.net', 'owner': 'owner@example.com'}
        remote.checked = time.monotonic()
        self.remote = remote

        class Local(Handler):
            pass

        Local.collector, Local.remote, Local.dev, Local.static_root = (
            self.collector,
            remote,
            False,
            root,
        )

        class Phone(Local):
            remote_view = True

        self.local = ThreadingHTTPServer(('127.0.0.1', 0), Local)
        self.phone = ThreadingHTTPServer(('127.0.0.1', 0), Phone)
        self.headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'support'}
        self.phone_headers = {
            **self.headers,
            'Host': 'bloom.example.ts.net:8443',
            'Tailscale-User-Login': 'owner@example.com',
            'X-Forwarded-Proto': 'https',
            'Origin': 'https://bloom.example.ts.net:8443',
        }
        for server in (self.local, self.phone):
            threading.Thread(
                target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
            ).start()

    def tearDown(self):
        for server in (self.local, self.phone):
            server.shutdown()
            server.server_close()
        self.collector.close()
        self.collector.history.close()
        self.tmp.cleanup()

    def url(self, server, path):
        # Tailscale Serve adds the phone secret to every path.
        prefix = f'/{self.remote.secret}' if server is self.phone else ''
        return f'http://127.0.0.1:{server.server_port}{prefix}{path}'

    def post(self, path, data, server=None, headers=None):
        server = server or self.local
        request = urllib.request.Request(
            self.url(server, '/api/support/' + path),
            data=json.dumps(data).encode(),
            headers=headers if headers is not None else self.headers,
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            return json.load(response)

    def test_local_and_authenticated_phone_send_require_separate_explicit_review(self):
        for server, headers, surface in (
            (self.local, self.headers, 'mac'),
            (self.phone, self.phone_headers, 'phone'),
        ):
            preview = self.post('preview', INPUT, server, headers)
            self.assertEqual(preview['report']['surface'], surface)
            self.assertTrue(preview['report']['diagnostics']['available'])
            self.assertEqual(
                self.post('send', SupportTests.consent(preview), server, headers),
                {'status': 'sent', 'reportId': preview['report']['id']},
            )
        self.assertEqual(len(self.calls), 2)

    def test_shadow_counts_never_reach_the_diagnostics_export_or_the_phone(self):
        """Review S5: with a shadow loop attached, only the Mac's problem report carries its
        counts; the Diagnostics export (Mac and phone) and a report started on the phone
        don't."""
        self.collector.guardian_shadow = SimpleNamespace(report_field=SupportTests.shadow)
        preview = self.post('preview', INPUT)
        self.assertEqual(preview['report']['diagnostics']['guardianShadow'], SupportTests.shadow())
        phone = self.post('preview', INPUT, self.phone, self.phone_headers)
        self.assertNotIn('guardianShadow', phone['report']['diagnostics'])
        for server, headers in ((self.local, self.headers), (self.phone, self.phone_headers)):
            request = urllib.request.Request(
                self.url(server, '/api/diagnostics/preview'),
                data=json.dumps({'includeEarnings': False}).encode(),
                headers={**headers, 'X-Bloom-Action': 'diagnostics'},
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                export = json.load(response)
            self.assertIn('app', export)
            self.assertNotIn('guardianShadow', json.dumps(export))

    def test_foreign_origins_wrong_owners_missing_action_and_phone_origin_rejected(self):
        for server, headers in (
            (self.local, {}),
            (self.local, {**self.headers, 'Origin': 'https://evil.invalid'}),
            (self.local, {**self.headers, 'Sec-Fetch-Site': 'cross-site'}),
            (self.local, {**self.phone_headers}),
            (self.phone, {**self.phone_headers, 'Tailscale-User-Login': 'other@example.com'}),
            (
                self.phone,
                {key: value for key, value in self.phone_headers.items() if key != 'Origin'},
            ),
        ):
            for action in ('preview', 'send'):
                with self.assertRaises(urllib.error.HTTPError) as result:
                    self.post(action, INPUT, server, headers)
                self.assertEqual(result.exception.code, 403)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.collector.support_reports.previews, {})

    def test_setup_preview_allows_review_but_cannot_send_even_with_enabled_mock(self):
        self.local.RequestHandlerClass.setup_preview = True
        preview = self.post('preview', INPUT)
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.post('send', SupportTests.consent(preview))
        self.assertEqual(result.exception.code, 503)
        self.assertEqual(json.load(result.exception)['status'], 'unavailable')
        self.assertEqual(self.calls, [])

    def test_ambiguous_headers_chunking_extra_keys_and_duplicate_json_rejected(self):
        base = [
            ('Host', f'127.0.0.1:{self.local.server_port}'),
            ('X-Bloom-Action', 'support'),
            ('Content-Type', 'application/json'),
        ]
        payload = json.dumps(INPUT).encode()
        for extra, expected in (
            ([('X-Bloom-Action', 'support')], 403),
            (
                [
                    ('Origin', f'http://127.0.0.1:{self.local.server_port}'),
                    ('Origin', 'https://evil.invalid'),
                ],
                403,
            ),
            ([('Content-Type', 'application/json')], 400),
            ([('Content-Length', str(len(payload)))], 400),
            ([('Transfer-Encoding', 'chunked')], 400),
        ):
            connection = http.client.HTTPConnection('127.0.0.1', self.local.server_port, timeout=3)
            connection.putrequest('POST', '/api/support/preview', skip_host=True)
            for name, value in base + [('Content-Length', str(len(payload)))] + extra:
                connection.putheader(name, value)
            connection.endheaders(payload)
            response = connection.getresponse()
            self.assertEqual(response.status, expected)
            response.read()
            connection.close()
        with self.assertRaises(urllib.error.HTTPError) as result:
            self.post('preview', {**INPUT, 'account': SENSITIVE})
        self.assertEqual(result.exception.code, 400)
        connection = http.client.HTTPConnection('127.0.0.1', self.local.server_port, timeout=3)
        connection.request(
            'POST',
            '/api/support/preview',
            payload[:-1] + b',"contact":"duplicate"}',
            headers=self.headers,
        )
        response = connection.getresponse()
        self.assertEqual(response.status, 400)
        response.read()
        connection.close()
        self.assertEqual(self.calls, [])


if __name__ == '__main__':
    unittest.main()
