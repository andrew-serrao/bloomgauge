"""Verified local work and idle intervals on this Mac (demand_observed).

No counter backfill or inferred warm time: collection gaps, identity changes and pre-warming break
intervals. activity() says whether this Mac is idle now and since when (Decision details); the
Opportunity lab reads the saved intervals' first work. Was part of demand_trials.py, whose trials
went with the demand-following strategy (beta 58).
"""

import math
import threading

from model_readiness import session_key
from model_combinations import selection_key
from optimizer_store import CONTINUITY_SECONDS


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


class LocalActivity:
    def __init__(self, history):
        self.h = history
        self.lock = threading.RLock()
        self.previous = None
        self.segment = None
        with self.h.lock:
            self.h.db.execute("""CREATE TABLE IF NOT EXISTS demand_observed(
                account TEXT,device TEXT,session TEXT,model TEXT,start REAL,end REAL,
                requests REAL,tokens REAL,busy INTEGER,first_work REAL,
                PRIMARY KEY(account,device,session,start))""")
            self.h.db.commit()

    def observe(self, account, device, raw, now, ready, proof):
        with self.lock:
            stats = raw.get('stats') or {}
            at = raw.get('written_at')
            valid = bool(
                ready
                and account
                and device
                and numeric(at)
                and -5 < now - at < 15
                and numeric(proof)
                and at >= proof
                and isinstance(raw.get('inference_active'), bool)
                and all(numeric(stats.get(k)) for k in ('requests_served', 'tokens_generated'))
            )
            if not valid:
                self.previous = self.segment = None
                return
            key = (
                account,
                device,
                session_key(raw),
                selection_key(raw.get('advertised_models')),
                proof,
            )
            current = dict(
                key=key,
                at=at,
                requests=stats['requests_served'],
                tokens=stats['tokens_generated'],
                active=raw['inference_active'],
            )
            previous = self.previous
            if previous == current:
                return
            self.previous = current
            continuous = bool(
                previous
                and key == previous['key']
                and 0 < at - previous['at'] <= CONTINUITY_SECONDS
                and all(current[k] >= previous[k] for k in ('requests', 'tokens'))
            )
            if not continuous:
                self.segment = None
                return
            requests, tokens = (current[k] - previous[k] for k in ('requests', 'tokens'))
            busy = bool(current['active'] or previous['active'] or requests or tokens)
            segment = self.segment
            # Idle segments may stay open; work segments cap at a minute so
            # bounded trials do not smear a whole session across their cutoff.
            if (
                not segment
                or segment['end'] != previous['at']
                or segment['busy'] != busy
                or busy
                and at - segment['start'] > 60
            ):
                segment = dict(
                    start=previous['at'],
                    end=at,
                    requests=requests,
                    tokens=tokens,
                    busy=busy,
                    firstWorkAt=at if requests or tokens else None,
                )
            else:
                segment = {
                    **segment,
                    'end': at,
                    'requests': segment['requests'] + requests,
                    'tokens': segment['tokens'] + tokens,
                    'firstWorkAt': segment['firstWorkAt'] or (at if requests or tokens else None),
                }
            self.segment = segment
            with self.h.lock:
                self.h.db.execute(
                    'INSERT OR REPLACE INTO demand_observed VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (
                        *key[:4],
                        segment['start'],
                        at,
                        segment['requests'],
                        segment['tokens'],
                        int(busy),
                        segment['firstWorkAt'],
                    ),
                )
                self.h.db.commit()

    def activity(self, account, device, raw, now):
        with self.lock:
            previous, segment = self.previous, self.segment
            stats = raw.get('stats') or {}
            # The collector can advance while a decision reads history. A newer
            # sample with monotonic counters is fresh work, not lost telemetry.
            ordered = sorted(
                [
                    previous or {},
                    {
                        'at': raw.get('written_at'),
                        'requests': stats.get('requests_served'),
                        'tokens': stats.get('tokens_generated'),
                    },
                ],
                key=lambda r: r.get('at') if numeric(r.get('at')) else -1,
            )
            monotonic = (
                all(numeric(r.get(k)) for r in ordered for k in ('at', 'requests', 'tokens'))
                and all(ordered[1][k] >= ordered[0][k] for k in ('requests', 'tokens'))
                and (
                    ordered[1]['at'] != ordered[0]['at']
                    or all(ordered[1][k] == ordered[0][k] for k in ('requests', 'tokens'))
                )
            )
            fresh = bool(
                previous
                and segment
                and previous['key'][:4]
                == (account, device, session_key(raw), selection_key(raw.get('advertised_models')))
                and numeric(raw.get('written_at'))
                and abs(raw['written_at'] - previous['at']) <= CONTINUITY_SECONDS
                and -5 < now - previous['at'] < 15
                and -5 < now - raw['written_at'] < 15
                and monotonic
                and isinstance(raw.get('inference_active'), bool)
            )
            idle = bool(
                fresh
                and raw['inference_active'] is False
                and not segment['busy']
                and all(ordered[0][k] == ordered[1][k] for k in ('requests', 'tokens'))
            )
            return {
                'fresh': fresh,
                'idleSeconds': segment['end'] - segment['start'] if idle else 0,
                'idleSince': segment['start'] if idle else None,
                'observedAt': previous['at'] if fresh else None,
                'busy': not idle if fresh else None,
            }
