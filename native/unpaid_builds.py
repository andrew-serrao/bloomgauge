"""Unpaid builds: models in Darkbloom's catalog that earned nothing across the whole network in
Darkbloom's own 7-day earnings (/v1/stats `model_earnings`), which the Manager in Recommended
mode never runs, recommends or tries (manager.choose_home, recommend.Recommender.look).

Why (a tester's M4 Max 64 GB, Nov 8-9): the Manager held gemma-4-26b, the full-size Gemma build,
for about 25 hours with no requests, and came back to it after a trial of another model. That
build had no paid job on any Mac sharing data with BloomGauge since Nov 3 (all paid Gemma work
goes to gemma-4-26b-qat-4bit), yet with only Rough estimates for the other models on that Mac
the Manager had no reason it trusts to leave. Exploration also tried it on 8 Macs, since nobody
like them had pay for it.

The rule (backtest Oct 27 - Nov 17, 172 sharing Macs, actual paid jobs; thread "Stop Manager
staying on unpaid model"): a build is unpaid when Darkbloom lists it in its catalog (`models`)
but its 7-day `model_earnings` has no positive figure for it. On that data a 7-day window flags
only gemma-4-26b and gemma-4-26b-8bit and never a model that was paid within the next day;
1-2 day windows flagged Nemotron 3.5 Super and Ternary Bonsai 27B, which were paid again within a
day, and a Mac's own $0 streak (12 h) fired 227 times on models that pay, against once on an
unpaid build. A model new to this app is never unpaid during its first NEW_SECONDS (a new model
usually earns within hours). Anything unreadable (no earnings block, another window, a stale
reading) means no unpaid builds: the Manager then behaves as before.

Fed only by the /v1/stats fetch the app already makes every 60 s (Network.listeners). Stores
only model ids and when this app first saw each (history cache, KEY)."""

import logging
import math
import threading
import time

log = logging.getLogger('bloom.unpaid_builds')

KEY = 'unpaid_builds'
SCHEMA = 1
WINDOW = '7d'  # model_earnings' window; any other is not read
NEW_SECONDS = 24 * 3600  # a model this app first saw this recently is never unpaid
STALE_SECONDS = 6 * 3600  # an older reading (the API down for hours) flags nothing
SAVE_SECONDS = 600
MAX_MODELS = 400


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def model_id(v):
    return isinstance(v, str) and 0 < len(v) <= 200


def catalog(data):
    """The model ids /v1/stats lists in `models`, or None when it lists none."""
    rows = data.get('models') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return None
    ids = {r.get('id') for r in rows if isinstance(r, dict) and model_id(r.get('id'))}
    return ids or None


def paid(data):
    """The model ids with positive 7-day earnings in /v1/stats `model_earnings`, or None when that
    block is missing, malformed or over another window (then nothing is unpaid)."""
    block = data.get('model_earnings') if isinstance(data, dict) else None
    if not isinstance(block, dict) or block.get('window') != WINDOW:
        return None
    rows = block.get('models')
    if not isinstance(rows, list) or not rows:
        return None
    out = set()
    for r in rows:
        if not isinstance(r, dict) or not model_id(r.get('id')):
            continue
        try:
            micro = float(r.get('earnings_micro_usd'))
        except (TypeError, ValueError):
            micro = math.nan
        if not math.isfinite(micro) or micro > 0:
            out.add(r['id'])  # an unreadable figure counts as paid: never flag on a doubt
    return out


def unpaid_now(data, first_seen, now):
    """Pure: the catalog's models with no 7-day earnings, first seen at least NEW_SECONDS before
    `now` (`first_seen`: {model: time}; a model missing from it counts as new)."""
    ids, earned = catalog(data), paid(data)
    if ids is None or earned is None:
        return frozenset()
    return frozenset(
        m
        for m in ids - earned
        if finite((first_seen or {}).get(m)) and now - first_seen[m] >= NEW_SECONDS
    )


