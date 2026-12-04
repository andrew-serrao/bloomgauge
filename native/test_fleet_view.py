"""My Macs for hundreds of Macs: the reading loop (a real local HTTP server stands in for the
other Macs, read through machines.fetch_summary), the light summary, the table's rows, and the
sizes of both."""

from concurrent.futures import wait
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch

import machines
import test_machines
import test_remote

GEMMA = 'gemma'


class FakePeers:
    """One HTTP server that answers for many Macs: /peer-<n>/api/machines/summary. `down` Macs
    drop the connection, `slow` Macs answer after `slow_for` seconds (past READ_TIMEOUT), the rest
    answer after `latency`. Counts the reads each Mac got."""

    def __init__(self, template, clock):
        self.template, self.clock = template, clock
        self.down, self.slow = set(), set()
        self.latency, self.slow_for = 0.002, 0.8
        self.hits = {}
        self.lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            wbufsize = 65536  # headers and body in one send, or Nagle holds the body for 40 ms

            def log_message(self, *args):
                pass

            def do_GET(self):
                n = int(self.path.split('/')[1].split('-')[1])
                with outer.lock:
                    outer.hits[n] = outer.hits.get(n, 0) + 1
                if n in outer.down:
                    self.connection.close()
                    return
                time.sleep(outer.slow_for if n in outer.slow else outer.latency)
                now = outer.clock()
                report = dict(outer.template)
                to = int(now // 30) * 30
                report.update(
                    installation=f'{n:032x}',
                    deviceKey=f'{n:064x}',
                    name=f'Mac {n}',
                    at=now,
                    to=to,
                    **{'from': to - 24 * 3600},
                )
                body = json.dumps(report).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        class Server(ThreadingHTTPServer):
            request_queue_size = 128  # 32 reads connect at once

            def handle_error(self, request, client_address):
                pass  # a Mac that hung up on a slow reader

        self.server = Server(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f'http://127.0.0.1:{self.server.server_address[1]}'

    def url(self, n):
        return f'{self.base}/peer-{n}'

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class FleetLoopTests(unittest.TestCase):
    """The loop's turns driven by hand on the test clock, the reads real HTTP."""

    tearDown = test_machines.MachineTests.tearDown

    def setUp(self):
        test_machines.MachineTests.setUp(self)
        self.m = self.c.machines
        self.m.running = True  # as under Collector.start: a page request only collects
        self.peers = FakePeers(machines.local_summary(self.c, 24, self.now), lambda: self.now)
        self.patches = [
            patch('machines.origin', lambda v: v),
            patch('machines.READ_TIMEOUT', 0.3),
        ]
        for p in self.patches:
            p.start()

    def stop(self):
        for p in self.patches:
            p.stop()
        self.peers.close()

    def add(self, count):
        for n in range(1, count + 1):
            self.m.peers.append(
                {'name': f'Mac {n}', 'url': self.peers.url(n), 'installation': f'{n:032x}'}
            )

    def run_for(self, seconds, step=1, every=5):
        """The test clock moves on `step` s at a time; the page asks every `every` s; the loop
        ticks each step and its reads finish before the next."""
        for i in range(0, seconds, step):
            self.now += step
            snap = self.c.snapshot
            snap['at'] = snap['pulse']['updatedAt'] = self.now
            snap['pulse']['windows']['300'].update(start=self.now - 300, end=self.now)
            self.c.history.db.execute('UPDATE opt_coverage SET end=?', (self.now,))
            if i % every == 0:
                self.m.summary(24)
            self.m.tick(self.now)
            wait(list(self.m.pending.values()), timeout=20)

    def test_500_macs_with_a_tenth_asleep_stay_current(self):
        self.addCleanup(self.stop)
        self.add(499)
        self.peers.down = set(range(10, 500, 10))  # 49 of the 499 other Macs
        self.run_for(240)
        r = self.m.summary(24)
        down = len(self.peers.down)
        self.assertTrue(r['table'])
        self.assertEqual(r['total'], 500)
        self.assertEqual(r['counts']['attention'], down)
        self.assertEqual(r['counts']['serving'], 500 - down)
        self.assertEqual(sum(r['counts'].values()), 500)
        self.assertEqual(r['included'], 500 - down)
        self.assertEqual(r['rateMacs'], 500 - down)
        self.assertAlmostEqual(r['ratePerHour'], 0.15 * (500 - down))
        rows = self.m.rows(24)
        self.assertEqual(rows['matched'], 500)
        # The Macs that need a look come first, then the rest.
        self.assertTrue(all(row['group'] == 'attention' for row in rows['rows']))
        self.assertTrue(all(row['state'] == "Can't reach" for row in rows['rows']))

    def test_every_awake_mac_is_read_about_once_per_interval(self):
        self.addCleanup(self.stop)
        self.add(300)
        self.run_for(300)
        every = machines.interval(300)
        self.assertEqual(every, 60)
        counts = list(self.peers.hits.values())
        self.assertEqual(len(counts), 300)
        # 300 s at 60 s plus up to 6 s of jitter: 4 or 5 reads each, none left out or hammered.
        self.assertTrue(all(4 <= c <= 6 for c in counts), sorted(set(counts)))

    def test_a_mac_that_stays_asleep_is_read_less_and_never_slows_the_others(self):
        self.addCleanup(self.stop)
        self.add(40)
        self.peers.down = {1, 2, 3, 4}
        self.run_for(300)
        awake = [c for n, c in self.peers.hits.items() if n not in self.peers.down]
        asleep = [c for n, c in self.peers.hits.items() if n in self.peers.down]
        self.assertGreaterEqual(min(awake), 15)  # every 15 s, or 16.5 with the jitter
        self.assertLessEqual(max(asleep), 8)  # three tries, then 60, 120, 240 s apart
        status = {m['name']: m['status'] for m in self.m.collect(24)['rows']}
        self.assertEqual(status['Mac 1'], 'unreachable')
        self.assertEqual(status['Mac 5'], 'connected')

    def test_a_mac_that_wakes_is_back_within_its_back_off(self):
        self.addCleanup(self.stop)
        self.add(5)
        self.peers.down = {1}
        self.run_for(200)
        self.peers.down = set()
        self.run_for(machines.BACKOFF_MAX + 20)
        status = {m['name']: m['status'] for m in self.m.collect(24)['rows']}
        self.assertEqual(status['Mac 1'], 'connected')

    def test_sleepers_are_read_alongside_the_awake_not_one_after_another(self):
        self.addCleanup(self.stop)
        self.add(200)
        self.peers.slow = set(range(1, 201, 2))  # half of them answer after the 0.3 s timeout
        began = time.monotonic()
        for _ in range(12):
            self.m.summary(24)
            self.m.tick(self.now)
            wait(list(self.m.pending.values()), timeout=30)
        took = time.monotonic() - began
        status = [m['status'] for m in self.m.collect(24)['rows']]
        self.assertEqual(status.count('connected'), 101)
        self.assertEqual(status.count('unreachable'), 100)
        # 100 timeouts of 0.3 s one after another would be 30 s.
        self.assertLess(took, 12)

    def test_the_loop_reads_only_while_a_client_asked_in_the_last_minute(self):
        self.addCleanup(self.stop)
        self.add(5)
        self.m.summary(24)
        self.m.tick(self.now)
        wait(list(self.m.pending.values()), timeout=10)
        before = sum(self.peers.hits.values())
        self.assertEqual(before, 5)
        self.now += 30
        self.m.tick(self.now)  # asked 30 s ago: read again
        wait(list(self.m.pending.values()), timeout=10)
        self.assertEqual(sum(self.peers.hits.values()), 10)
        self.now += machines.INTEREST + 1
        self.m.tick(self.now)  # nobody asked for a minute: asleep
        self.assertEqual(self.m.asked, {})
        self.assertEqual(self.m.pending, {})
        self.assertEqual(sum(self.peers.hits.values()), 10)
        self.m.summary(24)  # asked again: reads again
        self.m.tick(self.now)
        wait(list(self.m.pending.values()), timeout=10)
        self.assertEqual(sum(self.peers.hits.values()), 15)

    def test_the_loop_thread_wakes_for_a_client_and_stops_with_the_collector(self):
        self.addCleanup(self.stop)
        self.m.running = False
        self.add(3)
        self.m.clock = time.time
        stop = threading.Event()
        thread = threading.Thread(target=self.m.loop, args=(stop,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(stop.set)
        for _ in range(100):
            if self.m.running:
                break
            time.sleep(0.02)
        self.assertTrue(self.m.running)
        self.m.summary(24)  # wakes the loop: no tick of ours
        for _ in range(100):
            if len(self.peers.hits) == 3 and not self.m.pending:
                break
            time.sleep(0.05)
        self.assertEqual(sorted(self.peers.hits), [1, 2, 3])
        stop.set()
        self.m.wake.set()
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertFalse(self.m.running)

    def test_a_reading_this_old_still_counts_in_a_big_list_and_not_in_a_small_one(self):
        self.addCleanup(self.stop)
        self.add(300)
        self.run_for(10)
        self.m.running = False
        self.m.schedule = lambda now, hours: None  # nothing reads again: the readings only age
        self.now += 100
        self.c.snapshot['at'] = self.c.snapshot['pulse']['updatedAt'] = self.now
        self.c.history.db.execute('UPDATE opt_coverage SET end=?', (self.now,))
        r = self.m.summary(24)
        self.assertEqual(r['counts']['attention'], 0, r['attention'])
        self.assertEqual(r['included'], 301 - 0)
        del self.m.peers[10:]
        r = self.m.summary(24)  # 10 Macs: a reading over 30 s old is Offline
        self.assertEqual(r['total'], 11)
        self.assertEqual(r['counts']['attention'], 10)


class FleetViewTests(unittest.TestCase):
    """The summary and the rows on a fleet whose Macs report each state."""

    tearDown = test_machines.MachineTests.tearDown
    report = test_machines.MachineTests.report

    # name -> what that Mac reports; the group it lands in
    SPEC = {
        '1': (
            {'chip': 'M1 Max', 'memoryGB': 64, 'ratePerHour': 0.20, 'recentPaidJobs': 5},
            'serving',
        ),
        '2': (
            {'chip': 'M1 Max', 'memoryGB': 64, 'ratePerHour': 0.10, 'recentPaidJobs': 2},
            'serving',
        ),
        '3': ({'chip': 'M1 Pro', 'memoryGB': 32, 'ratePerHour': 0.0, 'recentPaidJobs': 0}, 'idle'),
        '4': ({'ready': False, 'models': [], 'ratePerHour': None, 'reason': 'by-you'}, 'stopped'),
        '5': ({'ratePerHour': None, 'reason': 'not-running', 'recentPaidJobs': 0}, 'attention'),
        '6': ({'models': [], 'ratePerHour': None, 'ready': False, 'switching': True}, 'starting'),
        '7': ({'ratePerHour': None, 'ready': False}, 'starting'),
        '8': ({'unreachable': True}, 'attention'),
        '9': ({'stale': True}, 'attention'),
        '10': ({'reinstalled': True}, 'attention'),
        '11': ({'device': '1'}, 'attention'),  # the same physical Mac as 1
        '12': (
            {'chip': 'M2 Ultra', 'memoryGB': 192, 'ratePerHour': 0.50, 'recentPaidJobs': 9},
            'serving',
        ),
        '13': (
            {
                'ratePerHour': 0.05,
                'recentPaidJobs': 1,
                'models': ['Qwen3.5-9B', 'gpt-oss-20b'],
                'modelCount': 2,
            },
            'serving',
        ),
    }

    def setUp(self):
        test_machines.MachineTests.setUp(self)
        self.m = self.c.machines
        self.connected = False

        def fetch(url, hours):
            n = url.split('//')[1].split('.')[0][1:]
            extra, _ = self.SPEC[n]
            if self.connected and extra.get('unreachable'):
                raise OSError('asleep')
            installation = (
                'f' * 32 if self.connected and extra.get('reinstalled') else f'{int(n):032x}'
            )
            device = f'{int(extra.get("device", n)):064x}'
            keys = (
                'chip',
                'memoryGB',
                'ratePerHour',
                'recentPaidJobs',
                'models',
                'modelCount',
                'ready',
                'switching',
                'reason',
                'pause',
            )
            fields = {k: extra[k] for k in keys if k in extra}
            if extra.get('stale') and self.connected:
                fields['at'] = self.now - 600
            return self.report(hours, installation=installation, device=device, **fields)

        self.m.fetcher = fetch
        for n in self.SPEC:
            self.m.action(
                {'action': 'add', 'name': f'Mac {n}', 'url': f'https://m{n}.test.ts.net:8443'}
            )
        self.connected = True

    def settle(self):
        for _ in range(4):
            self.m.summary(24)
            wait(list(self.m.pending.values()), timeout=5)

    def test_counts_by_state(self):
        before = self.m.summary(24)  # nothing read yet: a Mac not read is still starting
        self.assertEqual(before['counts']['starting'], 13)
        self.settle()
        r = self.m.summary(24)
        self.assertEqual(
            r['counts'], {'serving': 5, 'idle': 1, 'starting': 2, 'stopped': 1, 'attention': 5}
        )
        self.assertEqual(r['total'], 14)
        self.assertTrue(r['table'])
        self.assertEqual(r['machines'], [])
        # The home banner's: Stopped, Offline, Can't reach and Not earning (not the changed or duplicate Mac).
        self.assertEqual(r['problems'], 4)
        self.assertEqual([a['name'] for a in r['attention']], ['Mac 4', 'Mac 5', 'Mac 8', 'Mac 9'])
        self.assertEqual(
            {a['state'] for a in r['attention']},
            {'Stopped', 'Not earning', "Can't reach", 'Offline'},
        )
        self.assertEqual(r['counted'], 12)

    def test_a_paused_mac_is_not_one_that_needs_a_look(self):
        # Mac 4 stopped by you is a problem; held on purpose (Pause on battery) it is not, though
        # to every build it is still Stopped, in the Stopped group, with the reason by-you.
        held = (
            {
                'ready': False,
                'models': [],
                'ratePerHour': None,
                'reason': 'by-you',
                'pause': 'battery',
            },
            'stopped',
        )
        with patch.dict(self.SPEC, {'4': held}):
            self.settle()
            r = self.m.summary(24)
            rows = {row['name']: row for row in self.m.rows(24, limit=100)['rows']}
        self.assertEqual(r['problems'], 3)
        self.assertEqual([a['name'] for a in r['attention']], ['Mac 5', 'Mac 8', 'Mac 9'])
        self.assertEqual(r['paused'], 1)
        self.assertEqual(
            r['pausedMacs'], [{'installation': f'{4:032x}', 'name': 'Mac 4', 'by': 'battery'}]
        )
        self.assertEqual(r['counts']['stopped'], 1)
        row = rows['Mac 4']
        self.assertEqual(
            (row['state'], row['group'], row['reason'], row['pause']),
            ('Stopped', 'stopped', 'by-you', 'battery'),
        )
        # Every other row has none.
        self.assertTrue(all(x['pause'] is None for n, x in rows.items() if n != 'Mac 4'))

    def test_a_stop_of_your_own_is_still_a_problem_and_nothing_is_paused(self):
        self.settle()
        r = self.m.summary(24)
        self.assertEqual(r['problems'], 4)
        self.assertEqual(r['paused'], 0)
        self.assertEqual(r['pausedMacs'], [])

    def test_each_mac_is_in_the_group_its_spec_says(self):
        self.settle()
        rows = {row['name']: row['group'] for row in self.m.rows(24, limit=100)['rows']}
        for n, (_, group) in self.SPEC.items():
            self.assertEqual(rows[f'Mac {n}'], group, n)
        self.assertEqual(rows['This Mac'], 'serving')

    def test_the_summary_lists_the_top_models_without_every_mac_and_the_chips(self):
        self.settle()
        r = self.m.summary(24)
        top = r['models'][0]
        self.assertEqual(top['model'], GEMMA)
        self.assertEqual(top['macs'], [])
        self.assertGreater(top['count'], 5)
        self.assertEqual(r['modelCount'], 3)
        chips = {c['label']: c['count'] for c in r['chips']}
        self.assertEqual(chips['M1 Max · 64 GB'], 2)
        self.assertEqual(chips['M2 Ultra · 192 GB'], 1)

    def test_a_small_fleet_gets_every_row_in_the_summary_as_before(self):
        for n in list(self.SPEC)[3:]:
            self.m.action({'action': 'remove', 'installation': f'{int(n):032x}'})
        self.settle()
        r = self.m.summary(24)
        full = self.m.snapshot(24)
        self.assertFalse(r['table'])
        self.assertEqual(r['total'], 4)
        self.assertEqual([x['name'] for x in r['machines']], [x['name'] for x in full['machines']])
        self.assertEqual([m['macs'] for m in r['models']], [m['macs'] for m in full['models']])
        self.assertEqual(
            r['counts'], {'serving': 3, 'idle': 1, 'starting': 0, 'stopped': 0, 'attention': 0}
        )
        self.assertEqual(r['ratePerHour'], full['ratePerHour'])
        self.assertNotIn('view', full)  # no view asked: today's reply

    def test_rows_come_attention_first_then_by_name_in_pages(self):
        self.settle()
        names = [r['name'] for r in self.m.rows(24, limit=100)['rows']]
        self.assertEqual(
            names,
            ['Mac 10', 'Mac 11', 'Mac 5', 'Mac 8', 'Mac 9', 'Mac 4', 'Mac 6', 'Mac 7', 'Mac 3']
            + ['Mac 1', 'Mac 12', 'Mac 13', 'Mac 2', 'This Mac'],
        )
        page = self.m.rows(24, offset=5, limit=4)
        self.assertEqual([r['name'] for r in page['rows']], ['Mac 4', 'Mac 6', 'Mac 7', 'Mac 3'])
        self.assertEqual((page['total'], page['matched'], page['offset']), (14, 14, 5))
        self.assertEqual(self.m.rows(24, offset=12, limit=25)['rows'][-1]['name'], 'This Mac')
        self.assertEqual(self.m.rows(24, offset=14, limit=25)['rows'], [])

    def test_filters_and_sorts(self):
        self.settle()
        rows = self.m.rows
        self.assertEqual(rows(24, state='stopped')['matched'], 1)
        self.assertEqual(rows(24, state='serving', sort='name')['rows'][0]['name'], 'Mac 1')
        self.assertEqual(
            [r['name'] for r in rows(24, chip='M1 Max · 64 GB')['rows']], ['Mac 1', 'Mac 2']
        )
        self.assertEqual([r['name'] for r in rows(24, q='ULTRA')['rows']], ['Mac 12'])
        self.assertEqual([r['name'] for r in rows(24, q='gpt-oss')['rows']], ['Mac 13'])
        self.assertEqual([r['name'] for r in rows(24, model='Qwen3.5-9B')['rows']], ['Mac 13'])
        self.assertEqual(rows(24, q='nothing like it')['matched'], 0)
        # Largest pace first; a Mac with no reading last. Largest pay likewise.
        now = rows(24, sort='now', limit=100)['rows']
        self.assertEqual([r['name'] for r in now[:3]], ['Mac 12', 'Mac 1', 'This Mac'])
        self.assertTrue(all(r['ratePerHour'] is None for r in now[-8:]))
        self.assertEqual(rows(24, sort='now', direction='asc')['rows'][0]['name'], 'Mac 3')
        pay = rows(24, sort='pay', limit=100)['rows']
        self.assertEqual(pay[0]['knownInferenceUsd'], max(r['knownInferenceUsd'] or 0 for r in pay))
        self.assertEqual(rows(24, sort='name', direction='desc')['rows'][0]['name'], 'This Mac')
        self.assertEqual(rows(24, sort='chip')['rows'][0]['class'], 'Apple Silicon')

    def test_bad_requests_are_refused(self):
        for kw in (
            {'offset': -1},
            {'offset': 'x'},
            {'limit': 0},
            {'limit': machines.MAX_PAGE + 1},
            {'sort': 'secret'},
            {'direction': 'sideways'},
            {'state': 'online'},
            {'q': 'x' * 161},
            {'chip': 5},
        ):
            with self.assertRaises(ValueError, msg=kw):
                self.m.rows(24, **kw)
        with self.assertRaises(ValueError):
            self.m.rows(2)

    def test_a_row_carries_no_more_than_the_table_draws(self):
        self.settle()
        row = self.m.rows(24, q='Mac 1', limit=1)['rows'][0]
        self.assertEqual(
            set(row),
            {
                'installation',
                'name',
                'local',
                'url',
                'status',
                'state',
                'group',
                'reason',
                'pause',
                'class',
                'models',
                'modelCount',
                'ratePerHour',
                'rateWindowSeconds',
                'knownInferenceUsd',
                'included',
                'at',
                'optimizer',
                'strategy',
            },
        )
        self.assertNotIn('deviceKey', row)
        self.assertLess(len(json.dumps(row)), 600)


class BigFleetSizeTests(unittest.TestCase):
    """500 Macs answering at once: the table's two requests stay small."""

    tearDown = test_machines.MachineTests.tearDown
    report = test_machines.MachineTests.report

    def setUp(self):
        test_machines.MachineTests.setUp(self)
        self.m = self.c.machines

        def fetch(url, hours):
            n = int(url.split('//')[1].split('.')[0][1:])
            return self.report(
                hours,
                installation=f'{n:032x}',
                device=f'{n:064x}',
                name=f'Studio Mac {n}',
                chip=('M1', 'M1 Pro', 'M1 Max', 'M2 Max')[n % 4],
                memoryGB=(32, 64)[n % 2],
                models=[GEMMA, 'Qwen3.5-9B', 'gpt-oss-20b'][: 1 + n % 3],
                modelCount=1 + n % 3,
                modelRates=[{'model': GEMMA, 'ratePerHour': 0.1}],
                ratePerHour=0.1,
            )

        self.m.fetcher = fetch
        for n in range(1, machines.LIMIT):
            self.m.action(
                {
                    'action': 'add',
                    'name': f'Studio Mac {n}',
                    'url': f'https://m{n}.test.ts.net:8443',
                }
            )
        for _ in range(12):
            self.m.summary(24)
            wait(list(self.m.pending.values()), timeout=10)

    def test_summary_plus_a_page_of_rows_is_small_at_any_size(self):
        summary = json.dumps(self.m.summary(24))
        rows = json.dumps(self.m.rows(24, limit=machines.PAGE))
        full = json.dumps(self.m.snapshot(24))
        self.assertEqual(self.m.summary(24)['total'], machines.LIMIT)
        self.assertLess(len(summary) + len(rows), 30 * 1024, (len(summary), len(rows)))
        self.assertGreater(len(full), 400 * 1024)  # what every refresh was without this

    def test_the_most_a_page_can_ask_for_is_still_small(self):
        rows = json.dumps(self.m.rows(24, limit=machines.MAX_PAGE))
        self.assertLess(len(rows), 60 * 1024)


class FleetViewHTTPTests(unittest.TestCase):
    setUp = test_remote.RemoteHTTPTests.setUp
    tearDown = test_remote.RemoteHTTPTests.tearDown
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def get(self, server, path, headers=None):
        with self.read(server, path, headers or {}) as response:
            return json.load(response)

    def test_summary_and_rows_on_the_dashboard_and_the_phone(self):
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            r = self.get(server, '/api/machines?hours=24&view=summary', headers)
            self.assertEqual((r['view'], r['table'], r['total']), ('summary', False, 1))
            self.assertEqual(len(r['machines']), 1)
            self.assertEqual(r['canManage'], server is self.local)
            rows = self.get(server, '/api/machines/rows?hours=24&limit=5&sort=name', headers)
            self.assertEqual((rows['total'], rows['matched'], len(rows['rows'])), (1, 1, 1))
            self.assertEqual(rows['canManage'], server is self.local)
            self.assertEqual(rows['rows'][0]['local'], True)
        # Today's reply without a view.
        self.assertNotIn('view', self.get(self.local, '/api/machines'))

    def test_the_phone_still_needs_its_owner_for_the_new_paths(self):
        for path in ('/api/machines?view=summary', '/api/machines/rows'):
            self.denied(self.phone, path, {'Host': test_remote.HOST + ':8443'})
            self.denied(
                self.phone, path, {**self.headers, 'Tailscale-User-Login': 'different@example.com'}
            )

    def test_bad_queries_are_refused(self):
        for q in (
            '/api/machines?view=everything',
            '/api/machines?view=summary&view=summary',
            '/api/machines?limit=5',
            '/api/machines/summary?view=summary',
            '/api/machines/rows?view=summary',
            '/api/machines/rows?limit=0',
            '/api/machines/rows?limit=101',
            '/api/machines/rows?offset=-1',
            '/api/machines/rows?sort=secret',
            '/api/machines/rows?state=online',
            '/api/machines/rows?hours=2',
            '/api/machines/rows?q=a&q=b',
            '/api/machines/rows?url=x',
        ):
            with self.assertRaises(urllib.error.HTTPError, msg=q) as error:
                self.read(self.local, q)
            self.assertEqual(error.exception.code, 400, q)


if __name__ == '__main__':
    unittest.main()
