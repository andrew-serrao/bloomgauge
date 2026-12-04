"""Log-only check of the Kept busy ceiling against the Standard rule's prices (1.63; Andrew, Oct 20:
"log the ceiling check for 1.63"). It changes no decision.

Each time the Manager weighs a switch on pay now (switch_rules.pay_signal rows with test 'pay'),
this notes whether the model's busiest stretches on this Mac (pay_ceiling.model_peaks, at the list
price) would have capped the price the rule used, and whether capping home and the model would have
changed the newest window's pass. After about a week of the Mac running it, the counts say how often
the ceiling matters before the Manager and the Pay now graph both move to a ceiling-capped estimate
(they have to change together: native notes bloomgauge/state/manager-rules-1-63.md).

  peaks     each model's PEAK_PERCENTILE busy-stretch rate over the last 30 days, from this Mac's own
            traffic history (the same /api/traffic-history answers the browser reads), refreshed once a
            day on a background thread and kept in the history cache. A model under PEAK_MIN_STRETCHES
            has none: counted as 'noPeak'.
  prices    the listed price per token (network_board.prices) and the network's prompt tokens per
            output token over the last day (network_board.day).
  counts    per model, by UTC day, kept 14 days: windows seen, capped, no peak, no price, and how often
            the pass flipped; plus the latest few examples. Read at view()['ceilingCheck'].
"""

import logging
import math
import threading
import time

import pay_ceiling

log = logging.getLogger(__name__)

CACHE_PEAKS = 'pay-peaks-v1'
CACHE_LOG = 'ceiling-check-v1'
HISTORY_SECONDS = 30 * 86400
CHUNK_SECONDS = 10 * 3600  # the collector answers a 10-hour request in one-minute points
REFRESH_SECONDS = 86400
RETRY_SECONDS = 1800
OBSERVE_SECONDS = 300  # one note per 5-minute window
KEEP_DAYS = 14
KEEP_EXAMPLES = 40


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def day_of(now):
    return time.strftime('%Y-%m-%d', time.gmtime(now))


