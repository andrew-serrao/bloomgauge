"""Can this Mac ever load a model? The one place BloomGauge answers it (beta 52).

Darkbloom's picker rule (darkbloom_setup.fits: size <= RAM - 4 GB) offers models a small Mac
never has room to load: Darkbloom loads only when enough memory is free right now. About 60
24 GB Macs are online at any time and none has a model loaded (BK Strategy Lab, Oct 3). Andrew,
Oct 3: "for Mac's with less than 24gb they're kneecapped anyways". So BloomGauge doesn't offer
what can't load.

Darkbloom v0.9.17's load rule, verified by BK Guardian (work/reliability-research-2026-09-29/
FIT-24GB.md, "Fit rule (verified)"; all GiB): a load is admitted when need <= free - reserve,
need = weights + activation floor + 1 GiB KV (UnifiedMemoryCap.swift:174), weights = catalog
total_size_bytes / 2^30 x 1.2 (ModelScanner+Discovery.swift:19), activation 5.5 or 3.5 for
exactly gpt-oss-20b (UnifiedMemoryCap.swift:106/146), reserve = max(memory_reserve_gb 4, 10% of
memory) (:307-314). "Never" = more than memory - reserve - ~4 GB macOS keeps for itself even on
an idle Mac (guardian_fit's ceiling). So 24 GB fits Qwen3.5 9B (need 13.3) but never GPT-OSS
(18.0) or Bonsai (16.1); 32 GB never fits Qwen3.6 (30.3); 48 GB fits Gemma 4 26B (37.8).
"""

import logging
import math

log = logging.getLogger('bloom.model_fit')

DEFAULT_RESERVE_GB = 4  # provider.toml memory_reserve_gb's default (ProviderConfig.swift:37)
MACOS_GB = 4  # what macOS keeps for itself on an otherwise idle Mac
KV_GB = 1
SCANNER_FACTOR = 1.2  # Darkbloom's weights estimate: files x 1.2
# Exact id only, for that model alone (activation_gb takes one model). A pair's activation is the
# max over its set: model_combinations.pair_budget.
LOW_ACTIVATION = {'gpt-oss-20b': 3.5}
ACTIVATION_GB = 5.5
GIB = 2**30


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def activation_gb(model):
    return LOW_ACTIVATION.get(model, ACTIVATION_GB)


def load_reserve_gb(total_gb, config_reserve=DEFAULT_RESERVE_GB):
    """UnifiedMemoryCap's load reserve: memory_reserve_gb, but at least what the 90% cap (with
    its 2 GiB floor) leaves the OS."""
    return max(config_reserve, total_gb * 0.1, 2)


def catalog_weights_gb(row):
    """Darkbloom's weights estimate for a catalog row (total_size_bytes, else size_gb), or None."""
    if not isinstance(row, dict):
        return None
    total, size = row.get('total_size_bytes'), row.get('size_gb')
    files = total if _number(total) and total > 0 else size * 1e9 if _number(size) and size > 0 else None
    return None if files is None else files / GIB * SCANNER_FACTOR


def load_need_gb(model, weights_gb):
    """What Darkbloom needs free beyond its reserve to load `model` alone, or None."""
    if not (_number(weights_gb) and weights_gb > 0):
        return None
    return weights_gb + activation_gb(model) + KV_GB


def ceiling_gb(total_gb, config_reserve=DEFAULT_RESERVE_GB):
    """The most a model's need can be on an otherwise idle Mac of this size."""
    return total_gb - load_reserve_gb(total_gb, config_reserve) - MACOS_GB


def never_loads(model, weights_gb, total_gb, config_reserve=DEFAULT_RESERVE_GB):
    """True when even an idle Mac of this size never has room to load the model (unknown: False)."""
    need = load_need_gb(model, weights_gb)
    return bool(
        need is not None
        and _number(total_gb)
        and total_gb > 0
        and need > ceiling_gb(total_gb, config_reserve)
    )


def row_never_loads(row, memory_gb):
    """never_loads for a Darkbloom catalog row."""
    return isinstance(row, dict) and never_loads(row.get('id'), catalog_weights_gb(row), memory_gb)


def too_big_reason(model, weights_gb, total_gb, config_reserve=DEFAULT_RESERVE_GB):
    """The model controls' plain reason when the model can never load here, else None."""
    if not never_loads(model, weights_gb, total_gb, config_reserve):
        return None
    free = load_need_gb(model, weights_gb) + load_reserve_gb(total_gb, config_reserve)
    return (
        'Too big for this Mac: loading it needs about %d GB of free memory, and a %d GB Mac '
        'never has that much free.' % (round(free), round(total_gb))
    )


# --- this Mac's own proof, and the one verdict the Manager and switch rules use (beta 53) ---------
# Real evidence beats the estimate (BK Main's beta 52 review): a model resident here now, or one
# this Mac has served or earned with, obviously loads, whatever the rule above predicts. The
# Manager's home and moves (manager.ManagerControl.fit) and your switch rules' targets
# (switch_rules.RuleData.fit) read the same inputs (fit_inputs) and the same verdict (never_here).


