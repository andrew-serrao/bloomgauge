"""One collector per data folder; a port that another program holds no longer stops BloomGauge.

Covers single_instance.py, the collector's start (run for real through runtime-entry.py, in
setup preview), runtime-entry.py's start log and App.swift's collector start policy. Nothing
here goes near the live app: every collector gets its own temporary data folder and test ports
(never 8765 or 8766), and only this test's own processes are ever stopped.
"""

import errno
import fcntl
import json
import os
import pathlib
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import single_instance
from single_instance import (
    ANOTHER_COPY_EXIT,
    AnotherCopy,
    bloom_answers,
    command_of,
    dashboard_server,
    orphaned_collector,
    other_user_copy,
    own_collectors,
    owner_and_parent,
    phone_server,
    remember_port,
    remembered_port,
    stop_orphans,
    take_lock,
    taking_over,
    watch_parent,
)

NATIVE = pathlib.Path(__file__).resolve().parent
LIVE_PORTS = (8765, 8766)


def free_port():
    while True:
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        if port not in LIVE_PORTS:
            return port


def listen(port):
    return ThreadingHTTPServer(('127.0.0.1', port), BaseHTTPRequestHandler)


class Answer(BaseHTTPRequestHandler):
    """Another program's web server (a websocket server, say); with bloom=True, an older
    BloomGauge, which has no data folder lock."""

    bloom = False

    def do_GET(self):
        if self.bloom and self.path == '/api/health':
            status, body = 200, b'{"service": "bloom-dashboard", "ready": true}'
        else:
            status, body = 426, b'Upgrade Required'
        self.send_response(status)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Occupant:
    """Another program on a test port: 'web' answers HTTP but isn't BloomGauge, 'bloom' answers
    like an older BloomGauge, 'silent' accepts connections and never answers."""

    def __init__(self, kind='web'):
        self.server = self.socket = None
        if kind == 'silent':
            self.socket = socket.socket()
            self.socket.bind(('127.0.0.1', 0))
            self.socket.listen(8)
            self.port = self.socket.getsockname()[1]
        else:
            handler = type('Occupied', (Answer,), {'bloom': kind == 'bloom'})
            self.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
            self.server.daemon_threads = True
            self.port = self.server.server_port
            threading.Thread(
                target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
            ).start()
        assert self.port not in LIVE_PORTS

    def close(self):
        if self.server:
            self.server.shutdown()
            self.server.server_close()
        else:
            self.socket.close()


# A collector left running without its app, as the next start finds it: --lock holds the data
# folder (this version), --port answers like BloomGauge there (an older version, no lock),
# --ignore-term ignores SIGTERM.
FAKE_COLLECTOR = """
import fcntl, http.server, os, signal, sys, threading, time
args = sys.argv[1:]
def value(name):
    return args[args.index(name) + 1] if name in args else None
if '--ignore-term' in args:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
if '--lock' in args:
    fd = os.open(os.path.join(os.path.dirname(value('--data')), 'collector.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    os.pwrite(fd, b'%10d\\n' % os.getpid(), 0)
if value('--port'):
    class Health(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"service": "bloom-dashboard", "ready": true}'
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(('127.0.0.1', int(value('--port'))), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
open(value('--ready'), 'w').close()
while True:
    time.sleep(1)
"""
# Starts argv as a grandchild and exits at once, so launchd becomes its parent.
ORPHAN = (
    'import subprocess, sys; print(subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, '
    'stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True).pid)'
)

# Plays the app: starts the collector (argv[3:]), waits for its first line, prints its own and
# the collector's process ids, and exits as if it had crashed.
APP = """
import os, subprocess, sys, time
out, errors = open(sys.argv[1], 'w'), open(sys.argv[2], 'a')
proc = subprocess.Popen(sys.argv[3:], stdin=subprocess.DEVNULL, stdout=out, stderr=errors)
deadline = time.time() + 90
while time.time() < deadline and proc.poll() is None and '\\n' not in open(sys.argv[1]).read():
    time.sleep(0.1)
print(os.getpid(), proc.pid)
sys.exit(0 if proc.poll() is None else 1)
"""


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_until(condition, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.1)
    return condition()


