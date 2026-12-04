"""The event log's hooks for the actions added in PR #125: the Manager's decisions, setup steps,
launchctl and idle commands, cache purges, app restarts, alerts, stall steps and saved settings.

Each test runs the real hook with bloom_events writing to a temporary folder, then reads back what
the diagnostic report would show. Hooks are log-only: the tests also check the hooked code still
returns or raises exactly as before.

Run from native/: python3 -m unittest test_event_hooks_logging
"""

import http.server
import subprocess
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import alerts
import bloom_events
import cache_recovery
import collector
import control_log
import darkbloom_setup
import guardian_idle
import manager
import optimizer
import pay_levels
import stall_control
import test_alerts
import test_app_restart
import test_mode_confirm
from fake_darkbloom import QWEN as FAKE_QWEN
from model_combinations import selection_key
from test_event_hooks_manager import Logged, logged

GEMMA, QWEN = 'Gemma-4-26B', 'Qwen3.5-9B'


def result(action, target=None, gate=None, rows=(), home=GEMMA, home_usd=0.10):
    """A decide() result as Manager.decide returns it, with only what note_decision reads."""
    return {
        'target': target,
        'manager': {
            'action': action,
            'evidence': {
                'home': home,
                'homeUsdPerHour': home_usd,
                'gate': gate,
                'rows': list(rows),
            },
        },
    }


ROWS = (
    {'model': GEMMA, 'usdPerHour': 0.10, 'ratio': 1.0, 'why': 'home'},
    {'model': QWEN, 'usdPerHour': 0.18, 'ratio': 1.8, 'why': None},
    {'model': 'Bonsai-27B', 'usdPerHour': 0.04, 'ratio': 0.4, 'why': 'under 1.5× home'},
)


class DecisionTests(Logged, unittest.TestCase):
    def setUp(self):
        self.start_log()
        manager._last_decision = None
        self.addCleanup(setattr, manager, '_last_decision', None)

    def test_a_new_decision_is_written_with_its_gain_and_every_model_weighed(self):
        manager.note_decision(GEMMA, result('excursion', QWEN, rows=ROWS))
        self.assertEqual(
            logged('manager.decide'),
            [{'action': 'excursion', 'from': GEMMA, 'to': QWEN, 'gain': 80, 'weighed': 3}],
        )
        self.assertEqual(
            logged('manager.weigh'),
            [
                {'model': GEMMA, 'pay': 1000, 'ratio': 100, 'why': 'home'},
                {'model': QWEN, 'pay': 1800, 'ratio': 180},
                {'model': 'Bonsai-27B', 'pay': 400, 'ratio': 40, 'why': 'under-1.5x-home'},
            ],
        )

    def test_gain_falls_back_to_the_home_row_when_the_evidence_has_no_home_rate(self):
        manager.note_decision(GEMMA, result('excursion', QWEN, rows=ROWS, home_usd=None))
        self.assertEqual(logged('manager.decide')[0]['gain'], 80)

    def test_a_move_to_recommended_logs_recommended_gain_not_the_evidence_rows(self):
        # Oct 30: every Recommended move logged gain=0 from the retired evidence lane's rows.
        found = {'model': QWEN, 'usdPerHour': 0.18, 'gainPercent': 35}
        manager.note_decision(GEMMA, result('excursion', QWEN, rows=ROWS), found)
        self.assertEqual(logged('manager.decide')[0]['gain'], 35)
        manager._last_decision = None
        manager.note_decision(GEMMA, result('hold', QWEN, gate='x', rows=ROWS), {**found, 'gainPercent': None})
        self.assertNotIn('gain', logged('manager.decide')[1])  # serving figure 0: no gain, not 0

    def test_the_same_decision_is_written_once_even_as_pay_moves(self):
        manager.note_decision(GEMMA, result('hold', gate='dwell', rows=ROWS))
        moved = [dict(r, usdPerHour=r['usdPerHour'] * 1.1) for r in ROWS]
        manager.note_decision(GEMMA, result('hold', gate='dwell', rows=moved))
        self.assertEqual(len(logged('manager.decide')), 1)
        self.assertEqual(len(logged('manager.weigh')), 3)
        manager.note_decision(GEMMA, result('hold', gate='daily limit', rows=ROWS))
        self.assertEqual(
            [e.get('gate') for e in logged('manager.decide')], ['dwell', 'daily-limit']
        )

    def test_a_pair_is_written_by_its_two_names(self):
        pair = selection_key(['EigenLabs/Qwen3.8-27B-4bit-mtp', 'mlx-community/gemma-4-26b'])
        manager.note_decision(GEMMA, result('excursion', pair))
        self.assertEqual(logged('manager.decide')[0]['to'], 'Qwen3.8-27B-4bit-mtp+gemma-4-26b')

    def test_a_broken_result_writes_nothing_and_raises_nothing(self):
        manager.note_decision(GEMMA, {'manager': 'not a dict'})
        manager.note_decision(GEMMA, None)
        self.assertEqual(logged('manager.decide'), [])