class UnpaidBuilds:
    """The latest unpaid set, from each /v1/stats reading (on_network)."""

    def __init__(self, history=None, clock=time.time):
        self.h = history
        self.clock = clock
        self.lock = threading.Lock()
        self.first_seen = {}
        self.unpaid = frozenset()
        self.earned = frozenset()  # builds with positive 7-day earnings (paid_swaps)
        self.read_at = None
        self.saved_at = 0
        self._load()

    def _load(self):
        if self.h is None:
            return
        try:
            saved = self.h.cache(KEY)
        except Exception:
            log.exception('Could not read the unpaid-build state')
            return
        if isinstance(saved, dict) and saved.get('schema') == SCHEMA:
            seen = saved.get('firstSeen') if isinstance(saved.get('firstSeen'), dict) else {}
            self.first_seen = {
                m: t for m, t in list(seen.items())[:MAX_MODELS] if model_id(m) and finite(t)
            }

    def _save(self, now):
        if self.h is None or now - self.saved_at < SAVE_SECONDS:
            return
        self.saved_at = now
        try:
            self.h.cache(KEY, {'schema': SCHEMA, 'firstSeen': dict(self.first_seen)})
        except Exception:
            log.exception('Could not save the unpaid-build state')

    def on_network(self, key, data, at):
        """Network.listeners hook: every successful public fetch; only /v1/stats is read."""
        if key != 'stats' or not isinstance(data, dict):
            return
        try:
            ids = catalog(data)
            with self.lock:
                for m in sorted(ids or ()):
                    if m not in self.first_seen and len(self.first_seen) < MAX_MODELS:
                        self.first_seen[m] = at
                before = self.unpaid
                self.unpaid = unpaid_now(data, self.first_seen, at)
                self.earned = frozenset(paid(data) or ())
                self.read_at = at
                self._save(at)
            if self.unpaid != before:
                log.info('Unpaid builds (7-day network earnings $0): %s', sorted(self.unpaid))
        except Exception:
            log.exception('Unpaid-build reading failed; nothing is flagged')

    def models(self, now=None):
        """The unpaid builds now; empty without a reading in the last STALE_SECONDS."""
        now = self.clock() if now is None else now
        with self.lock:
            fresh = finite(self.read_at) and -300 <= now - self.read_at <= STALE_SECONDS
            return self.unpaid if fresh else frozenset()

    def paid_models(self, now=None):
        """The builds with positive 7-day network earnings; empty when stale, as models()."""
        now = self.clock() if now is None else now
        with self.lock:
            fresh = finite(self.read_at) and -300 <= now - self.read_at <= STALE_SECONDS
            return self.earned if fresh else frozenset()


def of(o, now):
    """The unpaid builds the optimizer `o` knows (collector sets o.unpaid_builds), never raising."""
    watch = getattr(o, 'unpaid_builds', None)
    if watch is None:
        return frozenset()
    try:
        found = watch.models(now)
        return frozenset(found) if isinstance(found, (set, frozenset)) else frozenset()
    except Exception:
        log.exception('Unpaid builds unavailable; nothing is flagged')
        return frozenset()


def paid_swaps(selected, unpaid, earned, builds):
    """Pure: unpaid builds in the Manager's model list (`selected`) whose paid build is missing
    from it, as [{'model': unpaid build, 'paid': build to turn on}], in list order.

    Why (The.PhD's M4 Max 64 GB, Nov 20): their list held gemma-4-26b ($0 network-wide for 7 days,
    which Recommended never picks) but not gemma-4-26b-qat-4bit, the build all paid Gemma work goes
    to, so the Manager could never choose Gemma (2 of 69 Macs had this gap). A display only: the
    Manager never reads it.

    The paid build is the one Darkbloom's public model name stands for now (`builds`: {public
    name: build}, model_builds.ModelBuildWatch, checked by `created` time), never a guess from the
    id: nothing is said when that link is unknown. It must have positive 7-day earnings (`earned`).
    """
    if not selected or not unpaid or not earned or not isinstance(builds, dict):
        return []
    chosen = [m for m in selected if isinstance(m, str)]
    out = []
    for m in chosen:
        to = builds.get(m)
        if (
            m in unpaid
            and model_id(to)
            and to != m
            and to in earned
            and to not in unpaid
            and to not in chosen
            and all(s['paid'] != to for s in out)
        ):
            out.append({'model': m, 'paid': to})
    return out


def swaps_of(o, selected, now):
    """paid_swaps for the optimizer `o` (collector sets o.unpaid_builds and o.model_builds), never
    raising: [] when either is missing or unreadable."""
    watch = getattr(o, 'unpaid_builds', None)
    builds = getattr(o, 'model_builds', None)
    if watch is None or builds is None:
        return []
    try:
        return paid_swaps(selected, watch.models(now), watch.paid_models(now), builds.public())
    except Exception:
        log.exception('Paid-build check unavailable; no notice')
        return []