class CeilingCheck:
    def __init__(self, history, read_history, board, clock=time.time, spawn=None):
        """`read_history(start, end)` -> one traffic-history answer (metric tokens, scope models) or
        None; `board(now)` -> network_board.report(...) or None. `spawn(fn)` runs a refresh (a daemon
        thread by default; tests run it inline)."""
        self.h = history
        self.read = read_history
        self.board = board
        self.clock = clock
        self.spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.lock = threading.Lock()
        self.refreshing = False
        self.retry_at = 0
        self.stored = self.load(CACHE_PEAKS)
        self.counts = self.load(CACHE_LOG) or {'days': {}, 'examples': [], 'since': None}
        self.last = 0

    def load(self, key):
        try:
            data = self.h.cache(key)
        except Exception:
            log.exception('Ceiling check: %s unreadable', key)
            return None
        return data if isinstance(data, dict) else None

    # -- peaks --

    def peaks(self, now):
        """{model: output tokens a minute} from the cache; starts a refresh when it is a day old."""
        stored = self.stored if isinstance(self.stored, dict) else None
        at = stored.get('at') if stored else None
        due = not finite(at) or now - at >= REFRESH_SECONDS
        if due and now >= self.retry_at:
            with self.lock:
                start = not self.refreshing
                self.refreshing = True
            if start:
                self.spawn(lambda: self.refresh(now))
        out = (stored or {}).get('peaks')
        return out if isinstance(out, dict) else {}

    def refresh(self, now):
        try:
            stretches = {}
            answered = 0
            start = now - HISTORY_SECONDS
            while start < now:
                try:
                    answer = self.read(start, min(now, start + CHUNK_SECONDS))
                except Exception:
                    log.exception('Ceiling check: traffic history chunk failed')
                    answer = None
                if answer is not None:
                    pay_ceiling.collect_stretches(answer, stretches)
                    answered += 1
                start += CHUNK_SECONDS
            if answered:
                stored = {'at': now, 'peaks': pay_ceiling.model_peaks(stretches)}
                self.stored = stored
                self.h.cache(CACHE_PEAKS, stored)
            else:
                self.retry_at = now + RETRY_SECONDS
        finally:
            with self.lock:
                self.refreshing = False

    # -- the check --

    def prices(self, now):
        """({model: (input, output) USD per million}, prompt tokens per output token or None)."""
        try:
            board = self.board(now) or {}
        except Exception:
            log.exception('Ceiling check: price board unavailable')
            return {}, None
        listed = {}
        for row in (board.get('prices') or {}).get('models') or ():
            if isinstance(row, dict) and isinstance(row.get('model'), str):
                listed[row['model']] = (
                    row.get('inputUSDPerMillion'),
                    row.get('outputUSDPerMillion'),
                )
        day = board.get('day') or {}
        return listed, pay_ceiling.prompt_per_output(
            day.get('promptTokens'), day.get('outputTokens')
        )

    def ceiling(self, model, peaks, listed, ratio):
        """(dollars an hour or None, why not)."""
        if model not in peaks:
            return None, 'noPeak'
        price = listed.get(model)
        usd = pay_ceiling.ceiling_usd(peaks[model], *(price or (None, None)), ratio)
        return (usd, None) if usd is not None else (None, 'noPrice')

    def observe(self, decision, now):
        """Note the rule's pay rows in `decision` (the Manager's answer); at most once per window."""
        if not finite(now) or now - self.last < OBSERVE_SECONDS:
            return
        rules = ((decision or {}).get('manager') or {}).get('rules') or {}
        home = rules.get('home')
        rows = [
            r
            for r in rules.get('rows') or ()
            if isinstance(r, dict) and r.get('test') == 'pay' and isinstance(r.get('payNow'), dict)
        ]
        if not rows or not home:
            return
        self.last = now
        peaks = self.peaks(now)
        listed, ratio = self.prices(now)
        bucket = self.counts['days'].setdefault(day_of(now), {})
        if self.counts.get('since') is None:
            self.counts['since'] = now
        home_cap, _ = self.ceiling(home, peaks, listed, ratio)
        for r in rows:
            model = r['model']
            priced, home_priced = r['payNow'].get('model'), r['payNow'].get('home')
            if not finite(priced) or not finite(home_priced):
                continue
            cap, why = self.ceiling(model, peaks, listed, ratio)
            row = bucket.setdefault(
                model,
                {'seen': 0, 'capped': 0, 'noPeak': 0, 'noPrice': 0, 'flips': 0, 'homeCapped': 0},
            )
            row['seen'] += 1
            if cap is None:
                row[why] += 1
            capped = cap is not None and priced > cap
            row['capped'] += capped
            home_capped = home_cap is not None and home_priced > home_cap
            row['homeCapped'] += home_capped
            gain, need = r.get('gain'), r.get('need')
            if capped or home_capped:
                m = min(priced, cap) if cap is not None else priced
                h = min(home_priced, home_cap) if home_cap is not None else home_priced
                if finite(gain) and finite(need):
                    floor = need * (1 - pay_now_grace())
                    flipped = (gain >= floor) != (m - h >= floor)
                    row['flips'] += flipped
                    self.counts['examples'].append(
                        {
                            'at': int(now),
                            'model': model,
                            'priced': round(priced, 5),
                            'ceiling': round(cap, 5) if cap is not None else None,
                            'home': round(home_priced, 5),
                            'homeCeiling': round(home_cap, 5) if home_cap is not None else None,
                            'need': round(need, 5),
                            'flipped': bool(flipped),
                        }
                    )
        del self.counts['examples'][:-KEEP_EXAMPLES]
        for old in sorted(self.counts['days'])[:-KEEP_DAYS]:
            self.counts['days'].pop(old, None)
        try:
            self.h.cache(CACHE_LOG, self.counts)
        except Exception:
            log.exception('Ceiling check: could not save the counts')

    def view(self):
        """The counts, for the Manager's view: {'since', 'days', 'examples', 'peaks' (the models
        with a peak), 'peaksAt'}."""
        stored = self.stored if isinstance(self.stored, dict) else {}
        return {
            'since': self.counts.get('since'),
            'days': self.counts.get('days'),
            'examples': list(self.counts.get('examples') or ()),
            'peaksAt': stored.get('at'),
            'peaks': {k: round(v) for k, v in (stored.get('peaks') or {}).items()},
        }


def pay_now_grace():
    import switch_rules  # switch_rules imports pay_now only; avoid a cycle at import time

    return getattr(switch_rules, 'GRACE_SHARE', 0.0)  # the 10% grace, once it has merged
