"""G3's "Macs like this one" reading (GuardianVerdict.peers) on the live stall ladder's inputs.

Darkbloom's public request counter counts BloomGauge's own served test request, so a window with
only that request is still quiet (stall_recovery.quiet_run, given the test request's time). The
ladder passes this spell's test request times and this Mac's usual share on the model
(stall_recovery.assess); G3 read the same windows with neither, so it ended the quiet run at a
test request (shorter quiet, or none: no peer stall where the ladder saw one) and never used the
network level. G11 reads G3's 'peers_busy'."""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import guardian_verdict as gv
import stall_control
import stall_recovery as sr
from stall_control import StallControl
from test_guardian_drought import windows
from test_guardian_quiet import NOW, QWEN, qwen_history
from test_guardian_verdict import ACCOUNT, DEVICE, Mac, daemon

M, H = 60, 3600
BUSY = (120,) * 5  # requests an hour: over PEER_MIN_REQ_H, PEER_MIN_PEERS Macs


class G3PeersTests(unittest.TestCase):
    def setUp(self):
        self.mac = mac = Mac(self)
        qwen_history(mac, end=NOW - 3 * H)
        self.last = NOW - 35 * M
        mac.covered(NOW - 30 * 86400, NOW - 20)
        mac.awake(NOW - 3 * H, NOW)
        mac.ready(NOW - 3 * H, NOW, model=QWEN)
        mac.jobs(NOW - 3 * H, self.last, every=30, model=QWEN)
        mac.base(NOW - 3 * H, NOW)
        mac.network(NOW - 3 * H, NOW, active=100.0, warm=100.0, model=QWEN)
        self.raw = {
            **daemon(NOW, NOW - 5 * H), 'advertised_models': [QWEN], 'warm_models': [QWEN]
        }  # fmt: skip

    def live_probes(self):
        """The test request times the live ladder passes for this episode, read by StallControl
        itself from the same opt_events rows (observations' probe attempts, busy ones dropped,
        and own_tests), bounded as stall_recovery.assess bounds them from the episode start."""
        control = StallControl(
            SimpleNamespace(store=self.mac.store, lock=threading.RLock()),
            keychain=lambda: None,
            route=Mock(),
            local=Mock(),
        )
        attempts = control.observations(ACCOUNT, DEVICE, NOW)[2]
        tests = control.own_tests(ACCOUNT, DEVICE, NOW)
        return [a['at'] for a in attempts if a['step'] == 'probe' and a['at'] >= self.last] + [
            t for t in tests if t >= self.last - sr.PROBE_LAG_SECONDS
        ]

    def mark(self, peers, at, requests):
        """This Mac's public counter: `requests` in the window `at` falls in."""
        for w in peers:
            if w['start'] <= at < w['at'] and w['start'] > self.last:
                w['requests'] = requests

    def ladder_probe(self, at, reply='served'):
        """One ladder test request as StallControl records it: 'stall-probe' at dispatch, then
        'stall-nudge' with the reply's words ~0.6 s later."""
        self.mac.event(at, 'stall-probe', model=QWEN)
        self.mac.event(at + 0.6, 'stall-nudge', detail=reply, model=QWEN)

    def read(self, peers, **context):
        """G3's verdict and live's peer_stall on the same windows and event rows."""
        usual = sr.usual_share(context.get('usual'), QWEN)
        live = sr.peer_stall(peers, QWEN, NOW, self.live_probes(), usual)
        v = self.mac.verdict(NOW, raw=self.raw, peers=peers, **context).current()
        return v, live

    def served(self, at, peers, **context):
        """B15's test request ('switch-probe') served at `at`, this Mac's only request in that
        window."""
        self.mark(peers, at, 1)
        self.mac.event(at, 'switch-probe', model=QWEN)
        return self.read(peers, **context)

    def test_a_test_request_in_the_newest_window_still_finds_the_peer_stall(self):
        peers = windows(self.last + 60, NOW - 60, model=QWEN, cell_rates=BUSY)
        v, live = self.served(NOW - 6 * M, peers)
        self.assertIsNone(sr.peer_stall(peers, QWEN, NOW))  # without the probe: no quiet run
        self.assertTrue(live['busy'])
        self.assertEqual(v['peers']['busy'], live['busy'])
        self.assertEqual(v['peers']['quietSeconds'], live['seconds'])
        self.assertIn('peers_busy', v['reasons'])

    def test_a_test_request_mid_spell_does_not_cut_the_quiet_short(self):
        peers = windows(self.last + 60, NOW - 60, model=QWEN, cell_rates=BUSY)
        v, live = self.served(NOW - 18 * M, peers)
        cut = sr.peer_stall(peers, QWEN, NOW)  # the old reading: only the windows after it
        self.assertLess(cut['seconds'], live['seconds'])
        self.assertEqual(v['peers']['quietSeconds'], live['seconds'])
        self.assertEqual(v['peers']['busy'], live['busy'])

    def test_the_network_level_needs_this_macs_usual_share_as_live(self):
        peers = windows(self.last + 60, NOW - 60, model=QWEN, cell_rates=(120,) * 2)
        for w in peers:
            w['chip_rates'], w['all_rates'] = (120,) * 2, (120,) * 8
        for usual, busy in ((None, False), ({QWEN: 0.2}, False), ({QWEN: 0.8}, True)):
            context = {} if usual is None else {'usual': usual}
            v, live = self.served(NOW - 6 * M, [dict(w) for w in peers], **context)
            self.assertEqual((v['peers']['busy'], live['busy']), (busy, busy), usual)

    def test_the_ladders_probe_and_its_reply_are_one_request(self):
        # Review: G3 counted 'stall-nudge' as a second test request, hiding a paid one.
        for requests, quiet in ((1, True), (2, False)):
            with self.subTest(requests=requests):
                self.setUp()
                peers = windows(self.last + 60, NOW - 60, model=QWEN, cell_rates=BUSY)
                self.mark(peers, NOW - 6 * M, requests)
                self.ladder_probe(NOW - 6 * M)
                v, live = self.read(peers)
                self.assertEqual(live is not None, quiet)
                self.assertEqual(v['peers'] is not None, quiet)
                if quiet:
                    self.assertEqual(v['peers']['quietSeconds'], live['seconds'])

    def test_a_probe_that_came_back_busy_was_no_test_request(self):
        # Darkbloom was working on a real request: that request ends the quiet run, as live.
        peers = windows(self.last + 60, NOW - 60, model=QWEN, cell_rates=BUSY)
        self.mark(peers, NOW - 6 * M, 1)
        self.ladder_probe(NOW - 6 * M, reply='Test request ' + stall_control.BUSY_DETAIL)
        self.assertEqual(self.live_probes(), [])
        v, live = self.read(peers)
        self.assertIsNone(live)
        self.assertIsNone(v['peers'])

    def test_the_drought_reads_the_same_test_requests(self):
        # Macs like this one idle and demand high (class_drought): the same probe list.
        cases = (('served', 1, True), ('served', 2, False), (stall_control.BUSY_DETAIL, 1, False))
        for reply, requests, found in cases:
            with self.subTest(reply=reply, requests=requests):
                self.setUp()
                peers = windows(self.last + 60, NOW - 60, model=QWEN, cell_rates=(0,) * 5)
                self.mark(peers, NOW - 6 * M, requests)
                self.ladder_probe(NOW - 6 * M, reply=reply)
                live = sr.class_drought(peers, QWEN, NOW, self.live_probes())
                v = self.mac.verdict(NOW, raw=self.raw, peers=peers).current()
                self.assertEqual(live is not None, found)
                self.assertEqual(v.get('drought'), live)

    def test_only_recorded_test_requests_count(self):
        late = 900 + stall_control.BUSY_PROBE_SECONDS + 1
        events = [
            (100, 'stall-probe', QWEN, ''),
            (100.6, 'stall-nudge', QWEN, 'served'),
            (200, 'switch-probe', QWEN, ''),
            (300, 'warm-probe', QWEN, ''),
            (400, 'nudge-test', QWEN, ''),
            (500, 'stall-probe', QWEN, ''),
            (500.6, 'stall-nudge', QWEN, 'Test request ' + stall_control.BUSY_DETAIL),
            (900, 'stall-probe', QWEN, ''),  # its busy reply was too late to be its own
            (late, 'stall-nudge', QWEN, stall_control.BUSY_DETAIL),
        ]
        self.assertEqual(gv.test_requests(events, 0), [100, 200, 900])
        self.assertEqual(gv.test_requests(events, 150), [200, 900])

    def test_collector_context_reads_the_ladders_usual_share(self):
        shares = Mock(return_value={QWEN: 0.8})
        c = SimpleNamespace(
            account='acct',
            demand_identity=lambda: ('acct', 'dev'),
            optimizer=SimpleNamespace(
                lock=threading.Lock(), state={}, stall=SimpleNamespace(usual_shares=shares)
            ),
            hardware={},
            network_evidence=SimpleNamespace(own_windows=lambda now: [{'at': now}]),
        )
        self.assertEqual(gv.collector_context(c, NOW)['usual'], {QWEN: 0.8})
        shares.assert_called_once_with('acct', 'dev', NOW)
        c.network_evidence = SimpleNamespace(own_windows=lambda now: [])
        self.assertNotIn('usual', gv.collector_context(c, NOW))  # as live: only with peers


if __name__ == '__main__':
    unittest.main()
