"""CSV export of this Mac's own confirmed earnings, one row per calendar day and model.

Read-only. Same scope as daily earnings: this account's credits for this Mac. No account or
device identifiers, no other users' data.
"""

import csv
import io
import math
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from demand_baselines import read_view
import tiny_jobs

# jobs: credits that were requests (not base rewards); tiny_jobs: those that paid $0.000002 or less
# (tiny_jobs.py), so a day of 1-token calls reads as what it was.
HEADER = ['date', 'model', 'earnings_usd', 'tokens', 'jobs', 'tiny_jobs']
SCOPE = "c.account=? AND (c.model='base_reward' OR EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider))"


def earnings_csv(store, account, device, now, timezone='UTC'):
    if not isinstance(timezone, str) or len(timezone) > 100:
        raise ValueError('Invalid timezone')
    try:
        zone = ZoneInfo(timezone)
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError('Invalid timezone') from None
    if not isinstance(now, (int, float)) or not math.isfinite(now):
        raise ValueError('Invalid time')
    totals = {}
    if account:
        with read_view(store) as view:
            rows = view.h.db.execute(
                'SELECT c.at,c.model,c.micro_usd,c.tokens FROM opt_credits c WHERE '
                + SCOPE
                + ' AND c.at<? ORDER BY c.at',
                (account, device, now),
            )
            for at, model, micro, tokens in rows:
                day = datetime.fromtimestamp(at, zone).date().isoformat()
                t = totals.setdefault((day, model or ''), [0, 0, 0, 0])
                t[0] += micro or 0
                t[1] += tokens or 0
                if model != 'base_reward':
                    t[2] += 1
                    t[3] += tiny_jobs.is_tiny(micro)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator='\n')
    writer.writerow(HEADER)
    for (day, model), (micro, tokens, jobs, tiny) in sorted(totals.items()):
        writer.writerow([day, model, '%.6f' % (micro / 1e6), tokens, jobs, tiny])
    stamp = datetime.fromtimestamp(now, zone).date().isoformat()
    return {'filename': 'BloomGauge-earnings-' + stamp + '.csv', 'csv': out.getvalue(), 'rows': len(totals)}
