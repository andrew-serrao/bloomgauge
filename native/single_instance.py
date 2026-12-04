"""One collector per data folder, and the ports of its two loopback listeners.

The data folder's lock is the single-instance guard. A second copy of BloomGauge (an extra
download, another edition, or a collector whose app went away) must never share the history
database or control Darkbloom next to the first. It stops with ANOTHER_COPY_EXIT after one
stdout line naming the process that holds the folder. The app tries again for about a minute
(a copy that is just quitting, such as the version an update replaced), then says so.

A collector whose app went away (crashed or force-quit) stops by itself: watch_parent. One
left over from an older version, which doesn't, is stopped by the next start: stop_orphans
ends only a collector of this same history, run from a BloomGauge bundle or this one, whose
parent is launchd, and only that exact process.

Before the lock, the dashboard's fixed port was that guard, so any other program on 8765
kept BloomGauge from starting. A port that another program holds is no longer fatal:

- Dashboard (8765): BloomGauge takes another free port and prints that address, which the
  app reads. The port is remembered for the next launch, because the window keeps its saved
  preferences per address. A BloomGauge that answers on 8765 still counts as another copy
  when a collector of this user is running (an older version without the lock, or another
  edition with its own data folder). 127.0.0.1 ports are shared by every user of the Mac, so
  without one it is BloomGauge for another user, which this user can't quit: the dashboard
  moves as for another app.
- Phone access (8766): Tailscale Serve forwards to this fixed port, so it never moves. Phone
  access stays off with a notice, and the rest of BloomGauge runs.
"""

import ctypes
import errno
import fcntl
import http.client
import json
import logging
import os
import signal
import stat
import sys
import threading
import time

log = logging.getLogger('bloom.instance')

# The collector's exit status when another copy holds the data folder
# (App.swift: bloomAnotherCopyExit).
ANOTHER_COPY_EXIT = 75
LOCK_NAME = 'collector.lock'
PORT_NAME = 'dashboard-port'
# A copy that is just quitting gets this long to let go of the data folder.
LOCK_WAIT = 5.0
# How long the program on the dashboard's port gets to say whether it is BloomGauge.
PROBE_SECONDS = 2.0
# How often the collector checks that its app is still there.
PARENT_SECONDS = 2.0
# An orphaned collector gets this long to save and quit after SIGTERM (its close() includes a
# last network check-in and a 3 s helper wait) before SIGKILL.
TAKEOVER_WAIT = 20.0
SCRIPTS = ('runtime-entry.py', 'collector.py')
# This collector's own folder (collector.py's ROOT): the source tree, or the bundle's Resources.
HERE = os.path.dirname(os.path.realpath(__file__))


class AnotherCopy(Exception):
    """Another BloomGauge holds this data folder (`pid` when known) or answers on the
    dashboard port."""

    def __init__(self, pid=None):
        super().__init__(pid)
        self.pid = pid


def _holder(fd):
    try:
        pid = int(os.pread(fd, 32, 0).decode('ascii'))
    except (OSError, ValueError):
        return None
    return pid if pid > 0 else None


def take_lock(folder, wait=LOCK_WAIT, sleep=time.sleep, clock=time.monotonic):
    """Locks the data folder for the rest of this process's life (the lock ends with it) and
    returns the lock's descriptor. None when the folder can't be locked (some network volumes):
    then the dashboard's fixed port stays the only guard, as before. Raises AnotherCopy when
    another process still holds the lock after `wait` seconds."""
    fd = None
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        fd = os.open(
            os.path.join(folder, LOCK_NAME), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, 'The lock is not a file.')
        deadline = clock() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if clock() >= deadline:
                    raise AnotherCopy(_holder(fd)) from None
                sleep(0.2)
    except AnotherCopy:
        os.close(fd)
        raise
    except OSError as error:
        if fd is not None:
            os.close(fd)
        log.warning(
            'The data folder could not be locked (%s); '
            'only the dashboard port keeps a second copy out.',
            type(error).__name__,
        )
        return None
    # Fixed width, so a copy reading it meanwhile never sees two ids mixed.
    try:
        os.pwrite(fd, b'%10d\n' % os.getpid(), 0)
        os.ftruncate(fd, 11)
    except OSError:
        pass
    return fd