class FakeCollectors:
    """Fake collectors this test starts, each stopped at the end by its exact process id, and
    only while its command line still names this test's script."""

    def fake(self, folder, name='runtime-entry.py'):
        path = pathlib.Path(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(FAKE_COLLECTOR)
        return path

    def end_fake(self, pid, script):
        command = command_of(pid) if alive(pid) else None
        if command and str(script) in command[1]:
            os.kill(pid, signal.SIGKILL)

    def orphan(self, script, *args):
        ready = pathlib.Path(tempfile.mkdtemp(dir=self.root)) / 'ready'
        argv = [sys.executable, '-c', ORPHAN, sys.executable, str(script), *map(str, args)]
        result = subprocess.run(
            argv + ['--ready', str(ready)], capture_output=True, text=True, timeout=30, check=True
        )
        pid = int(result.stdout)
        self.addCleanup(self.end_fake, pid, script)
        self.assertTrue(
            wait_until(lambda: ready.exists() and (owner_and_parent(pid) or (0, 0))[1] == 1, 30),
            'The fake collector did not start without a parent.',
        )
        return pid

    def child(self, script, *args):
        """The same fake, with this test as its parent (a copy whose app is running)."""
        ready = pathlib.Path(tempfile.mkdtemp(dir=self.root)) / 'ready'
        proc = subprocess.Popen(
            [sys.executable, str(script), *map(str, args), '--ready', str(ready)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.kill)
        self.assertTrue(wait_until(ready.exists, 30))
        return proc.pid


class LockTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = pathlib.Path(tmp.name) / 'data'

    def hold(self, **options):
        fd = take_lock(self.folder, **options)
        if fd is not None:
            self.addCleanup(os.close, fd)
        return fd

    def test_a_second_copy_learns_which_process_holds_the_data_folder(self):
        self.assertIsNotNone(self.hold(wait=0))
        self.assertEqual((self.folder / 'collector.lock').read_text().strip(), str(os.getpid()))
        self.assertEqual((self.folder / 'collector.lock').stat().st_mode & 0o777, 0o600)
        with self.assertRaises(AnotherCopy) as raised:
            take_lock(self.folder, wait=0)
        self.assertEqual(raised.exception.pid, os.getpid())

    def test_the_lock_ends_with_its_holder(self):
        os.close(take_lock(self.folder, wait=0))
        self.assertIsNotNone(self.hold(wait=0))

    def test_programs_the_collector_starts_never_inherit_the_lock(self):
        """Darkbloom or Tailscale commands that outlive the collector must not keep the next
        start out."""
        self.assertFalse(os.get_inheritable(self.hold(wait=0)))

    def test_a_copy_that_is_just_quitting_gets_time_to_let_go(self):
        fd = take_lock(self.folder, wait=0)
        threading.Timer(0.3, os.close, [fd]).start()
        started = time.monotonic()
        self.assertIsNotNone(self.hold(wait=5))
        self.assertLess(time.monotonic() - started, 4)

    def test_a_holder_that_has_not_written_its_id_yet(self):
        self.folder.mkdir()
        fd = os.open(self.folder / 'collector.lock', os.O_RDWR | os.O_CREAT, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with self.assertRaises(AnotherCopy) as raised:
            take_lock(self.folder, wait=0)
        self.assertIsNone(raised.exception.pid)

    def test_a_folder_that_cannot_be_locked_leaves_the_port_as_the_guard(self):
        no_locks = OSError(errno.ENOTSUP, 'Operation not supported')
        with patch.object(single_instance.fcntl, 'flock', side_effect=no_locks):
            with self.assertLogs('bloom.instance', 'WARNING'):
                self.assertIsNone(take_lock(self.folder, wait=0))
        # A planted link is never followed.
        (self.folder / 'collector.lock').unlink()
        (self.folder / 'collector.lock').symlink_to(self.folder / 'elsewhere')
        with self.assertLogs('bloom.instance', 'WARNING'):
            self.assertIsNone(take_lock(self.folder, wait=0))
        self.assertFalse((self.folder / 'elsewhere').exists())


class DashboardPortTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = pathlib.Path(tmp.name)

    def occupied(self, kind='web'):
        occupant = Occupant(kind)
        self.addCleanup(occupant.close)
        return occupant.port

    def dashboard(self, port, locked=True, **options):
        server = dashboard_server(listen, port, self.folder, locked, **options)
        self.addCleanup(server.server_close)
        return server

    def test_a_free_port_is_used_as_asked(self):
        port = free_port()
        self.assertEqual(self.dashboard(port).server_port, port)
        self.assertIsNone(remembered_port(self.folder))

    def test_another_program_on_the_port_moves_the_dashboard_and_the_move_is_remembered(self):
        port = self.occupied('web')
        with self.assertLogs('bloom.instance', 'WARNING') as logs:
            # Not BloomGauge: this user's collectors are never looked for.
            server = self.dashboard(port, copies=lambda: self.fail('copies asked'))
        moved = server.server_port
        self.assertNotIn(moved, (port, *LIVE_PORTS))
        self.assertEqual(remembered_port(self.folder), moved)
        self.assertEqual((self.folder / 'dashboard-port').stat().st_mode & 0o777, 0o600)
        self.assertIn(
            'Port %d is used by another app on this Mac; the dashboard uses port %d.'
            % (port, moved),
            logs.output[0],
        )
        # The next launch gets the same address back, and with it the window's saved preferences.
        server.server_close()
        with self.assertLogs('bloom.instance', 'WARNING'):
            self.assertEqual(self.dashboard(port).server_port, moved)

    def test_a_remembered_port_that_is_taken_too_gives_a_new_free_one(self):
        port, taken = self.occupied('web'), self.occupied('web')
        remember_port(self.folder, taken)
        with self.assertLogs('bloom.instance', 'WARNING'):
            moved = self.dashboard(port).server_port
        self.assertNotIn(moved, (port, taken))
        self.assertEqual(remembered_port(self.folder), moved)

    def test_a_bloomgauge_of_this_user_on_the_port_is_another_copy(self):
        """An older version (no lock) or another edition (its own data folder) answers there,
        and a collector of this user is running."""
        port = self.occupied('bloom')
        self.assertTrue(bloom_answers(port))
        # Its process, or no way to tell (the processes can't be listed).
        for copies in ([4321], [4321, 4322], None):
            with self.assertRaises(AnotherCopy) as raised:
                self.dashboard(port, copies=lambda: copies)
            self.assertIsNone(raised.exception.pid)
        self.assertIsNone(remembered_port(self.folder))

    def test_bloomgauge_for_another_user_on_the_port_moves_the_dashboard(self):
        """127.0.0.1 ports are shared by every user of the Mac: with no collector of this user
        running, BloomGauge there is another user's, which this user can't quit."""
        port = self.occupied('bloom')
        with self.assertLogs('bloom.instance', 'WARNING') as logs:
            server = self.dashboard(port, copies=lambda: [])
        moved = server.server_port
        self.assertNotIn(moved, (port, *LIVE_PORTS))
        self.assertEqual(remembered_port(self.folder), moved)
        self.assertEqual(len(logs.output), 1)
        self.assertIn(
            'Port %d is used by BloomGauge for another user on this Mac; '
            'the dashboard uses port %d.' % (port, moved),
            logs.output[0],
        )
        server.server_close()
        with self.assertLogs('bloom.instance', 'WARNING'):
            self.assertEqual(self.dashboard(port, copies=lambda: []).server_port, moved)
        # Without the lock the port is still the only guard.
        with self.assertRaises(OSError) as raised:
            dashboard_server(listen, port, self.folder, False, copies=lambda: [])
        self.assertEqual(raised.exception.errno, errno.EADDRINUSE)

    def test_a_program_that_never_answers_is_not_bloomgauge(self):
        port = self.occupied('silent')
        started = time.monotonic()
        self.assertFalse(bloom_answers(port, timeout=0.3))
        self.assertLess(time.monotonic() - started, 3)
        with self.assertLogs('bloom.instance', 'WARNING'):
            server = self.dashboard(port, answers=lambda p: bloom_answers(p, timeout=0.3))
        self.assertNotEqual(server.server_port, port)
        self.assertFalse(bloom_answers(free_port(), timeout=0.3))  # nobody there at all

    def test_without_the_lock_the_port_is_still_the_guard(self):
        port = self.occupied('web')
        with self.assertRaises(OSError) as raised:
            dashboard_server(listen, port, self.folder, False)
        self.assertEqual(raised.exception.errno, errno.EADDRINUSE)
        self.assertIsNone(remembered_port(self.folder))

    def test_only_a_taken_port_moves_the_dashboard(self):
        def refused(port):
            raise PermissionError(errno.EACCES, 'Permission denied')

        with self.assertRaises(PermissionError):
            dashboard_server(refused, free_port(), self.folder, True)

    def test_odd_remembered_ports_are_ignored(self):
        for saved in ('', 'x', '80', '70000', '-1'):
            (self.folder / 'dashboard-port').write_text(saved)
            self.assertIsNone(remembered_port(self.folder), saved)


class PhonePortTests(unittest.TestCase):
    def test_a_taken_phone_port_turns_phone_access_off_with_a_notice(self):
        occupant = Occupant('web')
        self.addCleanup(occupant.close)
        for options in ({}, {'other_user': lambda: False}):
            with self.assertLogs('bloom.instance', 'WARNING'):
                server, notice = phone_server(listen, occupant.port, **options)
            self.assertIsNone(server)
            self.assertEqual(
                notice,
                'Phone access is off: port %d is used by another app on this Mac.' % occupant.port,
            )

    def test_bloomgauge_for_another_user_on_the_phone_port(self):
        """Still off: Tailscale Serve forwards to the fixed port."""
        occupant = Occupant('web')
        self.addCleanup(occupant.close)
        with self.assertLogs('bloom.instance', 'WARNING') as logs:
            server, notice = phone_server(listen, occupant.port, other_user=lambda: True)
        self.assertIsNone(server)
        self.assertEqual(
            notice,
            'Phone access is off: port %d is used by BloomGauge for another user on this Mac.'
            % occupant.port,
        )
        self.assertIn(notice, logs.output[0])

    def test_any_other_failure_also_leaves_phone_access_off(self):
        def refused(port):
            raise PermissionError(errno.EACCES, 'Permission denied')

        with self.assertLogs('bloom.instance', 'WARNING'):
            server, notice = phone_server(refused, 8766, lambda: self.fail('other_user asked'))
        self.assertIsNone(server)
        self.assertEqual(notice, 'Phone access is off: BloomGauge could not open port 8766 on this Mac.')

    def test_a_free_phone_port_is_used_as_asked(self):
        port = free_port()
        server, notice = phone_server(listen, port, lambda: self.fail('other_user asked'))
        self.addCleanup(server.server_close)
        self.assertEqual((server.server_port, notice), (port, None))


class ParentWatchTests(unittest.TestCase):
    def test_a_parent_that_went_away_stops_the_collector(self):
        stopped = threading.Event()
        with self.assertLogs('bloom.instance', 'WARNING') as logs:
            watch_parent(os.getppid() + 100000, stopped.set, interval=0.05)
            self.assertTrue(stopped.wait(5))
        self.assertIn('went away; the collector stops.', logs.output[0])

    def test_a_running_parent_is_left_alone(self):
        stopped = threading.Event()
        self.assertIsNotNone(watch_parent(os.getppid(), stopped.set, interval=0.05))
        self.assertFalse(stopped.wait(0.5))

    def test_nothing_to_watch_without_a_parent(self):
        self.assertIsNone(watch_parent(1, lambda: self.fail('stopped')))


class OrphanTests(FakeCollectors, unittest.TestCase):
    """stop_orphans ends only a collector of this same history whose app is gone, by its exact
    process id. Every fake here is this test's own process, on a temporary data folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.data = self.root / 'data'
        self.data.mkdir()
        self.history = self.data / 'history.sqlite3'
        self.bundle = self.root / 'Old BloomGauge.app/Contents/Resources'

    def test_this_process_as_libproc_reports_it(self):
        self.assertEqual(owner_and_parent(os.getpid()), (os.getuid(), os.getppid()))
        executable, argv = command_of(os.getpid())
        self.assertTrue(os.path.basename(executable).lower().startswith('python'))
        self.assertEqual(argv[len(argv) - len(sys.argv) + 1 :], sys.argv[1:])  # its own arguments
        self.assertIsNone(owner_and_parent(0x7FFFFFF0))

    def test_an_orphaned_collector_of_this_history_is_stopped(self):
        script = self.fake(self.bundle)
        pid = self.orphan(script, '--data', self.history, '--lock')
        self.assertTrue(orphaned_collector(pid, self.history, NATIVE))
        with self.assertLogs('bloom.instance', 'WARNING') as logs:
            self.assertTrue(stop_orphans(self.history, NATIVE, wait=10))
        self.assertFalse(alive(pid))
        self.assertIn('(process %d) was left running without its app' % pid, logs.output[0])
        self.assertEqual(len(logs.output), 1)  # SIGTERM was enough
        os.close(take_lock(self.data, wait=2))

    def test_one_that_ignores_sigterm_is_ended_after_the_wait(self):
        script = self.fake(self.bundle)
        pid = self.orphan(script, '--data', self.history, '--ignore-term')
        with self.assertLogs('bloom.instance', 'WARNING') as logs:
            self.assertTrue(stop_orphans(self.history, NATIVE, wait=0.5))
        self.assertFalse(alive(pid))
        self.assertIn('(process %d) did not stop; it is ended.' % pid, logs.output[-1])

    def test_one_run_from_this_collectors_own_folder_counts_too(self):
        script = self.fake(self.root / 'resources')
        pid = self.orphan(script, '--data', self.history)
        self.assertFalse(orphaned_collector(pid, self.history, NATIVE))
        self.assertTrue(orphaned_collector(pid, self.history, self.root / 'resources'))

    def test_nothing_else_is_ever_stopped(self):
        bundled = self.fake(self.bundle)
        others = [
            # Another history (another edition, or a test's).
            self.orphan(bundled, '--data', self.root / 'other/history.sqlite3', '--ignore-term'),
            # Not run from a BloomGauge bundle or this collector's folder.
            self.orphan(self.fake(self.root / 'elsewhere'), '--data', self.history),
            # Not the collector's entry point.
            self.orphan(self.fake(self.bundle, 'helper.py'), '--data', self.history),
            # No --data at all.
            self.orphan(bundled, '--lock-free'),
            # Its app is still running: a live copy.
            self.child(bundled, '--data', self.history),
        ]
        for pid in others + [os.getpid(), os.getppid(), 1, 0, -1, None, 'x']:
            self.assertFalse(orphaned_collector(pid, self.history, NATIVE), pid)
        self.assertFalse(stop_orphans(self.history, NATIVE, wait=0.5))
        self.assertTrue(all(alive(pid) for pid in others))

    def test_taking_over_tries_once_more_only_after_stopping_an_orphan(self):
        calls = []

        def start():
            calls.append(1)
            if len(calls) == 1:
                raise AnotherCopy(1234)
            return 'started'

        self.assertEqual(taking_over(start, self.history, NATIVE, stop=lambda d, r: True), 'started')
        self.assertEqual(len(calls), 2)
        calls.clear()
        with self.assertRaises(AnotherCopy) as raised:
            taking_over(start, self.history, NATIVE, stop=lambda d, r: False)
        self.assertEqual((raised.exception.pid, len(calls)), (1234, 1))


class OtherUserTests(FakeCollectors, unittest.TestCase):
    """BloomGauge for another user on this Mac: on the dashboard's port it answers like any
    BloomGauge, and none of this user's collectors is running. Another user is played by
    making the owner lookup report another uid (or nothing, as macOS does for another user's
    process) for this test's own fake collector; only the processes listed here are looked at,
    so a BloomGauge running on this Mac never counts."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.folder = self.root / 'data'
        self.folder.mkdir()
        self.bundle = self.root / 'BloomGauge.app/Contents/Resources'
        self.port = free_port()
        # A collector whose app is running (this test), on another history, on the port.
        other = self.root / 'other/history.sqlite3'
        self.pid = self.child(self.fake(self.bundle), '--data', other, '--port', self.port)
        self.assertTrue(bloom_answers(self.port))

    def mine(self, root=NATIVE):
        return own_collectors(root, pids=lambda: [os.getpid(), self.pid])

    def as_another_user(self, owner):
        real = single_instance.owner_and_parent

        def lookup(pid):
            return owner(real(pid)) if pid == self.pid else real(pid)

        return patch.object(single_instance, 'owner_and_parent', side_effect=lookup)

    def dashboard(self):
        server = dashboard_server(listen, self.port, self.folder, True, copies=self.mine)
        self.addCleanup(server.server_close)
        return server

    def test_a_collector_of_this_user_is_found(self):
        self.assertEqual(self.mine(), [self.pid])
        self.assertEqual(self.mine(self.root / 'elsewhere'), [self.pid])  # any bundle counts
        self.assertFalse(other_user_copy(self.port, copies=self.mine))
        with self.assertRaises(AnotherCopy) as raised:
            self.dashboard()
        self.assertIsNone(raised.exception.pid)
        self.assertIsNone(remembered_port(self.folder))

    def test_another_users_collector_moves_the_dashboard(self):
        for owner in (lambda info: (os.getuid() + 1, info[1]), lambda info: None):
            with self.as_another_user(owner):
                self.assertEqual(self.mine(), [])
                self.assertTrue(other_user_copy(self.port, copies=self.mine))
                with self.assertLogs('bloom.instance', 'WARNING') as logs:
                    server = self.dashboard()
            moved = server.server_port
            self.assertNotIn(moved, (self.port, *LIVE_PORTS))
            self.assertEqual(remembered_port(self.folder), moved)
            self.assertIn(
                'Port %d is used by BloomGauge for another user on this Mac; '
                'the dashboard uses port %d.' % (self.port, moved),
                logs.output[0],
            )
            server.server_close()
        self.assertTrue(alive(self.pid))  # never touched

    def test_only_bloomgauge_collectors_count(self):
        others = [
            # Not run from a BloomGauge bundle or this collector's folder.
            self.child(self.fake(self.root / 'elsewhere'), '--data', self.folder / 'h.sqlite3'),
            # Not the collector's entry point.
            self.child(self.fake(self.bundle, 'helper.py'), '--data', self.folder / 'h.sqlite3'),
        ]
        listed = [os.getpid(), os.getppid(), 1, *others]
        self.assertEqual(own_collectors(NATIVE, pids=lambda: listed), [])
        self.assertEqual(own_collectors(self.root / 'elsewhere', pids=lambda: listed), [others[0]])

    def test_no_answer_when_the_processes_cannot_be_listed(self):
        self.assertIsNone(own_collectors(NATIVE, pids=lambda: [self.pid]))  # this one is missing
        with patch.object(single_instance, 'owner_and_parent', return_value=None):
            self.assertIsNone(self.mine())
        with patch.object(single_instance, 'command_of', side_effect=OSError):
            self.assertIsNone(self.mine())

        def unlisted():
            raise OSError(errno.EPERM, 'Operation not permitted')

        self.assertIsNone(own_collectors(NATIVE, pids=unlisted))
        self.assertFalse(other_user_copy(self.port, copies=lambda: None))
        with self.assertRaises(AnotherCopy):
            dashboard_server(listen, self.port, self.folder, True, copies=lambda: None)

    def test_nobody_on_the_port_is_nobody_else(self):
        self.assertFalse(
            other_user_copy(free_port(), lambda p: bloom_answers(p, 0.3), lambda: self.fail())
        )

    def test_the_default_looks_at_this_collectors_folder_and_every_process(self):
        self.assertEqual(single_instance.HERE, str(NATIVE))
        found = own_collectors()
        self.assertIsInstance(found, list)
        self.assertIn(self.pid, found)
        self.assertNotIn(os.getpid(), found)


class CollectorStartTests(FakeCollectors, unittest.TestCase):
    """The collector's start for real, through runtime-entry.py as the app runs it, in setup
    preview (no account, provider, network or optimizer workers) on a temporary data folder."""

    def setUp(self):
        # Cleanups run last-in first-out: every collector stops before its folder goes.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.data = self.root / 'data'
        self.data.mkdir()  # the app creates it before it starts the collector
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def env(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith(('BLOOM_', 'PYTHON'))}
        env['HOME'] = str(self.root / 'home')
        return env

    def command(self, port, remote_port, entry=NATIVE / 'runtime-entry.py'):
        self.assertNotIn(port, LIVE_PORTS)
        self.assertNotIn(remote_port, LIVE_PORTS)
        return [
            sys.executable,
            '-I',
            '-B',
            '-u',
            str(entry),
            '--port',
            str(port),
            '--remote-port',
            str(remote_port),
            '--static',
            str(self.root / 'web'),
            '--data',
            str(self.data / 'history.sqlite3'),
            '--setup-preview',
        ]

    def start(self, port, remote_port, entry=NATIVE / 'runtime-entry.py'):
        errors = open(self.root / 'stderr.log', 'a')
        self.addCleanup(errors.close)
        proc = subprocess.Popen(
            self.command(port, remote_port, entry),
            cwd=str(self.data),
            env=self.env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=errors,
        )
        self.addCleanup(self.stop, proc)
        return proc

    def stop(self, proc):
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        proc.stdout.close()

    def first_line(self, proc, timeout=90):
        ready, _, _ = select.select([proc.stdout], [], [], timeout)
        self.assertTrue(ready, 'The collector printed nothing.')
        line = proc.stdout.readline()
        self.assertTrue(line, 'The collector exited without a line: %s' % self.stderr())
        return json.loads(line)

    def get(self, url):
        with self.opener.open(url, timeout=15) as response:
            return json.load(response)

    def log(self):
        return (self.data / 'logs/bloom.log').read_text()

    def stderr(self):
        try:
            return (self.root / 'stderr.log').read_text()[-3000:]
        except OSError:
            return ''

    def test_free_ports_are_used_as_asked(self):
        port, remote_port = free_port(), free_port()
        proc = self.start(port, remote_port)
        base = 'http://127.0.0.1:%d' % port
        self.assertEqual(self.first_line(proc), {'url': base})
        self.assertEqual(self.get(base + '/api/health')['service'], 'bloom-dashboard')
        self.assertNotEqual(self.get(base + '/api/remote')['status'], 'blocked')
        # The phone listener is up: without Serve's secret prefix it answers 404.
        with self.assertRaises(urllib.error.HTTPError) as raised:
            self.opener.open('http://127.0.0.1:%d/' % remote_port, timeout=15)
        raised.exception.close()
        self.assertEqual(raised.exception.code, 404)
        self.assertFalse((self.data / 'dashboard-port').exists())
        self.assertEqual(
            (self.data / 'collector.lock').read_text().strip(), str(proc.pid)
        )
        self.assertIsNone(proc.poll())

    def test_the_app_still_asks_for_8765_and_8766(self):
        from collector import parse_args

        args = parse_args([])
        self.assertEqual((args.port, args.remote_port), (8765, 8766))
        swift = (NATIVE / 'App.swift').read_text()
        self.assertIn(
            '"--port",setupPreview ? "0":"8765","--remote-port",setupPreview ? "0":"8766"', swift
        )

    def test_a_second_copy_on_the_same_data_folder_stops_and_names_the_first(self):
        fd = take_lock(self.data, wait=0)  # this test plays the copy that is already running
        self.addCleanup(os.close, fd)
        proc = self.start(free_port(), free_port())
        self.assertEqual(self.first_line(proc), {'error': 'another-copy', 'pid': os.getpid()})
        self.assertEqual(proc.wait(timeout=30), ANOTHER_COPY_EXIT)
        self.assertIn(
            'Another BloomGauge is already running (process %d); this copy stops.' % os.getpid(),
            self.log(),
        )
        # It stopped before opening the history.
        self.assertFalse((self.data / 'history.sqlite3').exists())

    def test_our_own_running_collector_is_never_taken_for_another_app(self):
        """A second start on the same folder and port meets the lock: it never moves the port."""
        port = free_port()
        first = self.start(port, free_port())
        self.assertEqual(self.first_line(first), {'url': 'http://127.0.0.1:%d' % port})
        second = self.start(port, free_port())
        self.assertEqual(self.first_line(second), {'error': 'another-copy', 'pid': first.pid})
        self.assertEqual(second.wait(timeout=30), ANOTHER_COPY_EXIT)
        self.assertIsNone(first.poll())
        self.assertFalse((self.data / 'dashboard-port').exists())
        health = self.get('http://127.0.0.1:%d/api/health' % port)
        self.assertEqual(health['service'], 'bloom-dashboard')

    def test_a_collector_left_running_without_its_app_is_stopped_and_this_one_starts(self):
        history = self.data / 'history.sqlite3'
        script = self.fake(self.root / 'Old BloomGauge.app/Contents/Resources')
        orphan = self.orphan(script, '--data', history, '--lock')
        port = free_port()
        proc = self.start(port, free_port())
        self.assertEqual(self.first_line(proc), {'url': 'http://127.0.0.1:%d' % port})
        self.assertFalse(alive(orphan))
        self.assertIn(
            'A BloomGauge collector (process %d) was left running without its app' % orphan,
            self.log(),
        )
        self.assertEqual((self.data / 'collector.lock').read_text().strip(), str(proc.pid))

    def test_an_older_collector_left_on_the_dashboard_port_is_stopped_too(self):
        """Versions before the lock held only the port; their orphan kept 8765 for good."""
        port = free_port()
        script = self.fake(self.root / 'Old BloomGauge.app/Contents/Resources')
        orphan = self.orphan(script, '--data', self.data / 'history.sqlite3', '--port', port)
        self.assertTrue(bloom_answers(port))
        proc = self.start(port, free_port())
        self.assertEqual(self.first_line(proc), {'url': 'http://127.0.0.1:%d' % port})
        self.assertFalse(alive(orphan))
        self.assertFalse((self.data / 'dashboard-port').exists())

    def test_the_collector_stops_when_its_app_goes_away(self):
        """The app crashed or was force-quit: its collector saves and quits as on Quit."""
        out = self.root / 'app-stdout'
        app = subprocess.run(
            [sys.executable, '-c', APP, str(out), str(self.root / 'stderr.log')]
            + self.command(free_port(), free_port()),
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(self.data),
            env=self.env(),
        )
        self.assertEqual(app.returncode, 0, app.stderr + self.stderr())
        app_pid, pid = map(int, app.stdout.split())
        self.addCleanup(self.end_fake, pid, NATIVE / 'runtime-entry.py')
        self.assertTrue(wait_until(lambda: not alive(pid), 60), 'The collector kept running.')
        self.assertIn(
            "BloomGauge's app (process %d) went away; the collector stops." % app_pid, self.log()
        )
        os.close(take_lock(self.data, wait=5))

    def test_an_older_bloomgauge_on_the_dashboard_port_is_another_copy(self):
        """Or another edition: a collector of this user, with its app, on another history."""
        port = free_port()
        script = self.fake(self.root / 'Old BloomGauge.app/Contents/Resources')
        older = self.child(script, '--data', self.root / 'other/history.sqlite3', '--port', port)
        proc = self.start(port, free_port())
        self.assertEqual(self.first_line(proc), {'error': 'another-copy', 'pid': None})
        self.assertTrue(alive(older))
        self.assertEqual(proc.wait(timeout=30), ANOTHER_COPY_EXIT)
        self.assertIn('Another BloomGauge is already running; this copy stops.', self.log())
        self.assertFalse((self.data / 'history.sqlite3').exists())

    def test_another_program_on_the_dashboard_port_moves_the_dashboard(self):
        occupant = Occupant('web')
        self.addCleanup(occupant.close)
        proc = self.start(occupant.port, free_port())
        url = self.first_line(proc)['url']
        moved = int(url.rsplit(':', 1)[1])
        self.assertEqual(url, 'http://127.0.0.1:%d' % moved)
        self.assertNotIn(moved, (occupant.port, *LIVE_PORTS))
        self.assertEqual(self.get(url + '/api/health')['service'], 'bloom-dashboard')
        self.assertEqual(remembered_port(self.data), moved)
        self.assertIn(
            'Port %d is used by another app on this Mac; the dashboard uses port %d.'
            % (occupant.port, moved),
            self.log(),
        )

    def test_another_program_on_the_phone_port_turns_phone_access_off(self):
        occupant = Occupant('web')
        self.addCleanup(occupant.close)
        port = free_port()
        proc = self.start(port, occupant.port)
        base = 'http://127.0.0.1:%d' % port
        self.assertEqual(self.first_line(proc), {'url': base})
        notice = 'Phone access is off: port %d is used by another app on this Mac.' % occupant.port
        remote = self.get(base + '/api/remote')
        self.assertEqual(
            (remote['status'], remote['detail'], remote['canEnable'], remote['url']),
            ('blocked', notice, False, None),
        )
        self.assertIn(notice, self.log())
        self.assertEqual(self.get(base + '/api/health')['service'], 'bloom-dashboard')
        self.assertIsNone(proc.poll())

    def test_another_program_on_both_ports_is_not_taken_for_another_user(self):
        """The dashboard moved, so the phone notice asks who holds the dashboard's port."""
        dashboard, phone = Occupant('web'), Occupant('web')
        self.addCleanup(dashboard.close)
        self.addCleanup(phone.close)
        proc = self.start(dashboard.port, phone.port)
        url = self.first_line(proc)['url']
        self.assertNotEqual(url, 'http://127.0.0.1:%d' % dashboard.port)
        notice = 'Phone access is off: port %d is used by another app on this Mac.' % phone.port
        self.assertEqual(self.get(url + '/api/remote')['detail'], notice)
        self.assertIn(notice, self.log())
        self.assertIsNone(proc.poll())

    def test_a_failed_start_is_written_to_bloom_log(self):
        (self.data / 'history.sqlite3').mkdir()  # the history can't open
        proc = self.start(free_port(), free_port())
        self.assertEqual(proc.wait(timeout=90), 1, self.stderr())
        log = self.log()
        self.assertEqual(log.count('ERROR bloom.collector: The collector stopped with an error'), 1)
        self.assertIn('Traceback (most recent call last)', log)
        self.assertNotIn('bloom.startup', log)  # logged once, by the collector itself

    def test_a_start_that_fails_before_logging_is_set_up_is_written_by_runtime_entry(self):
        bundle = self.root / 'bundle'
        bundle.mkdir()
        shutil.copy(NATIVE / 'runtime-entry.py', bundle)
        (bundle / 'collector.py').write_text('import a_module_missing_from_this_bundle\n')
        proc = self.start(free_port(), free_port(), entry=bundle / 'runtime-entry.py')
        self.assertEqual(proc.wait(timeout=60), 1)
        log = self.log()
        self.assertIn("ERROR bloom.startup: BloomGauge's collector could not start", log)
        self.assertIn("ModuleNotFoundError: No module named 'a_module_missing_from_this_bundle'", log)


HARNESS = """
print("exit \\(bloomAnotherCopyExit)")
print("delays " + (0..<7).map{bloomAnotherCopyRetryDelay($0).map{String(Int($0))} ?? "nil"}.joined(separator:","))
switch bloomCollectorStart(FileHandle.standardInput.readDataToEndOfFile()) {
case .url(let url): print("url \\(url.absoluteString)")
case .anotherCopy(let pid): print("copy \\(bloomAnotherCopyMessage(pid))")
case .failed: print("failed")
}
"""


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class SwiftStartPolicyTests(unittest.TestCase):
    """App.swift reads the collector's first line: the dashboard's address, or which process
    holds the data folder."""

    SOURCE = (NATIVE / 'App.swift').read_text()

    @classmethod
    def setUpClass(cls):
        from swift_harness import compile_swift

        policy = cls.SOURCE.split('// BEGIN collector start policy')[1].split(
            '// END collector start policy.'
        )[0]
        policy = policy[policy.index('\n') :]
        cls.exe = compile_swift('import Foundation\n' + policy + HARNESS)

    def read(self, line):
        result = subprocess.run(
            [str(self.exe)], input=line.encode(), capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        exit_line, self.delays, answer = result.stdout.decode().strip().split('\n')
        self.assertEqual(exit_line, 'exit %d' % ANOTHER_COPY_EXIT)
        return answer

    def test_the_dashboard_address(self):
        line = json.dumps({'url': 'http://127.0.0.1:51234'})
        self.assertEqual(self.read(line), 'url http://127.0.0.1:51234')

    def test_another_copy_with_and_without_its_process(self):
        self.assertEqual(
            self.read(json.dumps({'error': 'another-copy', 'pid': 4321})),
            'copy Another BloomGauge is already running (process 4321). Quit it, then reopen BloomGauge.',
        )
        for pid in (None, 0, -5, 'x'):
            self.assertEqual(
                self.read(json.dumps({'error': 'another-copy', 'pid': pid})),
                'copy Another BloomGauge is already running. Quit it, then reopen BloomGauge.',
            )

    def test_anything_else_is_a_failed_start(self):
        for line in ('', 'Traceback', '[]', '{}', '{"url": 5}', '{"error": "other"}'):
            self.assertEqual(self.read(line), 'failed', line)

    def test_another_copy_is_retried_quietly_for_about_a_minute(self):
        """A copy that is just quitting (the version an update replaced) lets go in seconds."""
        self.read('')
        self.assertEqual(self.delays, 'delays 2,5,10,20,20,nil,nil')
        self.assertLessEqual(sum((2, 5, 10, 20, 20)), 60)

    def test_the_app_says_another_copy_only_after_its_retries(self):
        stopped = self.SOURCE.split('func collectorStopped(')[1].split('\n    }\n')[0]
        copy = stopped.index('status==bloomAnotherCopyExit')
        # Never through the crash-restart budget, and the message comes only once retries end.
        self.assertLess(copy, stopped.index('restartTimes.append'))
        retry = stopped.index('bloomAnotherCopyRetryDelay(anotherCopyRetries)', copy)
        self.assertLess(retry, stopped.index('self.startCollector()', retry))
        self.assertLess(stopped.index('startCollector()', retry), stopped.index('fail(', copy))
        self.assertNotIn('Another copy may already be open', self.SOURCE)
        # Nothing on screen while it retries: the first line only keeps the message for later.
        reader = self.SOURCE.split('if case .anotherCopy(let pid)=start {')[1].split('return')[0]
        self.assertNotIn('fail(', reader)
        self.assertIn('anotherCopyRetries=0', self.SOURCE.split('self.localURL=url')[1][:40])


if __name__ == '__main__':
    unittest.main()