class SetupStepTests(Logged, unittest.TestCase):
    def setUp(self):
        self.start_log()

    def test_a_step_that_returns_is_ok_and_its_value_comes_back(self):
        step = darkbloom_setup.logged_step('install')(lambda job: job * 2)
        self.assertEqual(step(21), 42)
        self.assertEqual(logged('setup.step'), [{'step': 'install', 'result': 'ok', 'seconds': 0}])

    def test_a_step_that_raises_is_failed_or_busy_and_still_raises(self):
        def fail(job):
            raise darkbloom_setup.StepFailed('signin', 'code', 'Try again.')

        def busy(job):
            raise darkbloom_setup.Busy('busy')

        with self.assertRaises(darkbloom_setup.StepFailed):
            darkbloom_setup.logged_step('signin')(fail)(None)
        with self.assertRaises(darkbloom_setup.Busy):
            darkbloom_setup.logged_step('remove')(busy)(None)
        self.assertEqual(
            [(e['step'], e['result']) for e in logged('setup.step')],
            [('signin', 'failed'), ('remove', 'busy')],
        )


class CommandTests(Logged, unittest.TestCase):
    def setUp(self):
        self.start_log()

    def test_darkbloom_idle_is_written_with_its_result(self):
        guardian_idle.write_cli(Mock(), '/usr/local/bin/darkbloom', [], 0)
        failing = Mock(side_effect=subprocess.CalledProcessError(1, 'darkbloom'))
        with self.assertRaises(subprocess.CalledProcessError):
            guardian_idle.write_cli(failing, '/usr/local/bin/darkbloom', [], 15)
        timing_out = Mock(side_effect=subprocess.TimeoutExpired('darkbloom', 5))
        with self.assertRaises(subprocess.TimeoutExpired):
            guardian_idle.write_cli(timing_out, '/usr/local/bin/darkbloom', [], 15)
        self.assertEqual(
            [(e['kind'], e['why'], e['result']) for e in logged('darkbloom.cmd')],
            [('idle', 'idle', 'ok'), ('idle', 'idle', 'failed'), ('idle', 'idle', 'timeout')],
        )

    def test_launchctl_bootstrap_and_enable_are_written(self):
        o = object.__new__(optimizer.Optimizer)
        o.plist_path = '/tmp/io.darkbloom.provider.plist'
        o.runner = Mock(return_value=SimpleNamespace(returncode=0))
        self.assertTrue(o.bootstrap_service())
        o.runner = Mock(return_value=SimpleNamespace(returncode=5))
        self.assertFalse(o.enable_service())
        o.runner = Mock(side_effect=OSError('gone'))
        self.assertFalse(o.bootstrap_service())
        self.assertEqual(
            [(e['kind'], e['result']) for e in logged('darkbloom.cmd')],
            [('bootstrap', 'ok'), ('enable', 'failed'), ('bootstrap', 'failed')],
        )

    def test_a_cache_purge_is_written_and_its_errors_still_raise(self):
        cache_recovery.clear_file_cache(Mock(return_value=SimpleNamespace(returncode=0)))
        with self.assertRaises(cache_recovery.CacheRecoveryError):
            cache_recovery.clear_file_cache(Mock(return_value=SimpleNamespace(returncode=1)))
        self.assertEqual(
            [(e['what'], e['result']) for e in logged('app.action')],
            [('cache-purge', 'ok'), ('cache-purge', 'failed')],
        )


class AppRestartTests(Logged, test_app_restart.AppRestartTests):
    """Runs the restart flow's own tests with the log on, plus what the log shows."""

    def setUp(self):
        super().setUp()
        self.start_log()

    def test_a_handed_over_restart_or_update_is_written(self):
        self.ask()
        self.assertEqual(logged('app.action'), [{'what': 'restart', 'result': 'ok'}])


