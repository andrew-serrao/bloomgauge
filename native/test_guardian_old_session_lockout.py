"""Guardian G6: a lock-out in a session older than 3 h whose model was unloaded for hours
(test only, private). Known failure SU1 (work/reliability-research-2026-09-29/SIM-UNPAID-RECOVERY.md).

Found by the fault simulation (test_guardian_sim, seed 1 x 1 day; also GUARDIAN_SIM_CONTROLLER=both
in test_guardian_shadow_sim, where live reports the same 2 unpaid recoveries): Autopilot unloaded
gemma 12 min after the provider session started and kept it unloaded for ~4 h; a routing lock-out
began while it was unloaded. When Autopilot ended, live loaded gemma again in the same session
("Loaded ... again after Darkbloom unloaded it while idle"): warm, trusted, paid base, no job. The
stall ladder's session trigger armed after 10 warm minutes, but its episode starts at the session's
start, and `stall_recovery.assess` compares the episode limit (3 h) with wall time since then
(`now - last`), so it reads "Work stopped hours ago; ordinary idle handling applies." No test
request, no restart: the Mac stayed base-only until the user restarted Darkbloom 3 h in, and each
idle reload in between claimed a recovery that paid work never followed.

The Guardian must treat that session as it treats a fresh one (LockOutReplay): a test request
within 15 min of the reload and, if it doesn't lift the lock-out, a restart and paid work.
"""

import unittest

from fake_darkbloom import GEMMA
from test_guardian_replay import MINUTE, Replay, known, restarts, why

HOUR = 60 * MINUTE
GAP = 'SU1'
REASON = (
    "stall_recovery.assess caps the session trigger's episode by wall time since the session "
    "started (now - last > EPISODE_LIMIT_SECONDS), not by its warm time"
)


class OldSessionLockOutReplay(Replay):
    """Manager On (or Manual): steady gemma work, then Autopilot unloads gemma for ~4 h in the
    same session; the session is locked out meanwhile (sticky: a test request doesn't lift it,
    a new session does). Autopilot ends and live loads gemma again."""

    def autopilot(self, mac, on):
        db = mac.darkbloom
        table = db.read_config()
        if on:
            db.autopilot = {'enabled': True, 'active': True, 'paused': False, 'revision': 'su1',
                            'selected_models': [GEMMA], 'pinned_models': []}
            table['backend.model_autopilot'] = {'enabled': True, 'consent_recorded': True,
                                                'selected_models': [GEMMA], 'revision': 'su1'}
        else:
            db.autopilot = None
            table.pop('backend.model_autopilot', None)
        db.write_config(table)
        db.write_state()

    def old_locked_session(self, mac, manual=False):
        db = mac.darkbloom
        db.owner_api_key = 'owner-api-key'
        if manual:
            self.manual(mac, GEMMA)
        else:
            self.manager_on(mac)
        session = db.proc.started_at
        self.autopilot(mac, True)
        self.watch(mac, 2 * MINUTE)
        db.unload(GEMMA)  # Autopilot's own unload: not BloomGauge's to undo
        self.watch(mac, 3 * HOUR)
        db.lock_out()  # routing locks the session out while its model is unloaded
        self.watch(mac, 50 * MINUTE)
        self.assertEqual(db.proc.started_at, session, 'the session must be the old one')
        self.assertGreater(mac.clock.now - session, 3 * HOUR)
        self.autopilot(mac, False)
        back = lambda: bool(db.proc and db.proc.warm)
        self.assertTrue(self.watch(mac, 10 * MINUTE, until=back), 'live never loaded gemma again')
        self.assertEqual(db.proc.started_at, session, 'loaded again in the same session')
        self.assertTrue(db.proc.refused)
        return mac.clock.now

    def recovered(self, mac, since):
        db = mac.darkbloom
        self.watch(mac, 45 * MINUTE, until=lambda: self.paid_at(mac, since) is not None)
        probes = [p for p in db.probes if p[0] >= since]
        self.assertTrue(probes, why(mac, since, 'no test request in an old session locked out'))
        self.assertLessEqual(probes[0][0] - since, 15 * MINUTE, why(mac, since, 'late test request'))
        again = restarts(mac, since)
        self.assertTrue(again, why(mac, since, 'no restart after the test request'))
        paid = self.paid_at(mac, since)
        self.assertIsNotNone(paid, why(mac, since, 'still no paid work'))
        self.assertLessEqual(paid - since, 30 * MINUTE, why(mac, since, 'paid work came late'))

    def test_manager_on(self):
        mac = self.mac()
        self.recovered(mac, self.old_locked_session(mac))

    def test_manual_mode(self):
        mac = self.mac()
        self.recovered(mac, self.old_locked_session(mac, manual=True))


if __name__ == '__main__':
    unittest.main()
