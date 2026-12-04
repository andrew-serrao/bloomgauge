"""Memory fit proven by serving: a model this Mac served with N GB in the pool fits in N GB.

BloomGauge's own load estimate (optimizer.memory_budget: weights + reserve + activation + 1 GB)
can ask for more than Darkbloom needs. Oct 30 08:34 CT, Andrew's 48 GB M5 Pro served Qwen 3.5 35B
A3B for an hour while the estimate said 34.6 GB needed and 33.3 GB in the pool: the Control card
called the running model "Not enough verified available memory", and the trial's way back to it
could have been held (Manager headroom +1 GB on top).

A proof is the smallest pool (`afterUnloadGB`: available + what Darkbloom reports resident, the
same reading every load check uses) seen while the model served alone and its minutes counted,
over the last WINDOW_SECONDS. A load check then needs at most that much (`cap`), and no Manager
headroom on top (`headroom`): the margin is already in what actually happened. Only readings with
Darkbloom's resident memory reported count: without it the pool would be undercounted and the
proof looser than what was seen. A proof never makes a model fit that never ran here, and a load
that fails anyway is the usual failed load (held, the previous model restored).
"""

import math
import threading

WINDOW_SECONDS = 14 * 24 * 3600
CACHE_KEY = 'fit-proofs-v1'  # history cache: {device: {model: {'gb', 'since', 'at'}}}
SAVE_STEP_GB = 0.1  # a new smallest pool is saved only when it is at least this much smaller

lock = threading.Lock()
proofs = {}  # this Mac's: {model: {'gb', 'since', 'at'}}


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def fresh(p, now):
    return (
        isinstance(p, dict)
        and finite(p.get('gb'))
        and finite(p.get('since'))
        and 0 <= now - p['since'] < WINDOW_SECONDS
    )


def load(saved, device):
    """Replace the proofs with this device's saved ones (the history cache's value)."""
    mine = saved.get(device) if isinstance(saved, dict) and isinstance(device, str) else None
    with lock:
        proofs.clear()
        if isinstance(mine, dict):
            proofs.update(
                {m: dict(p) for m, p in mine.items() if isinstance(m, str) and isinstance(p, dict)}
            )


def pool(hardware, provider):
    """The pool a load check reads (memory_budget's afterUnloadGB), or None without Darkbloom's
    resident memory reported."""
    total = (hardware or {}).get('memoryTotalGB')
    available = (hardware or {}).get('memoryAvailableGB')
    resident = (provider or {}).get('memoryGB')
    if not all(finite(v) for v in (total, available, resident)) or resident <= 0 or available < 0:
        return None
    return min(total, available + resident)


def record(model, hardware, provider, now):
    """`model` is serving alone and counting: note the pool. True when the proofs changed enough
    to save."""
    gb = pool(hardware, provider)
    if not isinstance(model, str) or not model or gb is None:
        return False
    with lock:
        p = proofs.get(model)
        if not fresh(p, now):
            proofs[model] = {'gb': round(gb, 2), 'since': now, 'at': now}
            return True
        if gb <= p['gb'] - SAVE_STEP_GB:
            proofs[model] = {**p, 'gb': round(gb, 2), 'at': now}
            return True
        return False


def snapshot():
    with lock:
        return {m: dict(p) for m, p in proofs.items()}


def proven(model, now):
    """The proven pool for `model` in GB, or None."""
    with lock:
        p = proofs.get(model)
        return p['gb'] if fresh(p, now) else None


def cap(model, required, now):
    """(requiredGB, provenGB or None): the estimate, lowered to what this Mac served it in."""
    gb = proven(model, now) if finite(required) else None
    if gb is None or gb >= required:
        return required, None
    return gb, gb


def headroom(budget, gb):
    """The Manager's extra margin for this budget: none on a proven fit."""
    return 0 if (budget or {}).get('provenGB') is not None else gb