def bloom_answers(port, timeout=PROBE_SECONDS):
    """True when BloomGauge's collector answers on 127.0.0.1:port: an older version, which has
    no data folder lock, or another edition, which keeps its own data folder."""
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=timeout)
    try:
        connection.request('GET', '/api/health')
        response = connection.getresponse()
        value = json.loads(response.read(4096)) if response.status == 200 else None
    except (OSError, ValueError, http.client.HTTPException):
        return False
    finally:
        connection.close()
    return isinstance(value, dict) and value.get('service') == 'bloom-dashboard'


def remembered_port(folder):
    try:
        with open(os.path.join(folder, PORT_NAME), encoding='ascii') as saved:
            port = int(saved.read(16))
    except (OSError, ValueError):
        return None
    return port if 1024 <= port <= 65535 else None


def remember_port(folder, port):
    try:
        fd = os.open(
            os.path.join(folder, PORT_NAME),
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW,
            0o600,
        )
        with os.fdopen(fd, 'w', encoding='ascii') as saved:
            saved.write('%d\n' % port)
    except OSError:
        pass


def other_user_copy(port, answers=bloom_answers, copies=None):
    """True when BloomGauge answers on 127.0.0.1:port and no other collector of this user is
    running (copies(), by default own_collectors): BloomGauge for another user on this Mac.
    False when it can't tell (the processes can't be listed)."""
    return answers(port) and (copies or own_collectors)() == []


def dashboard_server(make, port, folder, locked, answers=bloom_answers, copies=None):
    """make(port) for the dashboard: the asked port; when another program has it, the port
    remembered from the last time, else a free one (then remembered). Only a copy holding the
    data folder lock moves: without the lock the port is still the only guard. Raises
    AnotherCopy when BloomGauge itself answers on the asked port, unless it is BloomGauge for
    another user (other_user_copy), which moves the dashboard as another app does."""
    try:
        return make(port)
    except OSError as error:
        if error.errno != errno.EADDRINUSE or not port or not locked:
            raise
    holder = 'another app'
    if answers(port):
        if (copies or own_collectors)() != []:
            raise AnotherCopy()
        holder = 'BloomGauge for another user'
    server = None
    saved = remembered_port(folder)
    if saved and saved != port:
        try:
            server = make(saved)
        except OSError:
            server = None
    if server is None:
        server = make(0)
        remember_port(folder, server.server_port)
    log.warning(
        'Port %d is used by %s on this Mac; the dashboard uses port %d.',
        port,
        holder,
        server.server_port,
    )
    return server


def phone_server(make, port, other_user=lambda: False):
    """(make(port), None) for the phone listener, or (None, notice) when its port can't be
    opened. Tailscale Serve forwards phone requests to this fixed port, so it never moves:
    phone access stays off, and the rest of BloomGauge runs. other_user(), asked only when the
    port is taken, says whether BloomGauge for another user holds it (the phone listener never
    says who it is, so the collector judges by the dashboard's port)."""
    try:
        return make(port), None
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            holder = 'BloomGauge for another user' if other_user() else 'another app'
            notice = 'Phone access is off: port %d is used by %s on this Mac.' % (port, holder)
        else:
            notice = 'Phone access is off: BloomGauge could not open port %d on this Mac.' % port
        log.warning('%s (%s)', notice, type(error).__name__)
        return None, notice


