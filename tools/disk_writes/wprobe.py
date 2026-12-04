"""Write probe: attribute bytes written by this process (per thread, /proc/thread-self/io wchar)
to the SQL call sites of BloomGauge's native modules.  Linux only."""

import collections
import os
import sqlite3
import sys
import threading
import time

_REAL_CONNECT = sqlite3.connect
LOCK = threading.Lock()
STATS = collections.defaultdict(lambda: [0, 0])  # key -> [bytes, calls]
CACHE_KEYS = collections.defaultdict(
    lambda: [0, 0, 0]
)  # key -> [bytes written, calls, payload bytes]
ENABLED = False


def thread_wchar():
    with open('/proc/thread-self/io', 'rb') as f:
        for line in f:
            if line.startswith(b'wchar:'):
                return int(line.split()[1])
    return 0


def process_io():
    out = {}
    with open('/proc/self/io', 'rb') as f:
        for line in f:
            k, v = line.decode().split(':')
            out[k] = int(v)
    return out


def owner():
    f = sys._getframe(2)
    first = None
    while f is not None:
        name = f.f_code.co_filename
        if 'wprobe' not in name:
            site = '%s:%d %s' % (os.path.basename(name), f.f_lineno, f.f_code.co_name)
            if first is None:
                first = site
            if not name.endswith('history.py'):
                return site, first
        f = f.f_back
    return first or '?', first or '?'


def record(site, delta):
    if delta <= 0:
        return
    with LOCK:
        s = STATS[site]
        s[0] += delta
        s[1] += 1


class Probe(sqlite3.Connection):
    def _wrap(self, name, args, kwargs):
        method = getattr(super(), name)
        if not ENABLED:
            return method(*args, **kwargs)
        before = thread_wchar()
        try:
            return method(*args, **kwargs)
        finally:
            delta = thread_wchar() - before
            if delta > 0:
                site, first = owner()
                record(site, delta)
                if name == 'execute' and args and isinstance(args[0], str):
                    q = args[0]
                    if 'INTO cache' in q and len(args) > 1:
                        p = args[1]
                        with LOCK:
                            c = CACHE_KEYS[str(p[0])[:60]]
                            c[0] += delta
                            c[1] += 1
                            c[2] += len(p[2]) if len(p) > 2 and isinstance(p[2], str) else 0

    def execute(self, *a, **k):
        return self._wrap('execute', a, k)

    def executemany(self, *a, **k):
        return self._wrap('executemany', a, k)

    def executescript(self, *a, **k):
        return self._wrap('executescript', a, k)

    def commit(self, *a, **k):
        return self._wrap('commit', a, k)


def connect(*args, **kwargs):
    kwargs.setdefault('factory', Probe)
    return _REAL_CONNECT(*args, **kwargs)


def install():
    sqlite3.connect = connect


def report(seconds, top=25):
    rows = sorted(STATS.items(), key=lambda kv: -kv[1][0])
    total = sum(v[0] for _, v in rows)
    lines = [
        'attributed %.1f MB in %.0f s = %.2f GB/day'
        % (total / 1e6, seconds, total / seconds * 86400 / 1e9)
    ]
    for site, (b, n) in rows[:top]:
        lines.append(
            '%9.2f MB %6.2f GB/day %7d calls %9.1f KB/call  %s'
            % (b / 1e6, b / seconds * 86400 / 1e9, n, b / max(n, 1) / 1e3, site)
        )
    keys = sorted(CACHE_KEYS.items(), key=lambda kv: -kv[1][0])
    if keys:
        lines.append('-- cache keys (bytes written to disk, calls, avg payload KB)')
        for k, (b, n, p) in keys[:15]:
            lines.append(
                '%9.2f MB %6.2f GB/day %7d calls  payload %8.1f KB  %s'
                % (b / 1e6, b / seconds * 86400 / 1e9, n, p / max(n, 1) / 1e3, k)
            )
    return '\n'.join(lines)
