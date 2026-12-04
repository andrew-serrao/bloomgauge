"""Oct 25 (review of the 1.64.1 test build): manager.relaunchable enables Darkbloom's launch agent
again when it reads disabled while the provider serves (Oct 24: a failed drain left it disabled,
so launchd would not restart Darkbloom after a crash). `darkbloom stop` also disables the agent
first and shows 'draining' a few seconds later (fake_darkbloom.drain keeps that order), so acting
at the first sight undid a stop typed in a Terminal: the agent was enabled, the stop's bootout
unloaded it, and `unloaded` started Darkbloom again 90 s later. It now acts only once the agent
has stayed disabled for AGENT_OFF_SECONDS, on looks AGENT_OFF_LOOK_SECONDS apart, in one provider
session, with no drain, load or command in between."""

import copy
import plistlib
import unittest
from unittest.mock import Mock

import manager
from test_manager import Harness

OFF = manager.AGENT_OFF_SECONDS
LOOK = manager.AGENT_OFF_LOOK_SECONDS
GAP = manager.AGENT_OFF_GAP_SECONDS


class RelaunchableTests(Harness):
    def setUp(self):
        super().setUp()
        self.o.service_disabled.return_value = True
        self.o.enable_service = Mock(side_effect=self.enabled)
        self.o.bootstrap_service = Mock(return_value=True)
        self.o.manager.observed_since = self.now - 3600

    def enabled(self):
        """`launchctl enable`: the agent is no longer disabled."""
        self.o.service_disabled.return_value = False
        return True

    def enables(self):
        return self.o.enable_service.call_count

    def run_ticks(self, start, end, step=15):
        """Tick from `start` to `end`; the offset of the tick that enabled the agent, if any."""
        for offset in range(start, end + 1, step):
            before = self.enables()
            self.at(offset)
            if self.enables() > before:
                return offset
        return None

    def look(self, offset):
        """relaunchable on its own, as tick calls it once a model is ready."""
        before = self.enables()
        self.o.manager.relaunchable(self.now + offset, copy.deepcopy(self.o.raw))
        return self.enables() > before

    def looks(self, start, end, step=15):
        for offset in range(start, end + 1, step):
            if self.look(offset):
                return offset
        return None

    # ---- what it is for ----

    def test_an_agent_that_stays_off_while_darkbloom_serves_is_enabled_after_the_wait(self):
        offset = self.run_ticks(0, 600)
        self.assertIsNotNone(offset)
        self.assertGreaterEqual(offset, OFF)
        self.assertLess(offset, OFF + 2 * LOOK)
        self.run_ticks(offset + 15, 3600)
        self.assertEqual(self.enables(), 1)  # enabled, and left enabled

    def test_not_at_the_first_sight(self):
        self.at(0)
        self.assertEqual(self.enables(), 0)
        self.assertIsNone(self.run_ticks(15, OFF - 15))
        self.assertEqual(self.enables(), 0)

    def test_the_switch_is_read_on_looks_apart_not_on_every_tick(self):
        self.assertIsNone(self.looks(0, OFF - 1))
        self.assertLessEqual(self.o.service_disabled.call_count, OFF // LOOK)

    def test_a_failed_enable_is_not_repeated_every_tick(self):
        self.o.enable_service = Mock(return_value=False)  # launchctl said no; the reading stays off
        self.run_ticks(0, 3600)
        self.assertGreaterEqual(self.enables(), 1)
        self.assertLessEqual(self.enables(), 3600 // manager.UNLOADED_RETRY_SECONDS)

    # ---- a stop typed in a Terminal ----

    def test_a_stop_whose_drain_shows_a_little_later_is_never_undone(self):
        """The agent is disabled at 0 while the provider still takes work, 'draining' shows at 45,
        the provider is gone from 135 and the stop's bootout unloaded the agent."""
        self.o.plist_path.parent.mkdir(parents=True, exist_ok=True)
        self.o.plist_path.write_bytes(plistlib.dumps({'ProgramArguments': ['darkbloom', 'start']}))
        self.o.service_loaded = Mock(return_value=False)
        for offset in (0, 15, 30):
            self.at(offset)
        self.o.raw['lifecycle'] = {'outcome': 'draining', 'remaining': 4}
        for offset in range(45, 121, 15):
            self.at(offset)
        self.o.raw['lifecycle'] = {'outcome': 'drained', 'remaining': 0}
        for offset in range(135, 3600, 15):
            self.at(offset, online=False, written=False)
        self.assertEqual(self.enables(), 0)
        self.assertEqual(self.o.bootstrap_service.call_count, 0)
        self.assertEqual(self.restores(), [])
        self.assertTrue(self.o.service_disabled())  # still off

    # ---- the count starts over ----

    def test_an_enabled_reading_forgets_the_sighting(self):
        self.assertIsNone(self.looks(0, 90))
        self.o.service_disabled.return_value = False  # someone enabled it
        self.assertIsNone(self.looks(105, 135))
        self.o.service_disabled.return_value = True  # and disabled it again
        offset = self.looks(150, 900)
        self.assertGreaterEqual(offset, 150 + OFF)
        self.assertEqual(self.enables(), 1)

    def test_a_drain_forgets_the_sighting(self):
        self.assertIsNone(self.looks(0, 120))
        self.o.raw['lifecycle'] = {'outcome': 'draining', 'remaining': 2}
        self.assertFalse(self.look(135))
        self.o.raw['lifecycle'] = {'outcome': 'serving'}  # a drain that was withdrawn
        offset = self.looks(150, 900)
        self.assertGreaterEqual(offset, 150 + OFF)

    def test_a_load_forgets_the_sighting(self):
        self.assertIsNone(self.looks(0, 120))
        self.o.raw['lifecycle'] = {'outcome': 'loading'}
        self.assertFalse(self.look(135))
        self.o.raw['lifecycle'] = {'outcome': 'serving'}
        offset = self.looks(150, 900)
        self.assertGreaterEqual(offset, 150 + OFF)

    def test_a_new_provider_session_forgets_the_sighting(self):
        self.assertIsNone(self.looks(0, 120))
        self.o.raw.update(started_at=self.now + 130, pid=3)  # Darkbloom restarted: a new session
        offset = self.looks(135, 900)
        self.assertGreaterEqual(offset, 135 + OFF)

    def test_a_long_gap_such_as_a_sleep_forgets_the_sighting(self):
        self.assertIsNone(self.looks(0, 90))
        later = 90 + GAP + 60
        self.assertFalse(self.look(later))
        offset = self.looks(later + 15, later + 900)
        self.assertGreaterEqual(offset, later + OFF)

    def forgets_while(self, hold, release):
        """A sighting seen up to 120 is forgotten by a look at 135 while `hold` is in place."""
        self.assertIsNone(self.looks(0, 120))
        hold()
        self.assertFalse(self.look(135))
        release()
        offset = self.looks(150, 900)
        self.assertGreaterEqual(offset, 150 + OFF)

    def test_a_pending_command_forgets_the_sighting(self):
        o = self.o
        self.forgets_while(lambda: o.state.update(pending={'kind': 'manual-start'}), lambda: o.state.pop('pending'))

    def test_a_requested_model_forgets_the_sighting(self):
        o = self.o
        self.forgets_while(lambda: o.state.update(requestedModel='b'), lambda: o.state.pop('requestedModel'))

    def test_a_running_worker_forgets_the_sighting(self):
        o = self.o
        self.forgets_while(
            lambda: setattr(o, 'worker', Mock(is_alive=Mock(return_value=True))), lambda: setattr(o, 'worker', None)
        )

    def test_a_command_in_flight_forgets_the_sighting(self):
        self.assertIsNone(self.looks(0, 120))
        with self.o.command_lock:
            self.assertFalse(self.look(135))
        offset = self.looks(150, 900)
        self.assertGreaterEqual(offset, 150 + OFF)

    # ---- when it must not act at all ----

    def test_the_manager_off_leaves_the_agent_alone(self):
        self.o.state['mode'] = 'observe'
        self.assertIsNone(self.looks(0, 1800))

    def test_the_guardians_manual_keep_leaves_the_agent_alone(self):
        self.o.manager.scope = {'selection': ['a']}
        self.assertIsNone(self.looks(0, 1800))

    def test_a_reading_that_failed_is_no_sighting(self):
        for reading in (None, False):
            with self.subTest(reading=reading):
                self.o.service_disabled.return_value = reading
                self.assertIsNone(self.looks(0, 600))
        self.assertEqual(self.enables(), 0)


if __name__ == '__main__':
    unittest.main()