def mac_memory_gb(live, raw):
    """This Mac's memory in GB: the hardware reading, else Darkbloom's own (daemon-state
    capacity.total_memory_gb), else None (unknown is never "never")."""
    hardware = live.get('hardware') if isinstance(live, dict) else None
    total = hardware.get('memoryTotalGB') if isinstance(hardware, dict) else None
    if not (_number(total) and total > 0):
        cap = raw.get('capacity') if isinstance(raw, dict) else None
        total = cap.get('total_memory_gb') if isinstance(cap, dict) else None
    return total if _number(total) and total > 0 else None


def served_here(o, live, model, now):
    """This Mac has held or served `model` before: the fit hold's own records
    (guardian_budget.served_here, private builds), else the optimizer's runtime proof
    (Optimizer.served_here). A check that fails counts as proof: nothing is hidden on a guess."""
    live = live if isinstance(live, dict) else {}
    account, device = live.get('account') or '', live.get('device') or ''
    try:
        check = getattr(getattr(o, 'guardian_budget', None), 'served_here', None)
        if callable(check):
            return bool(check(account, device, model, now))
        check = getattr(o, 'served_here', None)
        return bool(device) and callable(check) and bool(check(device, model, now))
    except Exception:
        log.exception('Could not read whether this Mac served %s', model)
        return True


def fit_inputs(o, live, raw, rows, models, now, earned=None, serving=()):
    """never_here's inputs for `models` (a pair stands for both its models): {'memoryGB' (this
    Mac's, mac_memory_gb), 'weights' ({model: Darkbloom's estimate from the catalog,
    catalog_weights_gb}; never_here falls back to the candidate row's memoryGB), 'proven' (of the
    models this rule says never load here, the ones this Mac has proven it loads: resident now
    (daemon-state warm_models), in `earned` (its own complete ready minutes, as
    DemandOptimizer.evidence reads them), served here before (served_here), or in `serving` (what
    the caller counts as running here now))}. Only a model the rule says never loads is checked
    for proof, so the history is read only for those."""
    from model_combinations import members
    from provider_reporting import observed_models

    raw = raw if isinstance(raw, dict) else {}
    names = sorted({n for m in models or () for n in members(m)})
    with o.lock:
        catalog = [r for r in getattr(o, 'catalog', None) or [] if isinstance(r, dict)]
    spec = {r.get('id'): r for r in catalog}
    by_id = {r.get('id'): r for r in rows or [] if isinstance(r, dict)}
    weights = {}
    for model in names:
        w = catalog_weights_gb(spec.get(model))
        if w is not None:
            weights[model] = w
    out = {'memoryGB': mac_memory_gb(live, raw), 'weights': weights, 'proven': []}
    maybe = [m for m in names if never_here(m, by_id.get(m), out)]
    if not maybe:
        return out
    here = {n for m in observed_models(raw.get('warm_models')) for n in members(m)}
    here.update(n for m in serving or () for n in members(m))
    here.update(n for m in (earned or {}) for n in members(m))
    out['proven'] = sorted(m for m in maybe if m in here or served_here(o, live, m, now))
    return out


def fit_weights(model, row, fit):
    """One model's weights for the verdicts below: fit_inputs' catalog estimate, else the
    candidate row's memoryGB (the local list's scanner estimate), else None."""
    fit = fit if isinstance(fit, dict) else {}
    weights = (fit.get('weights') or {}).get(model)
    if not _number(weights):
        weights = (row or {}).get('memoryGB')
    return weights if _number(weights) and weights > 0 else None


def never_here(model, row, fit):
    """model_fit's "Too big for this Mac…" (too_big_reason, Darkbloom's default reserve) when this
    Mac never has room to load `model` and hasn't proven it loads (fit_inputs' 'proven'), else
    None. A pair never loads when either of its models never does. Never without this Mac's
    memory or the model's size (fit_weights)."""
    from model_combinations import members

    fit = fit if isinstance(fit, dict) else {}
    names = members(model)
    for name in names:
        if name in (fit.get('proven') or ()):
            continue
        weights = fit_weights(name, row if len(names) == 1 else None, fit)
        reason = too_big_reason(name, weights, fit.get('memoryGB'))
        if reason:
            return reason
    return None


def loads_here(model, row, fit):
    """`model`'s weights (fit_weights) when it is known to fit this Mac alone, on an otherwise idle
    Mac with Darkbloom's default reserve (its need within ceiling_gb), else None: the opposite of
    "never", and unknown size or memory is neither."""
    weights = fit_weights(model, row, fit)
    need = load_need_gb(model, weights)
    total = (fit or {}).get('memoryGB') if isinstance(fit, dict) else None
    if need is None or not (_number(total) and total > 0) or need > ceiling_gb(total):
        return None
    return weights
