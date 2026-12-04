"""Disk writes: what Darkbloom and this Mac wrote to the SSD in the last 24 hours.

Read-only and local (no admin rights, nothing sent anywhere):
- Darkbloom: macOS keeps a lifetime "bytes written" counter for every process (proc_pid_rusage,
  ri_diskio_byteswritten). Every 5 minutes the counters of the processes named darkbloom* are read.
- This Mac: the internal SSD's own "Bytes (Write)" counter since boot, from the I/O Registry
  (`ioreg -a -r -c IOBlockStorageDriver -d 2`, the read-only kind of command guardian_power uses).
  It counts every program, including ones that already exited.

Each read saves what the counters added since the one before (table disk_writes), so a restart of
Darkbloom or BloomGauge loses at most 5 minutes, and a reboot (which zeroes the SSD's counter)
leaves that one step unknown. Darkbloom's SSD prompt cache is the writer: about 3 to 300 GB a day
with Gemma, 3 to 4 GB per long Qwen 3.8 request (Layr-Labs/d-inference #1574).

`python3 native/disk_writes.py` prints what both counters say right now (a read-only check).
"""

import ctypes
import json
import logging
import plistlib
import subprocess
import time

import single_instance

log = logging.getLogger('bloom.disk_writes')

WINDOW_SECONDS = 86400
EVERY_SECONDS = 300  # each read is an ioreg launch and a row: about 10 MB a day at one a minute
FIRST_READ_SECONDS = 5  # the collector's process list fills in during its first seconds
HEAVY_BYTES = 500 * 10**9  # Darkbloom's own 24 h total above this reads amber
READ_TIMEOUT = 3
IOREG_READ = ('/usr/sbin/ioreg', '-a', '-r', '-c', 'IOBlockStorageDriver', '-d', '2')
_RUSAGE_INFO_V2 = 2


class _RusageV2(ctypes.Structure):
    """struct rusage_info_v2 (sys/resource.h); only the last field is read."""

    _fields_ = [
        ('uuid', ctypes.c_uint8 * 16),
        ('user_time', ctypes.c_uint64),
        ('system_time', ctypes.c_uint64),
        ('pkg_idle_wkups', ctypes.c_uint64),
        ('interrupt_wkups', ctypes.c_uint64),
        ('pageins', ctypes.c_uint64),
        ('wired_size', ctypes.c_uint64),
        ('resident_size', ctypes.c_uint64),
        ('phys_footprint', ctypes.c_uint64),
        ('proc_start_abstime', ctypes.c_uint64),
        ('proc_exit_abstime', ctypes.c_uint64),
        ('child_user_time', ctypes.c_uint64),
        ('child_system_time', ctypes.c_uint64),
        ('child_pkg_idle_wkups', ctypes.c_uint64),
        ('child_interrupt_wkups', ctypes.c_uint64),
        ('child_pageins', ctypes.c_uint64),
        ('child_elapsed_abstime', ctypes.c_uint64),
        ('diskio_bytesread', ctypes.c_uint64),
        ('diskio_byteswritten', ctypes.c_uint64),
    ]


_system = None


def _lib():
    global _system
    if _system is None:
        lib = ctypes.CDLL('/usr/lib/libSystem.B.dylib', use_errno=True)
        lib.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        lib.proc_pid_rusage.restype = ctypes.c_int
        _system = lib
    return _system


def process_bytes(pid):
    """Bytes a running process of this user has written to storage since it began, or None."""
    try:
        info = _RusageV2()
        if _lib().proc_pid_rusage(pid, _RUSAGE_INFO_V2, ctypes.byref(info)) != 0:
            return None
        return int(info.diskio_byteswritten)
    except (OSError, AttributeError):
        return None


def parse_ssd_written(data):
    """The internal SSD's lifetime "Bytes (Write)" from `ioreg -a -r -c IOBlockStorageDriver -d 2`
    (one entry per storage driver; at this depth its media child carries only its name), or None.
    The internal drive's media is named "APPLE SSD ..." (Andrew's Mac: "APPLE SSD AP2048Z Media");
    several add up. A Mac without that name falls back to the busiest drive that is not a disk
    image ("Apple Disk Image Media", "Apple UDIF ...")."""
    try:
        drivers = plistlib.loads(data)
    except Exception:
        return None
    if not isinstance(drivers, list):
        return None
    apple, other = [], []
    for driver in drivers:
        stats = driver.get('Statistics') if isinstance(driver, dict) else None
        written = stats.get('Bytes (Write)') if isinstance(stats, dict) else None
        if type(written) is not int or written <= 0:
            continue
        media = driver.get('IORegistryEntryChildren')
        names = [
            m.get('IORegistryEntryName', '')
            for m in (media if isinstance(media, list) else [])
            if isinstance(m, dict)
        ]
        names = [n for n in names if isinstance(n, str)]
        if any(n.upper().startswith('APPLE SSD') for n in names):
            apple.append(written)
        elif names and not any('disk image' in n.lower() or 'udif' in n.lower() for n in names):
            other.append(written)
    if apple:
        return sum(apple)
    return max(other) if other else None


