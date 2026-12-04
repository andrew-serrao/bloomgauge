import json
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

import machines
from bulk_macs import (
    BODY_MAX,
    MAX_ADD,
    PROBE_WORKERS,
    BulkError,
    candidates,
    default_name,
    outcome,
)
from collector import Collector
from machines import Machines, local_summary
from remote import PHONE_PORTS, CheckFailed
from test_remote import RemoteHTTPBase

NOW = 1800000030


def node(host, user=1, online=True, system='macOS', tags=None, dns=None):
    return {
        'HostName': host,
        'DNSName': (dns if dns is not None else f'{host}.tail1.ts.net') + '.',
        'OS': system,
        'Online': online,
        'UserID': user,
        **({'Tags': tags} if tags else {}),
    }


def tailnet(*peers, backend='Running', self_tags=None):
    return {
        'BackendState': backend,
        'Self': {**node('dashboard'), **({'Tags': self_tags} if self_tags else {})},
        'Peer': {f'key{i}': p for i, p in enumerate(peers)},
        'User': {'1': {'LoginName': 'me@example.com'}},
    }


class FakeRemote:
    def __init__(self, status=None, error=None):
        self.status, self.error = status, error
        self.binary = lambda: '/usr/local/bin/tailscale'

    def read(self, args):
        assert args == ['status', '--json']
        if self.error:
            raise self.error
        return self.status


def http_error(code):
    return urllib.error.HTTPError('https://x', code, 'x', {}, None)


class BulkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = Collector(Path(self.tmp.name))
        self.c.machines.clock = lambda: NOW
        self.fleet = self.c.machines
        self.bulk = self.c.bulk_macs
        self.macs = {}  # address -> installation, or an exception to raise

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.tmp.cleanup()

    def summary(self, address, hours=24):
        what = self.macs.get(address, socket.timeout())
        if isinstance(what, BaseException):
            raise what
        r = local_summary(self.c, hours, NOW)
        installation, name = what if isinstance(what, tuple) else (what, 'This Mac')
        r.update(installation=installation, deviceKey=None, name=name, chip='M1 Max', memoryGB=64)
        return r

    def serve(self, host, installation, port=8443, name='This Mac'):
        self.macs[f'https://{host}.tail1.ts.net:{port}'] = (installation, name)

    def wire(self):
        self.bulk.probe = self.summary
        self.fleet.fetcher = self.summary

    def wait(self):
        for _ in range(500):
            job = self.bulk.status()['job']
            if job and job['state'] != 'running':
                return job
            time.sleep(0.02)
        self.fail('the job never finished')

    def discover(self, *peers):
        self.wire()
        self.bulk.run({'action': 'discover'}, FakeRemote(tailnet(*peers)))
        return self.wait()

    # -- finding ----------------------------------------------------------------------------

    def test_only_online_macs_on_this_account_and_tagged_macs_are_asked(self):
        found, skipped = candidates(
            tailnet(
                node('mac-2'),
                node('mac-10'),
                node('mac-1'),
                node('asleep', online=False),
                node('iphone', system='iOS'),
                node('linux-box', system='linux'),
                node('someone-elses', user=2),
                node('tagged-mac', user=9, tags=['tag:mac']),
                node('odd-name', dns='odd.name.here.tail1'),
            )
        )
        self.assertEqual(
            [c['host'] for c in found], ['mac-1', 'mac-2', 'mac-10', 'tagged-mac']
        )  # a natural sort: mac-2 before mac-10
        self.assertEqual(
            skipped,
            {
                'offline': 1,
                'notMac': 2,
                'otherAccount': 1,
                'noAddress': 1,
                'truncated': 0,
            },
        )

    def test_a_tagged_or_disconnected_dashboard_mac_is_told_why(self):
        with self.assertRaisesRegex(BulkError, 'tagged'):
            candidates(tailnet(node('mac'), self_tags=['tag:server']))
        with self.assertRaisesRegex(BulkError, 'Open Tailscale'):
            candidates(tailnet(node('mac'), backend='Stopped'))

    def test_tailscale_missing_or_failing_is_a_plain_message(self):
        self.wire()
        for remote, words in (
            (None, 'Install Tailscale'),
            (FakeRemote(error=CheckFailed('Open Tailscale on this Mac.', 'x')), 'Open'),
            (FakeRemote(error=ValueError('bad json')), 'unreadable'),
        ):
            with self.assertRaisesRegex(BulkError, words):
                self.bulk.run({'action': 'discover'}, remote)
        no_binary = FakeRemote(tailnet())
        no_binary.binary = lambda: None
        with self.assertRaisesRegex(BulkError, 'Install Tailscale'):
            self.bulk.run({'action': 'discover'}, no_binary)
        self.assertIsNone(self.bulk.status()['job'])

    def test_each_mac_is_sorted_into_ready_or_the_reason_it_is_not(self):
        self.serve('mac-1', 'a' * 32)
        self.serve('mac-2', 'b' * 32, port=443, name='Rack 2')  # not on 8443: found on 443
        self.serve('mac-3', 'c' * 32)
        self.serve('mac-4', 'a' * 32)  # a copy of mac-1's install
        self.serve('mac-5', 'e' * 32)
        self.serve('mac-7', self.c.installation)
        self.macs['https://mac-6.tail1.ts.net:8443'] = http_error(403)
        self.macs['https://mac-8.tail1.ts.net:8443'] = http_error(404)
        self.macs['https://mac-9.tail1.ts.net:8443'] = ValueError('Mac summary is too large.')
        self.fleet.peers.append(
            {'name': 'Old', 'url': 'https://mac-5.tail1.ts.net:8443', 'installation': 'e' * 32}
        )
        job = self.discover(*(node(f'mac-{i}') for i in range(1, 11)))
        rows = {r['host']: r for r in job['rows']}
        self.assertEqual(job['state'], 'done')
        self.assertEqual((job['total'], job['done']), (10, 10))
        self.assertEqual(
            {h: r['status'] for h, r in rows.items()},
            {
                'mac-1': 'ready',
                'mac-2': 'ready',
                'mac-3': 'ready',
                'mac-4': 'duplicate',
                'mac-5': 'added',
                'mac-6': 'refused',
                'mac-7': 'this-mac',
                'mac-8': 'old',
                'mac-9': 'unreadable',
                'mac-10': 'silent',
            },
        )
        self.assertEqual(rows['mac-2']['url'], 'https://mac-2.tail1.ts.net:443')
        # A Mac nobody renamed is called by its Tailscale name; one that was renamed keeps its name.
        self.assertEqual(rows['mac-1']['name'], 'mac-1')
        self.assertEqual(rows['mac-2']['name'], 'Rack 2')
        self.assertEqual((rows['mac-1']['chip'], rows['mac-1']['memoryGB']), ('M1 Max', 64))
        self.assertIn('Same BloomGauge install as mac-1', rows['mac-4']['reason'])
        self.assertIn('another account', rows['mac-6']['reason'])
        # Ready Macs first, then the rest by name; no sort key leaks.
        self.assertEqual([r['status'] for r in job['rows']][:3], ['ready'] * 3)
        self.assertTrue(all('sort' not in r for r in job['rows']))
        # Nothing was added by looking.
        self.assertEqual(len(self.fleet.peers), 1)

    def test_every_phone_port_is_asked_and_the_first_good_one_wins(self):
        asked = []
        self.serve('mac-1', 'a' * 32, port=10000)
        self.serve('mac-1', 'a' * 32, port=443)
        self.bulk.probe = lambda address: asked.append(address) or self.summary(address)
        self.bulk.run({'action': 'discover'}, FakeRemote(tailnet(node('mac-1'))))
        job = self.wait()
        self.assertEqual(
            sorted(asked), sorted(f'https://mac-1.tail1.ts.net:{p}' for p in PHONE_PORTS)
        )
        self.assertEqual(job['rows'][0]['url'], 'https://mac-1.tail1.ts.net:443')

    def test_progress_is_counted_while_running_and_rows_wait_for_the_end(self):
        gate = threading.Event()
        self.serve('mac-1', 'a' * 32)

        def slow(address):
            gate.wait(5)
            return self.summary(address)

        self.bulk.probe = slow
        started = self.bulk.run({'action': 'discover'}, FakeRemote(tailnet(node('mac-1'))))
        self.assertEqual(started['job']['state'], 'running')
        self.assertEqual(started['job']['total'], 1)
        self.assertEqual(started['job']['rows'], [])
        # A second press joins the search that is running; an add cannot start beside it.
        again = self.bulk.run({'action': 'discover'}, FakeRemote(tailnet(node('mac-1'))))
        self.assertEqual(again['job']['id'], started['job']['id'])
        with self.assertRaisesRegex(BulkError, 'still running'):
            self.bulk.run(
                {'action': 'add-many', 'peers': [{'url': 'https://mac-1.tail1.ts.net:8443'}]}, None
            )
        self.assertTrue(self.fleet.operations.acquire(blocking=False))  # released after the refusal
        self.fleet.operations.release()
        gate.set()
        self.assertEqual(self.wait()['rows'][0]['status'], 'ready')

    def test_a_search_of_five_hundred_quiet_macs_asks_in_parallel(self):
        # Every Mac times out at once: the search must not run them one after another.
        peak = {'now': 0, 'max': 0}
        lock = threading.Lock()

        def silent(address):
            with lock:
                peak['now'] += 1
                peak['max'] = max(peak['max'], peak['now'])
            time.sleep(0.01)
            with lock:
                peak['now'] -= 1
            raise socket.timeout()

        self.bulk.probe = silent
        self.bulk.run(
            {'action': 'discover'}, FakeRemote(tailnet(*(node(f'mac-{i}') for i in range(500))))
        )
        job = self.wait()
        self.assertEqual((job['total'], job['done'], len(job['rows'])), (500, 500, 500))
        self.assertEqual({r['status'] for r in job['rows']}, {'silent'})
        self.assertGreater(peak['max'], 8)
        self.assertLessEqual(peak['max'], PROBE_WORKERS)

    # -- adding -----------------------------------------------------------------------------

    def add(self, peers):
        self.wire()
        self.bulk.run({'action': 'add-many', 'peers': peers}, None)
        return self.wait()

    def test_add_many_pins_each_install_names_it_and_saves_once(self):
        for i in range(1, 7):
            self.serve(f'mac-{i}', f'{i:032x}')
        self.serve('mac-7', f'{3:032x}')  # the same install as mac-3
        saves = []
        persist = self.fleet.persist
        self.fleet.persist = lambda: saves.append(1) or persist()
        job = self.add(
            [
                {'url': f'https://mac-{i}.tail1.ts.net:8443', 'name': f'Rack {i}'}
                for i in range(1, 5)
            ]
            + [
                {'url': 'https://mac-5.tail1.ts.net:8443'},  # no name: the Mac's own, else its host
                {'url': 'https://mac-6.tail1.ts.net:8443'},
                {'url': 'https://mac-7.tail1.ts.net:8443', 'name': 'Copy'},
                {'url': 'https://mac-1.tail1.ts.net:8443', 'name': 'Twice'},
                {'url': 'https://gone.tail1.ts.net:8443', 'name': 'Gone'},
                {'url': 'http://nope.example.com', 'name': 'Bad'},
                {'url': 'https://mac-2.tail1.ts.net:8443', 'name': ''},
            ]
        )
        by_name = {r['name']: r for r in job['rows']}
        self.assertEqual(job['state'], 'done')
        self.assertEqual(
            [r['status'] for r in job['rows']],
            ['added'] * 6 + ['already', 'duplicate', 'failed', 'invalid', 'invalid'],
        )
        self.assertEqual(
            [p['name'] for p in self.fleet.peers],
            ['Rack 1', 'Rack 2', 'Rack 3', 'Rack 4', 'mac-5', 'mac-6'],
        )
        self.assertEqual(by_name['Copy']['status'], 'already')
        self.assertIn('already in My Macs', by_name['Copy']['reason'])
        self.assertIn('No answer', by_name['Gone']['reason'])
        self.assertEqual(len(saves), 1)
        loaded = Machines(self.c, clock=lambda: NOW)
        self.assertEqual(loaded.peers, self.fleet.peers)
        loaded.close()
        # The single add is free again afterwards.
        self.serve('mac-8', f'{8:032x}')
        self.fleet.action(
            {'action': 'add', 'name': 'Eight', 'url': 'https://mac-8.tail1.ts.net:8443'}
        )
        self.assertEqual(len(self.fleet.peers), 7)

    def test_one_hundred_are_added_in_one_press_and_the_overflow_says_why(self):
        with patch.object(machines, 'LIMIT', 120):
            for i in range(130):
                self.serve(f'mac-{i}', f'{i + 1:032x}')
            peers = [
                {'url': f'https://mac-{i}.tail1.ts.net:8443', 'name': f'M{i}'}
                for i in range(MAX_ADD)
            ]
            job = self.add(peers)
            self.assertEqual({r['status'] for r in job['rows']}, {'added'})
            self.assertEqual(len(self.fleet.peers), 100)
            self.assertEqual(job['room'], 19)
            # 30 more: 19 fit, the rest are told the list is full, and nothing past the limit saves.
            job = self.add(
                [
                    {'url': f'https://mac-{i}.tail1.ts.net:8443', 'name': f'M{i}'}
                    for i in range(100, 130)
                ]
            )
            self.assertEqual([r['status'] for r in job['rows']].count('added'), 19)
            self.assertEqual([r['status'] for r in job['rows']].count('limit'), 11)
            self.assertIn('up to 120 Macs', job['rows'][-1]['reason'])
            self.assertEqual(len(self.fleet.peers), 119)
            self.assertEqual(self.bulk.room(), 0)

    def test_bad_requests_are_refused_before_any_work(self):
        for peers in ([], 'x', [{'name': 'No address'}], [{'url': 'u', 'extra': 1}], [5], None):
            with self.assertRaises(BulkError):
                self.bulk.run({'action': 'add-many', 'peers': peers}, None)
        with self.assertRaisesRegex(BulkError, f'1 to {MAX_ADD}'):
            self.bulk.run(
                {
                    'action': 'add-many',
                    'peers': [{'url': 'https://a.tail1.ts.net:8443'}] * (MAX_ADD + 1),
                },
                None,
            )
        for data in ({'action': 'discover', 'x': 1}, {'action': 'nope'}, {}):
            with self.assertRaises(BulkError):
                self.bulk.run(data, None)
        self.assertIsNone(self.bulk.status()['job'])
        self.assertTrue(self.fleet.operations.acquire(blocking=False))
        self.fleet.operations.release()

    def test_adding_waits_while_another_connection_is_being_checked(self):
        self.fleet.operations.acquire()
        try:
            with self.assertRaisesRegex(BulkError, 'already being checked'):
                self.bulk.run(
                    {'action': 'add-many', 'peers': [{'url': 'https://a.tail1.ts.net:8443'}]}, None
                )
        finally:
            self.fleet.operations.release()

    def test_a_failed_job_releases_the_lock_and_says_so(self):
        self.wire()
        with patch.object(self.bulk, 'plan', side_effect=RuntimeError('boom')):
            self.bulk.run(
                {'action': 'add-many', 'peers': [{'url': 'https://a.tail1.ts.net:8443'}]}, None
            )
            job = self.wait()
        self.assertEqual(job['state'], 'failed')
        self.assertIn('Adding stopped', job['error'])
        self.assertTrue(self.fleet.operations.acquire(blocking=False))
        self.fleet.operations.release()

    # -- small parts ------------------------------------------------------------------------

    def test_why_a_read_failed(self):
        self.assertEqual(outcome(http_error(403)), 'refused')
        self.assertEqual(outcome(http_error(404)), 'old')
        self.assertEqual(outcome(http_error(502)), 'old')
        for error in (
            urllib.error.URLError(ConnectionRefusedError()),
            socket.timeout(),
            TimeoutError(),
            ConnectionResetError(),
        ):
            self.assertEqual(outcome(error), 'silent')
        for error in (ValueError('x'), KeyError('x'), json.JSONDecodeError('x', '', 0)):
            self.assertEqual(outcome(error), 'unreadable')

    def test_names(self):
        self.assertEqual(default_name('Studio', 'mac-1'), 'Studio')
        self.assertEqual(default_name('This Mac', 'mac-1'), 'mac-1')
        self.assertEqual(default_name('', 'mac-1'), 'mac-1')
        self.assertEqual(default_name('x' * 80, 'mac-1'), 'x' * 48)
        self.assertEqual(default_name(None, ''), 'This Mac')

    def test_the_body_cap_fits_a_hundred_macs_with_the_longest_names(self):
        body = json.dumps(
            {
                'action': 'add-many',
                'peers': [{'name': '😀' * 48, 'url': 'https://' + 'a' * 195 + '.t.ts.net:8443'}]
                * MAX_ADD,
            },
            ensure_ascii=False,  # the browser sends UTF-8 as it is
        )
        self.assertLessEqual(len(body.encode()), BODY_MAX)
        self.assertGreater(len(body.encode()), BODY_MAX // 2)


class BulkHTTPTests(RemoteHTTPBase):
    """The same calls through the Mac listener: header, size and permission checks."""

    def post(self, server, body, headers=None):
        data = json.dumps(body).encode() if not isinstance(body, bytes) else body
        request = urllib.request.Request(
            f'http://127.0.0.1:{server.server_port}'
            + (f'/{self.remote.secret}' if server is self.phone else '')
            + '/api/machines',
            data=data,
            headers={
                'Content-Type': 'application/json',
                'X-Bloom-Action': 'machines',
                **(headers or {}),
            },
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            raw = error.read()
            return error.code, json.loads(raw) if raw.startswith(b'{') else {}

    def test_find_then_add_through_the_mac_listener(self):
        collector = self.local.RequestHandlerClass.collector
        status = tailnet(*(node(f'mac-{i}') for i in range(1, 4)))
        self.remote.binary = lambda: '/usr/local/bin/tailscale'
        self.remote.runner = lambda args: (0, json.dumps(status), '')

        def summary(address, hours=24):
            host = address.split('//')[1].split('.')[0]
            if address.endswith(':8443') and host != 'mac-3':
                r = local_summary(collector, hours, time.time())
                r.update(installation=f'{int(host[4:]):032x}', deviceKey=None)
                return r
            raise socket.timeout()

        collector.bulk_macs.probe = summary
        collector.machines.fetcher = summary
        code, body = self.post(self.local, {'action': 'discover'})
        self.assertEqual((code, body['job']['kind']), (200, 'discover'))
        for _ in range(200):
            code, body = self.post(self.local, {'action': 'discover-status'})
            if body['job']['state'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual(
            [(r['host'], r['status']) for r in body['job']['rows']],
            [('mac-1', 'ready'), ('mac-2', 'ready'), ('mac-3', 'silent')],
        )
        ready = [{'url': r['url'], 'name': r['name']} for r in body['job']['rows'] if r['url']]
        code, body = self.post(self.local, {'action': 'add-many', 'peers': ready})
        self.assertEqual(code, 200)
        for _ in range(200):
            code, body = self.post(self.local, {'action': 'discover-status'})
            if body['job']['state'] != 'running':
                break
            time.sleep(0.02)
        self.assertEqual([r['status'] for r in body['job']['rows']], ['added', 'added'])
        self.assertEqual([p['name'] for p in collector.machines.peers], ['mac-1', 'mac-2'])

    def test_errors_are_the_plain_message_and_the_old_actions_keep_their_size_cap(self):
        code, body = self.post(self.local, {'action': 'discover'})  # no Tailscale here
        self.assertEqual(code, 400)
        self.assertIn('Install Tailscale', body['error'])
        # The one-at-a-time actions still refuse anything over 1 KB.
        padded = {'action': 'rename', 'name': 'x', 'pad': 'y' * 2000}
        self.assertEqual(self.post(self.local, padded)[0], 400)
        self.assertEqual(self.post(self.local, {'action': 'rename', 'name': 'Studio'})[0], 200)
        # A body over the bulk cap is refused whatever it says.
        huge = json.dumps({'action': 'add-many', 'peers': [], 'pad': 'z' * BODY_MAX}).encode()
        self.assertEqual(self.post(self.local, huge)[0], 400)

    def test_the_phone_cannot_search_or_add_and_the_preview_cannot_either(self):
        for body in (
            {'action': 'discover'},
            {'action': 'discover-status'},
            {'action': 'add-many', 'peers': [{'url': 'https://a.tail1.ts.net:8443'}]},
        ):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.read(
                    self.phone,
                    '/api/machines',
                    {
                        **self.headers,
                        'Content-Type': 'application/json',
                        'X-Bloom-Action': 'machines',
                    },
                    json.dumps(body).encode(),
                )
            self.assertEqual(error.exception.code, 403)
        self.local.RequestHandlerClass.setup_preview = True
        self.assertEqual(self.post(self.local, {'action': 'discover'})[0], 403)
        self.assertEqual(self.post(self.local, {'action': 'discover-status'})[0], 403)


if __name__ == '__main__':
    unittest.main()
