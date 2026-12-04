"""Oct 24 (Andrew, "plan decision 2"): BloomGauge's own drain timed out and left Darkbloom
running with admission closed and its launch agent disabled; the provider then died, and with
the agent disabled nothing started it, so it never earned again. manager.reenable turns the agent
back on and hands the start to the owed-start path, once per outage, and only for a drain that was
BloomGauge's own: a stop by the user is never undone."""

import subprocess
import threading
import unittest
from unittest.mock import Mock

import manager
from manager import ManagerControl
from model_readiness import session_key
from test_manager import Harness

NOTICE = 'Darkbloom had stopped and its restart switch was off; BloomGauge turned it back on.'


class ReenableTests(Harness):
    def setUp(self):
        super().setUp()
        self.o.service_disabled.return_value = True
        self.o.enable_service = Mock(side_effect=self.enabled)
        self.o.manager.observed_since = self.now - 3600
        self.o.raw.update(started_at=self.now - 900, pid=2, warm_models=['a'], written_at=self.now - 30,
                         lifecycle={'outcome': 'timedOut', 'remaining': 1})
        self.drain('bloomgauge')

    def enabled(self):
        """`launchctl enable`: the agent is no longer disabled."""
        self.o.service_disabled.return_value = False
        return True

    def drain(self, owner):
        """The drain record BloomGauge made before the provider died (note_drain): admission
        was closed in this provider session, `owner` closed it."""
        self.o.manager.drain = {
            'session': session_key(self.o.raw),
            'since': self.now - 600,
            'closedAt': self.now - 600,
            'owner': owner,
            'decided': self.now - 600,
            'told': False,
        }

    def down(self, start, end, step=15):
        for offset in range(start, end + 1, step):
            self.at(offset, online=False, written=False)

    def enables(self):
        return self.o.enable_service.call_count

    def test_a_provider_that_died_behind_its_own_drain_gets_its_agent_enabled_and_one_start(self):
        self.down(0, 600)
        self.assertEqual(self.enables(), 1)
        self.assertEqual(self.restores(), ['a'])
        self.assertEqual(self.events('manager-notice')[0], NOTICE)
        self.assertEqual(self.o.state['mode'], 'demand')

    def test_the_app_says_what_happened_while_the_start_waits_and_after_it(self):
        self.o.state['manager'].update(restoreAt=self.now + 100, restoreBlocker='A hold.')
        self.at(0, online=False, written=False)
        self.assertEqual(self.events('manager-notice'), [NOTICE])
        self.assertIn(NOTICE.rstrip('.'), self.o.detail)
        self.assertEqual(self.restores(), [])
        self.at(120, online=False, written=False)
        self.assertEqual(self.restores(), ['a'])
        self.assertIn('Darkbloom had stopped and its restart switch was off', self.o.detail)
        self.assertEqual(self.enables(), 1)

    def test_the_agent_is_enabled_before_the_start_goes_out(self):
        order = []
        self.o.enable_service = Mock(side_effect=lambda: order.append('enable') or self.enabled())
        self.o.command.side_effect = lambda *a, **k: order.append('start')
        self.down(0, 300)
        self.assertEqual(order, ['enable', 'start'])

    def test_not_repeated_while_it_stays_down(self):
        self.down(0, 3600)
        self.assertEqual(self.enables(), 1)
        self.assertEqual(self.events('manager-notice').count(NOTICE), 1)

    def test_one_attempt_per_outage_even_if_the_agent_stays_disabled(self):
        self.o.enable_service = Mock(return_value=True)  # launchctl said yes; the reading says no
        self.down(0, 3600, step=60)
        self.assertEqual(self.enables(), 1)

    def test_a_second_outage_within_the_window_is_left_alone_and_a_later_one_acts(self):
        self.down(0, 60)
        self.assertEqual(self.enables(), 1)
        self.at(75)  # it runs again, then dies behind a disabled agent again
        self.o.manager.running_again()
        self.o.service_disabled.return_value = True
        self.drain('bloomgauge')
        self.down(90, 150)
        self.assertEqual(self.enables(), 1)
        self.down(400, 460)
        self.assertEqual(self.enables(), 2)

    def test_a_failed_enable_is_not_retried_every_tick(self):
        self.o.enable_service = Mock(return_value=False)
        self.down(0, 240)
        self.assertEqual(self.enables(), 1)
        self.assertEqual(self.restores(), [])

    # ---- when it must not act ----

    def assert_left_alone(self, ticks=(0, 900)):
        self.down(*ticks)
        self.assertEqual((self.enables(), self.restores()), (0, []))
        self.assertNotIn(NOTICE, self.events('manager-notice'))

    def test_a_stop_by_someone_else_stays_stopped(self):
        """`darkbloom stop`, Darkbloom's Pause, or a drain BloomGauge did not run."""
        self.drain(None)
        self.assert_left_alone()

    def test_a_stop_in_bloomgauge_stays_stopped(self):
        self.drain('stop')
        self.assert_left_alone()

    def test_bloomgauge_stop_request_stays_stopped_even_with_a_drain_record(self):
        self.o.state['providerRequests'] = [{'id': 'r1', 'action': 'provider-stop'}]
        self.o.state['providerResult'] = {'id': 'r1', 'at': self.now - 30}
        self.assert_left_alone()

    def test_a_provider_whose_last_reading_was_not_a_timed_out_drain_is_left_alone(self):
        for outcome in ('serving', 'drained', 'forced', 'draining'):
            with self.subTest(outcome=outcome):
                self.o.raw['lifecycle'] = {'outcome': outcome, 'remaining': 0}
                self.assert_left_alone((0, 120))

    def test_no_record_of_a_drain_is_no_evidence(self):
        self.o.manager.drain = None
        self.assert_left_alone()

    def test_another_provider_session_is_no_evidence(self):
        self.o.manager.drain = {**self.o.manager.drain, 'session': 'an-older-session'}
        self.assert_left_alone()

    def test_manager_off_or_manual_does_nothing(self):
        for mode in ('observe', 'manual'):
            with self.subTest(mode=mode):
                self.o.state['mode'] = mode
                self.assert_left_alone((0, 300))

    def test_a_guardian_keep_does_nothing(self):
        self.o.manager.scope = {'scope': 'manual', 'selection': 'a'}
        self.assert_left_alone((0, 300))

    def test_an_enabled_or_unknown_agent_is_not_touched(self):
        for answer in (False, None):
            with self.subTest(answer=answer):
                self.o.service_disabled.return_value = answer
                self.assert_left_alone((0, 300))

    def test_a_pending_operation_is_not_fought(self):
        self.o.state['pending'] = {'model': 'b', 'kind': 'manager-switch', 'session': 'x'}
        self.assert_left_alone((0, 300))

    def test_a_requested_model_is_not_fought(self):
        self.o.state['requestedModel'] = 'b'
        self.assert_left_alone((0, 300))

    def test_a_running_worker_is_not_fought(self):
        gate = threading.Event()
        worker = threading.Thread(target=gate.wait)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(gate.set)
        self.o.worker = worker
        manager_tick = ManagerControl.reenable
        self.assertIsNone(
            manager_tick(self.o.manager, self.now, self.o.state, self.o.live, self.o.raw, 'a')
        )
        self.assertEqual(self.enables(), 0)

    def test_a_command_in_flight_is_not_fought(self):
        with self.o.command_lock:
            self.assertIsNone(
                self.o.manager.reenable(self.now, self.o.state, self.o.live, self.o.raw, 'a')
            )
        self.assertEqual(self.enables(), 0)


if __name__ == '__main__':
    unittest.main()