class AlertTests(Logged, test_alerts.Fixture):
    def setUp(self):
        super().setUp()
        self.start_log()

    def test_each_channel_an_alert_reached_is_written_once(self):
        self.assertEqual(self.alerts.send(test_alerts.ACCOUNT, 'problems', 'e1', 'T', 'B'), 'sent')
        self.alerts.send(test_alerts.ACCOUNT, 'problems', 'e1', 'T', 'B')  # already handled
        self.assertEqual(
            logged('alert.sent'),
            [
                {'kind': 'problems', 'where': 'mac', 'result': 'sent'},
                {'kind': 'problems', 'where': 'phone', 'result': 'sent'},
            ],
        )

    def test_an_alert_held_for_quiet_hours_is_written_at_most_hourly(self):
        self.save(quietHours={'enabled': True, 'start': '11:00', 'end': '13:00'})
        for event in ('e1', 'e2', 'e3'):
            self.assertEqual(
                self.alerts.send(test_alerts.ACCOUNT, 'earningsHigh', event, 'T', 'B'), 'quiet'
            )
        self.assertEqual(logged('alert.sent'), [{'kind': 'earnings-high', 'result': 'held'}])

    def test_every_alert_kind_has_its_own_code(self):
        for kind in alerts.KINDS:
            self.assertIn(alerts.event_kind(kind), bloom_events.ALERT_KINDS)


class StallStepTests(Logged, unittest.TestCase):
    def setUp(self):
        self.start_log()

    def test_each_recorded_ladder_step_is_written(self):
        stall = object.__new__(stall_control.StallControl)
        stall.o = SimpleNamespace(store=Mock())
        stall.lock = threading.Lock()
        stall.status = {}
        stall.record('acct', 'dev', 1000.0, 'probe', {'model': QWEN, 'reason': 'No work.'})
        stall.record('acct', 'dev', 1060.0, 'escape', {'model': QWEN, 'reason': 'No work.'})
        stall.o.store.event.assert_called_with(
            'acct', 'dev', 1060.0, 'stall-escape', QWEN, 'No work.'
        )
        self.assertEqual(
            logged('stall.step'),
            [
                {'step': 'probe', 'model': QWEN, 'result': 'ok'},
                {'step': 'escape', 'model': QWEN, 'result': 'ok'},
            ],
        )


class SettingTests(Logged, unittest.TestCase):
    def setUp(self):
        self.start_log()
        sent = patch.object(http.server.BaseHTTPRequestHandler, 'send_response')
        self.base = sent.start()
        self.addCleanup(sent.stop)

    def answer(self, method, path, code):
        handler = object.__new__(collector.Handler)
        handler.command, handler.path = method, path
        handler.send_response(code)
        self.base.assert_called_with(code, None)

    def test_a_saved_setting_is_written_by_route_never_by_value(self):
        self.answer('POST', '/api/switch-rules?x=1', 200)
        self.answer('POST', '/api/notifications', 400)
        self.assertEqual(
            logged('setting.change'),
            [
                {'name': 'switch-rules', 'result': 'ok'},
                {'name': 'notifications', 'result': 'failed'},
            ],
        )

    def test_reads_other_routes_and_refused_access_write_nothing(self):
        self.answer('GET', '/api/switch-rules', 200)
        self.answer('POST', '/api/optimizer', 200)
        self.answer('POST', '/api/switch-rules', 403)
        self.answer('POST', '/api/model-slots', 401)
        self.assertEqual(logged('setting.change'), [])

    def test_polls_and_counter_flushes_are_not_setting_changes(self):
        self.answer('POST', '/api/notifications/native', 200)
        self.answer('POST', '/api/feature-counts', 200)
        self.answer('POST', '/api/setup-counts', 200)
        self.assertEqual(logged('setting.change'), [])

    def test_every_setting_route_has_its_own_code(self):
        for path in collector.SETTING_ROUTES:
            name = path[len('/api/') :].replace('/', '-')
            self.assertIn(name, bloom_events.SETTINGS)


