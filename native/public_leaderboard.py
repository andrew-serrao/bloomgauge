"""Darkbloom's public leaderboard for the Top accounts block (Analysis > Network & time slots).

The ranking is Darkbloom's own (GET /v1/leaderboard?window=24h&limit=200, no sign-in): account
pseudonyms with account-level earnings, tokens and paid jobs over the last 24 hours, across all
models. It is read when the page asks, at most once every CACHE_SECONDS, so nothing polls while
nobody looks. A failed read keeps the last good one (status 'stale'); a retry waits RETRY_SECONDS.
The idea is Ben Buschmann's leaderboard page (darkbloom.benbuschmann.com/leaderboard); nothing
here calls his server.
"""

import json, logging, threading, time, urllib.error, urllib.request
from datetime import datetime

log = logging.getLogger('bloom.public_leaderboard')

URL = 'https://api.darkbloom.dev/v1/leaderboard?window=24h&limit=200'
CACHE_SECONDS = 600
RETRY_SECONDS = 30
MAX_ROWS = 200


def number(value):
    """A finite non-negative number, else None (a bool is not one)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float('inf'), float('-inf')) or value < 0:
        return None
    return value


def read(raw):
    """Darkbloom's answer as {'updatedAt', 'entries'}, or None unless it is a leaderboard. A row
    without a name, rank or earnings is left out, never read as 0."""
    if not isinstance(raw, dict) or raw.get('window') != '24h':
        return None
    rows = raw.get('entries')
    if not isinstance(rows, list):
        return None
    entries = []
    for row in rows[:MAX_ROWS]:
        if not isinstance(row, dict):
            continue
        name, rank = row.get('pseudonym'), number(row.get('rank'))
        earned = number(row.get('earnings_micro_usd'))
        if not isinstance(name, str) or not name.strip() or rank is None or earned is None:
            continue
        entries.append(
            {
                'rank': int(rank),
                'name': name.strip()[:80],
                'earned': earned / 1e6,
                'tokens': number(row.get('tokens')),
                'jobs': number(row.get('jobs')),
            }
        )
    entries.sort(key=lambda e: e['rank'])
    updated = None
    stamp = raw.get('updated_at')
    if isinstance(stamp, str):
        try:
            updated = datetime.fromisoformat(stamp.replace('Z', '+00:00')).timestamp()
        except ValueError:
            pass
    return {'updatedAt': updated, 'entries': entries}


def fetch(url=URL):
    req = urllib.request.Request(
        url, headers={'Accept': 'application/json', 'User-Agent': 'BloomDashboard/1.1'}
    )
    with urllib.request.urlopen(req, timeout=18) as res:
        return json.loads(res.read(2 * 1024 * 1024))


class PublicLeaderboard:
    def __init__(self, fetcher=fetch, clock=time.time):
        self.fetcher = fetcher
        self.clock = clock
        self.lock = threading.Lock()
        self.value = None
        self.fetched_at = 0.0
        self.failed_at = None
        self.error = None

    def snapshot(self):
        """{'status': 'ok'|'stale'|'missing', 'at', 'updatedAt', 'entries', 'error'}."""
        with self.lock:
            now = self.clock()
            fresh = self.value is not None and now - self.fetched_at < CACHE_SECONDS
            waiting = self.failed_at is not None and now - self.failed_at < RETRY_SECONDS
            if not fresh and not waiting:
                try:
                    value = read(self.fetcher())
                    if value is None:
                        raise ValueError('Invalid leaderboard')
                    self.value, self.fetched_at = value, now
                    self.failed_at = self.error = None
                except Exception as exc:
                    self.failed_at = now
                    self.error = (
                        f'HTTP {exc.code}'
                        if isinstance(exc, urllib.error.HTTPError)
                        else 'Connection unavailable'
                    )
                    log.warning('Public leaderboard read failed: %s', self.error)
            if self.value is None:
                return {'status': 'missing', 'at': now, 'entries': [], 'error': self.error}
            return {
                'status': 'ok' if self.error is None else 'stale',
                'at': now,
                'updatedAt': self.value['updatedAt'],
                'entries': self.value['entries'],
                'error': self.error,
            }