def mac_bytes(runner=subprocess.run):
    """Bytes the internal SSD has written since boot, or None."""
    try:
        result = runner(IOREG_READ, capture_output=True, timeout=READ_TIMEOUT, check=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return parse_ssd_written(result.stdout)


def is_darkbloom(name):
    """The provider and its helper (darkbloom, darkbloom-enclave), not an app whose name only
    starts with the word."""
    name = name.strip().lower() if isinstance(name, str) else ''
    return name == 'darkbloom' or name.startswith('darkbloom-')


def darkbloom_pids(processes):
    """Process ids of Darkbloom in the collector's process list ({'pid', 'name', ...} rows)."""
    return sorted(
        {
            p['pid']
            for p in processes or []
            if isinstance(p, dict) and type(p.get('pid')) is int and is_darkbloom(p.get('name'))
        }
    )


class DiskWrites:
    def __init__(
        self,
        store,
        enabled=True,
        clock=time.time,
        read_process=process_bytes,
        read_mac=mac_bytes,
        began=single_instance.started_at,
    ):
        self.store = store
        self.enabled = enabled
        self.clock = clock
        self.read_process = read_process
        self.read_mac = read_mac
        self.began = began
        self.last = None  # the previous read: {'at', 'procs': {pid: bytes}, 'mac': bytes or None}
        with store.h.lock:
            store.h.db.executescript("""CREATE TABLE IF NOT EXISTS disk_writes(
              at INTEGER PRIMARY KEY,seconds INTEGER,darkbloom INTEGER,mac INTEGER);""")

    def added(self, pid, written, before):
        """What one process wrote since the previous read."""
        earlier = before['procs'].get(pid)
        if earlier is not None and written >= earlier:
            return written - earlier
        # Not read last time, or its pid was reused: all it has written is new only if it began
        # after the previous read. One already running is a baseline, not a step.
        began = self.began(pid)
        return written if began is not None and began >= before['at'] - 1 else 0

    def observe(self, now, processes):
        """Read the counters and save what they added since the previous read. Returns the saved
        (Darkbloom bytes, Mac bytes), or None for a first read (a baseline) or nothing known."""
        procs = {}
        for pid in darkbloom_pids(processes):
            written = self.read_process(pid)
            if written is not None:
                procs[pid] = written
        mac = self.read_mac()
        before, self.last = self.last, {'at': now, 'procs': procs, 'mac': mac}
        if before is None or now <= before['at']:
            return None
        # An empty process list is a failed `ps`, not a Mac without Darkbloom: unknown, not 0.
        darkbloom = sum(self.added(pid, n, before) for pid, n in procs.items()) if processes else None
        # A reboot zeroes the SSD's counter: that step's total is unknown.
        step = mac - before['mac'] if mac is not None and before['mac'] is not None else None
        if step is not None and step < 0:
            step = None
        if darkbloom is None and step is None:
            return None
        with self.store.h.lock:
            self.store.h.db.execute(
                'INSERT OR REPLACE INTO disk_writes VALUES(?,?,?,?)',
                (int(now), max(1, int(now - before['at'])), darkbloom, step),
            )
            self.store.h.db.commit()
        return darkbloom, step

    def report(self, now):
        """GET /api/disk-writes: bytes written in the last 24 hours (null: not known), and how
        many seconds of them were counted."""
        if not self.enabled:
            return {'available': False}
        start = now - WINDOW_SECONDS
        with self.store.h.lock:
            rows = self.store.h.db.execute(
                'SELECT at,seconds,darkbloom,mac FROM disk_writes WHERE at>? ORDER BY at',
                (int(start),),
            ).fetchall()
        dark = mac = counted = 0.0
        has_dark = has_mac = False
        for at, seconds, d, m in rows:
            share = min(1.0, max(0.0, (at - start) / seconds))  # a step across the window's start
            if d is not None:
                dark, has_dark = dark + d * share, True
            if m is not None:
                mac, has_mac = mac + m * share, True
            if d is not None or m is not None:
                counted += seconds * share
        return {
            'available': True,
            'windowSeconds': WINDOW_SECONDS,
            'countedSeconds': round(min(counted, WINDOW_SECONDS)),
            'darkbloomBytes': round(dark) if has_dark else None,
            'macBytes': round(mac) if has_mac else None,
            'heavyBytes': HEAVY_BYTES,
        }

    def loop(self, stop, processes):
        """Read every 5 minutes until `stop` is set. `processes()`: the collector's latest list."""
        if stop.wait(FIRST_READ_SECONDS):
            return
        while True:
            try:
                self.observe(self.clock(), processes())
            except Exception:
                log.exception('Disk writes read failed')
            if stop.wait(EVERY_SECONDS):
                return


def main():
    """What both counters say right now: Darkbloom's processes and the SSD total."""
    out = subprocess.run(
        ['/bin/ps', '-axo', 'pid=,comm='], capture_output=True, text=True, timeout=5, check=True
    ).stdout
    rows = []
    for line in out.splitlines():
        pid, _, command = line.strip().partition(' ')
        name = command.strip().rsplit('/', 1)[-1]
        if pid.isdigit() and is_darkbloom(name):
            rows.append({'pid': int(pid), 'name': name, 'bytesWritten': process_bytes(int(pid))})
    print(
        json.dumps(
            {
                'at': time.time(),
                'darkbloom': rows,
                'ssdBytesWrittenSinceBoot': mac_bytes(),
            },
            indent=2,
        )
    )


if __name__ == '__main__':
    main()
