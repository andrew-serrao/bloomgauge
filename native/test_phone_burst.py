"""Phone readings that arrive together are all answered (Oct 1 20:11, "Demand history is
unavailable (502)" and "Daily earnings could not be refreshed" on the phone, nothing in
bloom.log). The phone page asks for many readings at once and Tailscale Serve opens one
connection to the phone listener for each. Python's default queue of 5 waiting connections
overflowed, macOS reset the rest, and Serve showed the phone a 502 for each of those. A slow
reading doesn't hold up the others, and a request that fails outside its route is logged."""

import http.client
import http.server
import sys
import threading
import time
import unittest
from unittest.mock import patch

import bloom_log
import collector
from test_remote import RemoteHTTPBase

# More than one page load asks for at once (Tailscale's log showed 11 resets in one millisecond).
BURST = 40


class PhoneBurstTests(RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        notes = patch.object(collector, 'request_notes', bloom_log.Throttle())
        notes.start()
        self.addCleanup(notes.stop)

    def burst(self, server, path='/api/remote', count=BURST):
        """`count` phone requests whose connections open at the same moment, as Serve opens them
        for one page load: each one's HTTP status, or the name of the error it ended with."""
        ready = threading.Barrier(count)
        outcomes, lock = [], threading.Lock()

        def one():
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=20)
            try:
                ready.wait(10)
                # The connection opens here, together with the others.
                connection.request('GET', f'/{self.remote.secret}{path}', headers=self.headers)
                response = connection.getresponse()
                response.read()
                outcome = response.status
            except (OSError, http.client.HTTPException, threading.BrokenBarrierError) as error:
                outcome = type(error).__name__
            finally:
                connection.close()
            with lock:
                outcomes.append(outcome)

        threads = [threading.Thread(target=one) for _ in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        return outcomes

    def test_both_listeners_queue_up_to_128_waiting_connections(self):
        self.assertTrue(issubclass(collector.ThreadingHTTPServer, http.server.ThreadingHTTPServer))
        self.assertEqual(collector.ThreadingHTTPServer.request_queue_size, 128)
        self.assertIsInstance(self.phone, collector.ThreadingHTTPServer)

    def test_a_burst_of_phone_readings_is_answered_in_full_while_a_slow_one_runs(self):
        entered, release = threading.Event(), threading.Event()
        real = collector.model_demand

        def slow(*args):
            # The demand card's reading, held up (as the zones reading can take 6 s).
            entered.set()
            release.wait(10)
            return real(*args)

        slow_status = []

        def read_slow():
            with self.read(self.phone, '/api/network/models?from=0', self.headers) as response:
                slow_status.append(response.status)

        with patch.object(collector, 'model_demand', slow):
            worker = threading.Thread(target=read_slow)
            worker.start()
            self.addCleanup(release.set)
            self.assertTrue(entered.wait(5))
            started = time.monotonic()
            outcomes = self.burst(self.phone)
            took = time.monotonic() - started
            self.assertEqual(slow_status, [])  # still waiting: the others didn't queue behind it
            release.set()
            worker.join(10)
        self.assertEqual(outcomes, [200] * BURST)
        self.assertLess(took, 10)
        self.assertEqual(slow_status, [200])

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS resets connections past the queue')
    def test_the_default_queue_of_5_loses_part_of_the_same_burst(self):
        # Shows the burst above is sharp enough to overflow Python's default queue on this Mac.
        stock = http.server.ThreadingHTTPServer(('127.0.0.1', 0), self.phone.RequestHandlerClass)
        self.assertEqual(stock.request_queue_size, 5)
        threading.Thread(
            target=stock.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        ).start()
        self.addCleanup(stock.server_close)
        self.addCleanup(stock.shutdown)
        for _ in range(3):
            outcomes = self.burst(stock)
            if set(outcomes) != {200}:
                break
        else:
            self.skipTest('this Mac accepted 3 bursts in full even with a queue of 5')
        self.assertIn(200, outcomes)
        lost = [outcome for outcome in outcomes if outcome != 200]
        self.assertTrue(lost)
        self.assertTrue(all(isinstance(outcome, str) for outcome in lost), lost)

    def test_a_request_that_fails_outside_its_route_is_logged_not_lost(self):
        # The demand card's route catches only bad input; anything else used to close the
        # connection unanswered with the traceback on the stderr the app discards.
        failing = patch.object(collector, 'model_demand', side_effect=RuntimeError('locked'))
        with failing:
            with self.assertLogs('bloom.collector', 'ERROR') as logs:
                for _ in range(2):
                    with self.assertRaises((http.client.HTTPException, OSError)):
                        self.read(self.phone, '/api/network/models?from=0', self.headers)
        self.assertEqual(len(logs.records), 1)  # at most once a minute
        self.assertEqual(logs.records[0].getMessage(), 'A request closed without an answer.')
        self.assertIs(logs.records[0].exc_info[0], RuntimeError)
        # The listener keeps answering.
        with self.read(self.phone, '/api/remote', self.headers) as response:
            self.assertEqual(response.status, 200)


if __name__ == '__main__':
    unittest.main()
