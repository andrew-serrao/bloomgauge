"""First-token time for Overview's readout under the CPU, GPU and power graph (1.63).

Two numbers, one sample a minute each, kept for 45 days (a week until 1.63; long enough to test
whether first-token time explains jobs per warm hour at the same load):
- 'mac': Darkbloom's smoothed first-content latency for this Mac (owner API avg_response_time_ms,
  adjusted for prompt prefill by Darkbloom). One value per Mac, not per model or per request, and
  only with the Darkbloom console sign-in.
- 'net': Darkbloom's estimate for a new request on a model (public /v1/models/capacity
  estimated_ttft_ms, every 30 s). An estimate, not a measurement.
"""

import math
import threading

KEEP_SECONDS = 45 * 86400
HOURS = 3


def number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0


class TtftHistory:
    def __init__(self, store):
        self.store = store
        self.lock = threading.RLock()
        self.pruned = 0
        with store.h.lock:
            store.h.db.executescript("""CREATE TABLE IF NOT EXISTS ttft_samples(
              source TEXT,model TEXT,at INTEGER,ms REAL,PRIMARY KEY(source,model,at));""")

    def save(self, rows, now):
        with self.store.h.lock:
            self.store.h.db.executemany(
                'INSERT OR REPLACE INTO ttft_samples VALUES(?,?,?,?)', rows
            )
            if now - self.pruned > 3600:
                self.pruned = now
                self.store.h.db.execute(
                    'DELETE FROM ttft_samples WHERE at<?', (int(now - KEEP_SECONDS),)
                )
            self.store.h.db.commit()

    def on_network(self, key, data, now):
        """Network listener: every model's estimate, bucketed to the minute."""
        if key != 'capacity' or not isinstance(data, dict):
            return
        minute = int(now // 60 * 60)
        rows = [
            ('net', m['id'], minute, float(m['estimated_ttft_ms']))
            for m in data.get('models') or []
            if isinstance(m, dict)
            and isinstance(m.get('id'), str)
            and number(m.get('estimated_ttft_ms'))
        ]
        if rows:
            self.save(rows, now)

    def observe_mac(self, snapshot, now):
        """Reputation snapshot: this Mac's figure while the sign-in reading is fresh."""
        data = (snapshot or {}).get('data') or {}
        value = data.get('responseTimeMs')
        if (
            (snapshot or {}).get('status') != 'ok'
            or not number(value)
            or not number(data.get('updatedAt'))
            or not 0 <= now - data['updatedAt'] <= 150
        ):
            return
        self.save([('mac', '', int(now // 60 * 60), float(value))], now)

    def report(self, model, now, hours=HOURS):
        """The last `hours` of this Mac's figure and of `model`'s network estimate."""
        low = int(now - hours * 3600)
        model = model if isinstance(model, str) else ''
        with self.store.h.lock:
            def series(source, name):
                return [
                    [at, ms]
                    for at, ms in self.store.h.db.execute(
                        'SELECT at,ms FROM ttft_samples WHERE source=? AND model=? AND at>=? '
                        'AND at<=? ORDER BY at',
                        (source, name, low, int(now) + 60),
                    )
                ]
            return {
                'model': model or None,
                'from': low,
                'to': int(now),
                'mac': series('mac', ''),
                'net': series('net', model) if model else [],
            }