def watch_parent(parent, stop, interval=PARENT_SECONDS):
    """Calls stop() once this process's parent (the app, `parent`, read at start) is gone:
    macOS then makes launchd (1) the parent. A collector whose app crashed or was force-quit
    would otherwise keep the data folder, the ports and Darkbloom's control to itself. Nothing
    to watch when it started without one."""
    if parent <= 1:
        return None

    def loop():
        while os.getppid() == parent:
            time.sleep(interval)
        log.warning("BloomGauge's app (process %d) went away; the collector stops.", parent)
        stop()

    thread = threading.Thread(target=loop, name='bloom-parent', daemon=True)
    thread.start()
    return thread


# Orphan takeover. macOS process information through libproc and sysctl, read-only.
_PROC_PIDTBSDINFO = 3
_CTL_KERN, _KERN_PROCARGS2 = 1, 49


class _BSDInfo(ctypes.Structure):
    """struct proc_bsdinfo (sys/proc_info.h)."""

    _fields_ = [
        ('flags', ctypes.c_uint32),
        ('status', ctypes.c_uint32),
        ('xstatus', ctypes.c_uint32),
        ('pid', ctypes.c_uint32),
        ('ppid', ctypes.c_uint32),
        ('uid', ctypes.c_uint32),
        ('gid', ctypes.c_uint32),
        ('ruid', ctypes.c_uint32),
        ('rgid', ctypes.c_uint32),
        ('svuid', ctypes.c_uint32),
        ('svgid', ctypes.c_uint32),
        ('rfu_1', ctypes.c_uint32),
        ('comm', ctypes.c_char * 16),
        ('name', ctypes.c_char * 32),
        ('nfiles', ctypes.c_uint32),
        ('pgid', ctypes.c_uint32),
        ('pjobc', ctypes.c_uint32),
        ('tdev', ctypes.c_uint32),
        ('tpgid', ctypes.c_uint32),
        ('nice', ctypes.c_int32),
        ('start_sec', ctypes.c_uint64),
        ('start_usec', ctypes.c_uint64),
    ]


_system = None


def _lib():
    global _system
    if _system is None:
        lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
        lib.proc_pidinfo.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int
        ]  # fmt: skip
        lib.proc_pidinfo.restype = ctypes.c_int
        lib.proc_listallpids.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.proc_listallpids.restype = ctypes.c_int
        lib.sysctl.argtypes = [
            ctypes.POINTER(ctypes.c_int), ctypes.c_uint, ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_size_t), ctypes.c_void_p, ctypes.c_size_t,
        ]  # fmt: skip
        lib.sysctl.restype = ctypes.c_int
        _system = lib
    return _system


def owner_and_parent(pid):
    """(uid, parent pid) of a running process, or None."""
    info = _BSDInfo()
    size = _lib().proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(info), ctypes.sizeof(info))
    if size != ctypes.sizeof(info) or info.pid != pid:
        return None
    return info.uid, info.ppid


def started_at(pid):
    """When a running process began, in Unix seconds, or None."""
    info = _BSDInfo()
    size = _lib().proc_pidinfo(pid, _PROC_PIDTBSDINFO, 0, ctypes.byref(info), ctypes.sizeof(info))
    if size != ctypes.sizeof(info) or info.pid != pid:
        return None
    return info.start_sec + info.start_usec / 1e6


def command_of(pid):
    """(executable path, argv) of a process of this user, or None."""
    lib = _lib()
    mib = (ctypes.c_int * 3)(_CTL_KERN, _KERN_PROCARGS2, pid)
    size = ctypes.c_size_t(0)
    if lib.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or not size.value:
        return None
    buffer = ctypes.create_string_buffer(size.value)
    if lib.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0 or size.value < 4:
        return None
    raw = buffer.raw[: size.value]
    argc = int.from_bytes(raw[:4], sys.byteorder)
    executable, _, rest = raw[4:].partition(b'\0')
    parts = rest.lstrip(b'\0').split(b'\0')
    if not 0 < argc <= len(parts):
        return None
    return os.fsdecode(executable), [os.fsdecode(part) for part in parts[:argc]]