class ControlRequestTests(Logged, unittest.TestCase):
    """control_log on a stand-in entry point: one line per request, written when it is answered."""

    class Control:
        def __init__(self, inner=None, answer=None):
            self.inner, self.answer = inner, answer

        @control_log.logged
        def action(self, data, source='mac'):
            if self.inner:
                self.inner.action(data, source)  # Confirm's Manager on goes through action again
            if isinstance(data, dict) and data.get('mode') == 'manager':
                control_log.note('go-home', GEMMA)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    def setUp(self):
        self.start_log()

    def test_each_request_is_written_once_with_what_it_turned_out_to_be(self):
        control = self.Control(inner=self.Control(), answer={'ok': True})
        self.assertEqual(
            control.action({'action': 'confirm-mode', 'mode': 'manager'}, 'phone'), {'ok': True}
        )
        control.action({'action': 'end-excursion', 'requestId': 'x'})
        control.action({'action': 'keep-loaded', 'enabled': False})
        control.action({'action': 'set-automatic', 'enabled': True})
        control.action({'action': 'follow-recommended', 'on': True})
        self.assertEqual(
            logged('control.request'),
            [
                {'what': 'go-home', 'model': GEMMA, 'from': 'phone', 'why': 'user', 'result': 'ok'},
                {'what': 'go-back', 'from': 'mac', 'why': 'user', 'result': 'ok'},
                {'what': 'keep-loaded', 'on': 'no', 'from': 'mac', 'why': 'user', 'result': 'ok'},
                {'what': 'manager', 'on': 'yes', 'from': 'mac', 'why': 'user', 'result': 'ok'},
                {'what': 'follow', 'on': 'yes', 'from': 'mac', 'why': 'user', 'result': 'ok'},
            ],
        )

    def test_a_refusal_or_failure_is_written_and_still_raised(self):
        with self.assertRaises(ValueError):
            self.Control(answer=ValueError('No trial is running.')).action({'action': 'end-trial'})
        with self.assertRaises(RuntimeError):
            self.Control(answer=RuntimeError('x')).action({'action': 'restart-darkbloom'})
        self.assertEqual(
            [(e['what'], e['result']) for e in logged('control.request')],
            [('end-trial', 'refused'), ('restart', 'failed')],
        )

    def test_setup_requests_say_so_and_refresh_or_unknown_actions_write_nothing(self):
        with control_log.by('setup'):
            self.Control().action({'action': 'set-automatic', 'enabled': True})
        self.Control().action({'action': 'refresh'})
        self.Control().action({'action': 'something-new'})
        self.Control().action('not a dict')
        self.assertEqual(
            [(e['what'], e['why']) for e in logged('control.request')], [('manager', 'setup')]
        )

    def test_the_real_entry_points_are_logged(self):
        self.assertTrue(hasattr(optimizer.Optimizer.control_action, '__wrapped__'))
        self.assertTrue(
            hasattr(optimizer.OptimizerControl.action, '__wrapped__')
        )


class ControlRequestConfirmTests(Logged, test_mode_confirm.ConfirmHarness):
    """Andrew's Mac, Oct 27 19:51 CDT: Change model to the home model during a trip left only the
    Manager's end-excursion in events.log. Now each Confirm says what it was."""

    def setUp(self):
        super().setUp()
        self.start_log()

    def test_change_model_then_the_home_model_reads_as_two_requests(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.start_log()  # only the Confirms below
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', change=FAKE_QWEN)))
        self.assertTrue(
            mac.run(
                test_mode_confirm.HOLD_SECONDS,
                until=lambda: self.trip(mac) is not None and self.serving(mac) == [FAKE_QWEN],
            )
        )
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', change=home)))
        self.assertIn('Nothing to change', self.send(mac, self.body(mac, 'manager')))
        self.assertEqual(
            [(e['what'], e.get('model'), e['result']) for e in logged('control.request')],
            [
                ('change-model', FAKE_QWEN, 'ok'),
                ('go-home', home, 'ok'),
                ('manager', None, 'refused'),
            ],
        )


class PayLevelsTests(Logged, unittest.TestCase):
    def setUp(self):
        self.start_log()

    def test_saving_clearing_and_a_refusal_are_written(self):
        levels = pay_levels.PayLevels(Mock())
        levels.save({'fair': 0.05, 'good': 0.12, 'great': 0.3})
        levels.save(None)
        with self.assertRaises(ValueError):
            levels.save({'fair': 1})
        self.assertEqual(
            logged('levels.set'),
            [
                {'result': 'ok', 'fair': 500, 'good': 1200, 'great': 3000},
                {'result': 'ok'},
                {'result': 'refused'},
            ],
        )


if __name__ == '__main__':
    unittest.main()
