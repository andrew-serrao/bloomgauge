"""Oct 24 (Andrew, "plan decision 2"), replayed end to end on the fake Darkbloom: BloomGauge's own
drain timed out, which left Darkbloom running with admission closed and its launch agent disabled;
the provider then died. BloomGauge turns the agent back on and starts Darkbloom once; a provider
the user stopped stays stopped (the same readings, a different cause)."""

import unittest

import test_guardian_replay as base
from fake_darkbloom import GEMMA, QWEN

MINUTE = 60
COMMANDS = ('start', 'switch', 'restart', 'stop')


def hidden_request(mac, minutes):
    """A request Darkbloom accepts in the instant before a drain begins, which no reading before
    the command could show. The first drain finds it running for `minutes`; the fake's drain waits,
    gives up at its 600-s deadline and, as Darkbloom 0.10.0 does, leaves admission closed with the
    launch agent disabled."""
    db = mac.darkbloom
    real = db.drain
    base.timed_out_drains(db)
    graceful = db.drain
    arrived = {}

    def drain(argv, kwargs, deadline, timeout, force=False):
        if force:
            return real(argv, kwargs, deadline, timeout, force=True)
        proc = db.proc
        if proc and not arrived:
            arrived['at'] = mac.clock.time()
            proc.active_until = arrived['at'] + minutes * MINUTE
        return graceful(argv, kwargs, deadline, timeout)

    db.drain = drain
    return arrived


class DeadBehindDisabledAgentReplay(base.StartMoves, base.Replay):
    def timed_out_drain(self):
        """Qwen serves by hand, the Manager goes home to Gemma into a 90-minute request, and the
        drain times out. Returns the Mac with the old session still running."""
        mac = self.mac(version='0.10.0')
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        self.manual(mac, QWEN)
        request = hidden_request(mac, 90)
        self.assertIsNone(mac.ui_on())
        mac.run(25 * MINUTE, until=lambda: mac.raw().get('lifecycle', {}).get('outcome') == 'timedOut')
        self.assertTrue(request, 'the Manager never moved, so the request never arrived')
        self.assertTrue(mac.darkbloom.disabled, 'the drain left the launch agent enabled')
        return mac

    def sent(self, mac, since):
        """The commands BloomGauge itself sent since `since`: (provider commands, launchctl enables)."""
        db = mac.darkbloom
        mine = [(at, argv) for i, (at, argv) in enumerate(db.commands) if at >= since and i not in db.by_user]
        provider = [a for _, a in mine if a[0] == str(db.bin) and len(a) > 1 and a[1] in COMMANDS]
        enables = [a for _, a in mine if a[:2] == ['/bin/launchctl', 'enable']]
        return provider, enables

    def test_a_provider_that_dies_behind_its_own_disabled_agent_is_turned_back_on_and_started_once(self):
        mac = self.timed_out_drain()
        died = mac.clock.time()
        mac.darkbloom.crash()  # the watchdog cannot relaunch a disabled job
        earned = mac.run(10 * MINUTE, until=lambda: mac.darkbloom.earning_ready())
        self.assertTrue(earned, 'Darkbloom never earned again within 10 minutes of dying')
        mac.run(40 * MINUTE)
        provider, enables = self.sent(mac, died)
        self.assertEqual(len(enables), 1, enables)
        self.assertEqual([a[1] for a in provider], ['start'], provider)
        self.assertFalse(mac.darkbloom.disabled)
        self.assertTrue(mac.darkbloom.earning_ready())
        self.assertEqual(mac.app.state['mode'], 'demand')
        notices = [e for e in mac.events(('manager-notice',)) if e[0] >= died and 'turned it back on' in e[3]]
        self.assertEqual(len(notices), 1, notices)
        self.assertIn('restart switch was off', str(notices[0]))

    def test_a_provider_the_user_stopped_after_the_timed_out_drain_stays_stopped(self):
        mac = self.timed_out_drain()
        mac.run(30 * MINUTE)  # the drain's own owed start is long over
        self.assertTrue(mac.darkbloom.proc, 'the provider is not running to be stopped')
        mac.darkbloom.user_run('stop', '--force')  # `darkbloom stop --force` on the Mac
        stopped = mac.clock.time()
        mac.run(60 * MINUTE)
        self.assertEqual(self.sent(mac, stopped), ([], []))
        self.assertIsNone(mac.darkbloom.proc)


if __name__ == '__main__':
    unittest.main()