def all_pids():
    lib = _lib()
    count = lib.proc_listallpids(None, 0)
    if count <= 0:
        return []
    pids = (ctypes.c_int * (count + 64))()
    count = lib.proc_listallpids(pids, ctypes.sizeof(pids))
    return [pid for pid in pids[: max(count, 0)] if pid > 0]


def _collector(command, root):
    """True when a process's (executable, argv) is a BloomGauge collector: Python running
    runtime-entry.py or collector.py from a BloomGauge bundle's Resources or this collector's
    own folder (`root`)."""
    if not command:
        return False
    executable, argv = command
    if not os.path.basename(executable).lower().startswith('python'):
        return False
    script = next((arg for arg in argv[1:] if os.path.basename(arg) in SCRIPTS), None)
    if script is None:
        return False
    folder = os.path.dirname(os.path.normpath(script))
    return folder == os.path.normpath(str(root)) or folder.endswith('.app/Contents/Resources')


def orphaned_collector(pid, data, root):
    """True only for a BloomGauge collector (_collector) of this history (`data`) whose app is
    gone: this user's, its parent is launchd, with --data `data`. Anything else, Darkbloom's
    processes included, is never touched."""
    if not isinstance(pid, int) or pid <= 1 or pid == os.getpid():
        return False
    try:
        if owner_and_parent(pid) != (os.getuid(), 1):
            return False
        command = command_of(pid)
    except (OSError, ValueError, AttributeError, ctypes.ArgumentError):
        return False
    if not _collector(command, root):
        return False
    argv = command[1]
    if '--data' not in argv[:-1]:
        return False
    given = argv[argv.index('--data') + 1]
    return os.path.normpath(given) == os.path.normpath(str(data))


def own_collectors(root=HERE, pids=all_pids):
    """This user's BloomGauge collectors (_collector) other than this one, of any history or
    port, running or orphaned; None when the processes can't be listed. Only this user's are
    looked at: macOS gives the owner and command of another user's process to root alone, and
    BloomGauge never needs or touches them. Read-only."""
    me, uid = os.getpid(), os.getuid()
    try:
        listed = pids()
        # The list and the lookup work here when they find this process itself.
        if me not in listed or owner_and_parent(me) is None:
            return None
        found = []
        for pid in listed:
            if pid <= 1 or pid == me:
                continue
            owner = owner_and_parent(pid)
            if owner is not None and owner[0] == uid and _collector(command_of(pid), root):
                found.append(pid)
    except (OSError, ValueError, AttributeError, ctypes.ArgumentError):
        return None
    return found


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def stop_orphans(data, root, wait=TAKEOVER_WAIT, pids=all_pids, sleep=time.sleep,
                 clock=time.monotonic):  # fmt: skip
    """Stops every orphaned collector of this history (orphaned_collector), each by its exact
    process id: SIGTERM, which saves and quits like the app's Quit; SIGKILL only for one still
    running, and still verified, after `wait` seconds. True when there was one."""
    try:
        found = [pid for pid in pids() if orphaned_collector(pid, data, root)]
    except (OSError, ValueError, AttributeError, ctypes.ArgumentError):
        return False
    for pid in found:
        log.warning(
            'A BloomGauge collector (process %d) was left running without its app; it is stopped.',
            pid,
        )
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    deadline = clock() + wait
    while any(_alive(pid) for pid in found) and clock() < deadline:
        sleep(0.2)
    for pid in found:
        if _alive(pid) and orphaned_collector(pid, data, root):
            log.warning('The collector left running (process %d) did not stop; it is ended.', pid)
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
    deadline = clock() + 2
    while any(_alive(pid) for pid in found) and clock() < deadline:
        sleep(0.1)
    return bool(found)


def taking_over(start, data, root, stop=stop_orphans):
    """start(). When another copy is in the way and it is an orphaned collector of this
    history, stops it and calls start() once more; otherwise AnotherCopy stands."""
    try:
        return start()
    except AnotherCopy:
        if not stop(data, root):
            raise
    return start()
