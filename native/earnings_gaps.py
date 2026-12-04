"""Money earned while BloomGauge wasn't recording: the lifetime backfill (JMe, Oct 26).

A period's dollar total adds up the credits BloomGauge recorded. Darkbloom's earnings feed lists only
the newest 1,000 credits, so credits that landed while the app was quit (or the Mac asleep or
offline) can't be read afterwards: the Pulse said $2.05 for 24 hours and the console $8.07. The feed
also carries the account's lifetime total, and it moves exactly with the credits it lists (checked
on Oct 26: in 281 s, 16 credits and 3,329 micro-USD both ways). So across a gap

    earned unseen = lifetime now - lifetime at the last poll - credits recorded from this poll

One number for the whole gap: the feed names no hour and no model for money it no longer lists.

Kept only when a gap opens at this poll, that is, when this poll's oldest credit is newer than the
last poll's coverage (optimizer_store.credits starts a new coverage interval then). Overlapping
polls leave no gap, so money that is in the total but never in the list (a credit type it leaves
out, if there is one) is not passed off as "earned while BloomGauge wasn't recording" while the
app runs. The lumps are kept per account in the history cache, newest 200 within 120 days, and
reach the Pulse and Earnings detail as `usd` on the snapshot's coverageIntervals
(live_earnings.api_hourly_snapshot).

The last poll's lifetime total is the earnings snapshot that collector.accept_earnings already
caches (`lifetime`, in dollars), so a gap that ends after an update or a restart still has its
starting point. A gap that had already ended before this was saved has none: it stays "no data".

If BloomGauge stops between a poll's credit commit and the cache write, the next poll's lifetime
growth includes that poll's credits once more: a lump is then too high by one poll's credits (about
20 seconds of earnings), and only when a gap opens right then.
"""

import logging
import math
import sqlite3

log = logging.getLogger('bloom.earnings_gaps')

KEY = 'gap-lumps:'
KEEP_SECONDS = 120 * 86400
KEEP_LUMPS = 200


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def unrecorded_micro(previous, lifetime, recorded):
    """Micro-USD earned and never listed between a poll with lifetime total `previous` and the
    next with `lifetime`, `recorded` being the credits BloomGauge recorded as new from that next
    poll. None when it can't be said: no earlier total, a total that moved backwards, or credits
    recorded beyond its growth (a credit removed, or the total and the list out of step)."""
    if not (finite(previous) and finite(lifetime) and finite(recorded)):
        return None
    unseen = round(lifetime) - round(previous) - round(recorded)
    return unseen if lifetime >= previous and unseen >= 0 else None


def gap_opened(coverage_end, oldest_credit):
    """Whether the poll whose oldest listed credit is `oldest_credit` leaves a gap after the
    coverage that ended at `coverage_end`: the rule optimizer_store.credits merges by (an interval
    that ends at or after the poll's start overlaps it). No credits listed never opens one."""
    return finite(coverage_end) and finite(oldest_credit) and oldest_credit > coverage_end


class GapLumps:
    def __init__(self, history):
        self.h = history

    def coverage_end(self, account):
        """When the latest recorded coverage of `account` ends (None: none yet). Read before the
        poll's credits are saved: saving them extends it."""
        try:
            with self.h.lock:
                row = self.h.db.execute(
                    'SELECT MAX(end) FROM opt_coverage WHERE account=?', (account,)
                ).fetchone()
        except sqlite3.Error:
            return None
        return row[0] if row and finite(row[0]) else None

    def lumps(self, account):
        """[{'start', 'end', 'micro', 'at'}]: one per gap whose unseen money is known."""
        data = self.h.cache(KEY + account) if account else None
        return [
            x
            for x in (data if isinstance(data, list) else [])
            if isinstance(x, dict)
            and all(finite(x.get(k)) for k in ('start', 'end', 'micro'))
            and x['end'] >= x['start']
            and x['micro'] >= 0
        ]

    def add(self, account, start, end, micro, now):
        kept = [
            x
            for x in self.lumps(account)
            if x['start'] != start and x['end'] > now - KEEP_SECONDS
        ]
        kept.append({'start': start, 'end': end, 'micro': micro, 'at': now})
        self.h.cache(KEY + account, sorted(kept, key=lambda x: x['start'])[-KEEP_LUMPS:])

    def poll(self, account, rows, new_ids, previous_usd, lifetime_micro, coverage_end, now):
        """After a poll's credits are saved. `rows` is the poll's validated credit list
        (live_earnings.credit_rows), `new_ids` the ids not recorded before, `previous_usd` the
        lifetime total (dollars) of the poll before this one (None: unknown), `coverage_end` what
        coverage_end() said before the credits were saved. Returns the lump stored, in
        micro-USD, or None. Never raises: a notice must not stop collection."""
        try:
            oldest = min((r['at'] for r in rows), default=None)
            if not gap_opened(coverage_end, oldest):
                return None
            previous = None if previous_usd is None else round(previous_usd * 1e6)
            recorded = sum(r['microUsd'] for r in rows if r['id'] in new_ids)
            micro = unrecorded_micro(previous, lifetime_micro, recorded)
            if micro is None:
                log.info('No lump for a gap: the lifetime total and the credits disagree')
                return None
            self.add(account, coverage_end, oldest, micro, now)
            return micro
        except Exception:
            log.exception('Could not work out the money earned during a gap')
            return None

    def annotate(self, account, gaps):
        """`gaps` ({'start', 'end'} dicts, from live_earnings.api_hourly_snapshot) with `usd`
        added where the lifetime total says how much was earned in them. The same gap has the
        same start and end here, give or take a second."""
        lumps = self.lumps(account)
        for gap in gaps:
            for lump in lumps:
                if abs(lump['start'] - gap['start']) <= 1 and abs(lump['end'] - gap['end']) <= 1:
                    gap['usd'] = lump['micro'] / 1e6
                    break
        return gaps
