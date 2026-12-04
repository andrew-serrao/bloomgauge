"""Darkbloom Autopilot: which downloaded models pay on this Mac (S4; BG-GAP.md §3,
work/autopilot-2026-10-01). Information only.

When a Mac joins Autopilot (provider v0.9.15+), Darkbloom offers every verified downloaded model
in its catalog that fits the Mac: there is no picker, and `darkbloom autopilot models` re-reads
the downloads (SHIPPED.md §1). Its planner values service-seconds, not dollars, and keeps a warm
floor per model (strategy-lab-2026-10-01/AUTOPILOT.md), so it can keep a Mac on a model that never
pays there. Darkbloom 0.9.16 can't limit that list short of deleting a model, and models are never
deleted (Andrew, Oct 1: re-downloading kills spike chasing), so this only says, per model, what
it pays here, in plain facts ("Pays well on this Mac", "Rarely pays on this Mac", "Macs like
yours rarely earn on it", "No data yet"), plus models not on this Mac that pay on Macs like it.

Evidence, in BK Strategy Lab's order (AUTOPILOT.md §2; their answers to BK Main, Oct 1 ~20:20):
1. this Mac's own pay: its calibrated pay curve (pay_calibration R3, collector.pay_curves) once it
   has MIN_OWN_PERIODS steady half-hours, the source the Model demand card shows first;
2. Darkbloom's own advice (DARKBLOOM_ADVICE: MiMo on 256 GB+ Macs, "Darkbloom's advice, Oct 1"),
   isolated so it can give way to the class zones after Strategy Lab's Oct 8 recheck;
3. Macs of its class: the hosted network view's zones, up to 31 days (network_view.class_zones) or BK
   Strategy Lab's Oct 1-Oct 20 table (pay_zone_table.json, the copy of lib/pay-zone-table.ts),
   per class x model whichever has more bins, else a stand-in class (similar_class.py: BK Strategy
   Lab's rule and never-pairs, Oct 2; Qwen3.8 only from M5 to M5), said so in the detail;
4. otherwise "No data yet" (BK Strategy Lab's cautious starting zones are not pay data).
A model "pays" with a Good zone: at least this Mac's usual Gemma $/h from some demand (from at
most EASY_GOOD: "pays well"; from more: "as well as Gemma when demand is high"). These are
lib/pay-zones.ts's zonesFor / zoneTable / referenceTypical, ported line for line so the facts match
the card (test_autopilot_advice and lib/autopilot-advice.test.mjs run the same fixture). Gemma
earns about half while it shares memory with another model (network data, Sep 27-Oct 1; not a
Darkbloom rule): said when Gemma and another model are on the Mac.

Detection is native/autopilot.py's state() (S1a's contract; reads `autopilot` and 0.9.16's
`autopilot_state`, and provider.toml).
"""

import json
import logging
import math
import platform
import re
import threading
import time
from pathlib import Path

import autopilot
import similar_class

log = logging.getLogger('bloom.autopilot_advice')

# -- pay zones (lib/pay-zones.ts) ----------------------------------------------------------

MIN_OWN_PERIODS = 8  # lib/pay-zones.ts MIN_OWN_PERIODS (demand_curves.OWN_RANGE_PERIODS)
MIN_BIN_WINDOWS = 12  # MIN_BIN_WINDOWS
# Days of zones the hosted file carries (lib/pay-zones.ts ZONE_DAYS): the newest 31 since the site's
# Oct 16 change (7 before). The file does not say how many it holds yet, so wording says "up to".
ZONE_DAYS = 31
ZONE_SPAN = 'up to %d days' % ZONE_DAYS
# Network rows use the site's median ten-minute gemma $/h for the class once it stands on this many
# windows (48 hours), else the static table's (lib/pay-zones.ts LIVE_TYPICAL_MIN_WINDOWS).
LIVE_TYPICAL_MIN_WINDOWS = 48 * 6
LIVE_CLASS = re.compile(r'M\d{1,2}( (Pro|Max|Ultra))?\|\d+')
TABLE_FILE = Path(__file__).resolve().parent / 'pay_zone_table.json'
# The short names BK Strategy Lab's table uses (lib/pay-zones.ts SHORT).
SHORT = {
    'gemma-4-26b-qat-4bit': 'gemma',
    'gpt-oss-20b': 'gpt-oss',
    'EigenLabs/Qwen3.8-27B-4bit-mtp': 'qwen3.8',
    'qwen3.5-35b-a3b': 'qwen3.5-35b',
    'Qwen3.5-9B': 'qwen3.5-9b',
    'nvidia-nemotron-3.5-lightning': 'nemotron',
    'qwen3.6-35b-a3b-vl-mtp-mxfp8': 'qwen3.6',
    'ternary-bonsai-2-27b': 'bonsai',
    # The 9B is its own family: 'bonsai' would lend it the 27B's pay rows and live data.
    'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit': 'bonsai-9b',
    'mimo-v2.6-flash-mopd': 'mimo',
    # Own families: 'nemotron' would lend Super the 48 GB Lightning's pay rows. No table row yet.
    'nvidia-nemotron-3.5-super': 'nemotron-super',
    'glm-5.3-flash': 'glm',
    'gemma-4-26b-8bit': 'gemma-8bit',
}
NONE = {
    'kind': 'none', 'fair': None, 'good': None, 'great': None, 'top': None,
    'source': 'none', 'cell': None,
}  # fmt: skip
_table = None
_table_lock = threading.Lock()


def finite(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def short_key(model):
    return SHORT.get(model, model)


def static_table():
    """pay_zone_table.json: {'edges', 'range', 'classes': {class: {'typical', 'models'}}}."""
    global _table
    with _table_lock:
        if _table is None:
            try:
                _table = json.loads(TABLE_FILE.read_text())
            except (OSError, ValueError):
                log.exception('Pay zone table unreadable')
                _table = {'edges': [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2], 'classes': {}}
        return _table


def edges():
    return static_table().get('edges') or [0, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2]


def generic(model, cell):
    """BK Strategy Lab's cautious zones for a class with no row (lib/pay-zones.ts generic)."""
    key = short_key(model)

    def zones(good, great):
        return {'kind': 'zones', 'fair': good / 2, 'good': good, 'great': great, 'top': 1.5,
                'source': 'generic', 'cell': None}  # fmt: skip

    if key == 'gemma':
        return zones(0.25, None)
    if key == 'qwen3.5-35b' or (key == 'qwen3.8' and re.match(r'M5\b', cell or '')):
        return zones(0.5, 1)
    if key == 'qwen3.6':
        return zones(0.5, None)
    if key == 'gpt-oss':
        chip, _, memory = (cell or '').partition('|')
        try:
            gb = float(memory)
        except ValueError:
            gb = math.nan
        if gb <= 32 or chip.endswith(' Pro') or re.fullmatch(r'M[12] Max', chip):
            return zones(0.25, None)
    return dict(NONE)


def class_row(cell, table):
    """(class, exact) for this class's row, else its stand-in among the table's classes
    (similar_class.choose, lib/pay-zones.ts classRow); or None."""
    if not isinstance(cell, str) or not cell:
        return None
    if cell in table:
        return cell, True
    stand = similar_class.choose(cell, list(table))
    return (stand['cell'], False) if stand else None


def table_zones(model, cell, table):
    found = class_row(cell, table)
    ok = found and (found[1] or similar_class.model_ok(model, cell, found[0]))
    row = (table[found[0]].get('models') or {}).get(short_key(model)) if ok else None
    if found and found[1] and not isinstance(row, dict):
        # This class has a row but none for this model: its stand-in's, labelled for the model
        # (lib/pay-zones.ts tableZones).
        stand = similar_class.choose(cell, list(table))
        if stand and similar_class.model_ok(model, cell, stand['cell']):
            other = (table[stand['cell']].get('models') or {}).get(short_key(model))
            if isinstance(other, dict):
                found, row = (stand['cell'], False), other
    if not found or not isinstance(row, dict):
        return generic(model, cell)
    out = {
        'kind': 'steady' if row.get('steady') else 'zones',
        'fair': row.get('fair'),
        'good': row.get('good'),
        'great': row.get('great'),
        'top': row.get('top'),
        'source': 'class' if found[1] else 'similar',
        'cell': found[0],
    }
    if not found[1]:
        out['for'] = cell
    out['from'] = row.get('from') or 'table'
    if finite(row.get('hours')):
        out['hours'] = row['hours']  # the row's hours of data (unsure_low_pay)
    if row.get('method') in METHODS:
        out['method'] = row['method']  # a network row: how its Macs were counted
    if row.get('thin', False) is not False:
        out['thin'] = True  # a row from few windows (none in the Oct 1-Oct 20 table: dropped)
    return out


def read_live_zones(value):
    """network_view.class_zones read as lib/pay-zones.ts readLiveZones does, or None."""
    if not isinstance(value, dict) or not isinstance(value.get('classes'), dict):
        return None
    n = len(edges())
    classes = {}
    for cell, c in value['classes'].items():
        if not isinstance(cell, str) or not LIVE_CLASS.fullmatch(cell):
            continue
        if not isinstance(c, dict) or not isinstance(c.get('models'), dict):
            continue
        models = {}
        for model, bins in c['models'].items():
            if not isinstance(bins, list) or len(bins) != n:
                continue
            models[model] = [
                [b[0], b[1] if finite(b[1]) and b[1] >= 0 else None]
                if isinstance(b, list) and len(b) >= 2 and finite(b[0]) and b[0] >= 0
                else [0, None]
                for b in bins
            ]
        typical = c.get('typical')
        windows = c.get('typicalWindows')
        methods = c.get('methods') if isinstance(c.get('methods'), dict) else {}
        classes[cell] = {
            'typical': typical if finite(typical) and typical > 0 else None,
            'typicalWindows': windows if finite(windows) and windows >= 0 else 0,
            'models': models,
            'methods': {m: v for m, v in methods.items() if m in models and v in METHODS},
        }
    return {'classes': classes}


def usable_bins(bins):
    return [usd if windows >= MIN_BIN_WINDOWS and usd is not None else None for windows, usd in bins]


def bin_count(usd):
    return sum(1 for v in usd or [] if finite(v))


def zone_threshold(usd, typical, k):
    """The lowest bin edge from which the mean pays >= k x typical in every higher bin with data."""
    bins = [(edges()[i], v) for i, v in enumerate(usd) if finite(v)]
    for j in range(len(bins)):
        if all(v >= k * typical for _, v in bins[j:]):
            return bins[j][0]
    return None


def zone_row(usd, typical):
    """A class row from its bin means (lib/pay-zones.ts zoneRow), or None without data."""
    with_data = [(i, v) for i, v in enumerate(usd) if finite(v)]
    if not with_data or not (finite(typical) and typical > 0):
        return None
    last = with_data[-1][0]
    top = edges()[last + 1] if last + 1 < len(edges()) else None
    row = {
        'fair': zone_threshold(usd, typical, 0.5),
        'good': zone_threshold(usd, typical, 1),
        'great': zone_threshold(usd, typical, 2),
        'top': top,
        'usd': [v if finite(v) else None for v in usd],
    }
    if len(with_data) >= 3 and all(0.85 * typical <= v <= 1.25 * typical for _, v in with_data):
        row['steady'] = True
    return row


def zone_table(live, base):
    """The class rows the card uses (lib/pay-zones.ts zoneTable): the static table, with the
    network view's row per class x model where it has at least as many usable bins and is not the
    site's older count (method 'legacy'): earnings figures count only Macs with the model loaded
    (Andrew, Oct 3 and Oct 6), so a 'legacy' network row is never used, not even where the table
    has no row (the model then has no class row here). Network rows
    compare with the static table's gemma_typical_usd_h, or the site's median ten-minute gemma $/h
    once it stands on LIVE_TYPICAL_MIN_WINDOWS; a class with neither is left out."""
    if not live:
        return base
    out = dict(base)
    for cell, c in live['classes'].items():
        fixed = base.get(cell)
        live_typical = (
            c['typical'] if c['typical'] is not None and c['typicalWindows'] >= LIVE_TYPICAL_MIN_WINDOWS else None
        )
        typical = live_typical if live_typical is not None else (fixed or {}).get('typical')
        if typical is None:
            continue
        live_rows, live_methods, live_hours = {}, {}, {}
        for model, bins in c['models'].items():
            usd = usable_bins(bins)
            key = short_key(model)
            if bin_count(usd) > bin_count(live_rows.get(key)):
                live_rows[key] = usd
                live_methods[key] = (c.get('methods') or {}).get(model)
                # lib/pay-zones.ts binHours: windows are 10 minutes
                live_hours[key] = round(sum(w for w, _ in bins) / 6, 1)
        models = {}
        fixed_models = (fixed or {}).get('models') or {}
        for key in list(fixed_models) + [k for k in live_rows if k not in fixed_models]:
            fixed_row = fixed_models.get(key)
            usd = live_rows.get(key)
            n = bin_count(usd)
            legacy = live_methods.get(key) == 'legacy'
            row = (
                zone_row(usd, typical)
                if usd
                and n > 0
                and n >= (bin_count(fixed_row.get('usd')) if fixed_row else 0)
                and not legacy
                else None
            )
            if row:
                models[key] = {**row, 'from': 'network', 'hours': live_hours.get(key, 0)}
                if live_methods.get(key) in METHODS:
                    models[key]['method'] = live_methods[key]
            elif fixed_row:
                models[key] = {**fixed_row, 'from': 'table'}
        out[cell] = {
            'typical': typical,
            'typicalFrom': 'table' if live_typical is None else 'network',
            'models': models,
        }
    return out


def curve_pressure_for(curve, curves, usd, top):
    """The lowest pressure at which the curve pays `usd`, or None within `top`."""
    if not (curve['level'] > 0) or not (usd > 0):
        return None
    if curve['exponent'] <= 0:
        return 0 if curve['level'] >= usd else None
    p = (usd / curve['level']) ** (1 / curve['exponent']) - curves['floor']
    if p <= 0:
        return 0
    return p if p <= min(top, curves['saturation']) else None


def own_zones(curve, curves, typical):
    """Zones from this Mac's own calibrated curve, or None with too little history."""
    if not isinstance(curve, dict) or not isinstance(curves, dict):
        return None
    if not finite(typical) or typical <= 0:
        return None
    if not finite(curve.get('periods')) or curve['periods'] < MIN_OWN_PERIODS:
        return None
    if not finite(curve.get('level')) or not finite(curve.get('exponent')):
        return None
    top = curve['maxPressure'] if finite(curve.get('maxPressure')) else curves['saturation']
    at = lambda k: curve_pressure_for(curve, curves, k * typical, top)  # noqa: E731
    return {'kind': 'zones', 'fair': at(0.5), 'good': at(1), 'great': at(2), 'top': top,
            'source': 'own', 'cell': None}  # fmt: skip


def read_curves(value):
    """collector.pay_curves as lib/pay-zones.ts readZonesView keeps it, or None."""
    if not isinstance(value, dict) or not isinstance(value.get('models'), dict):
        return None
    if not finite(value.get('saturation')) or not finite(value.get('floor')):
        return None
    models = {}
    for m, r in value['models'].items():
        if (
            isinstance(r, dict)
            and finite(r.get('level'))
            and r['level'] >= 0
            and finite(r.get('exponent'))
            and finite(r.get('periods'))
        ):
            models[m] = {
                'level': r['level'],
                'exponent': r['exponent'],
                'hours': r['hours'] if finite(r.get('hours')) else 0,
                'periods': r['periods'],
                'maxPressure': r['maxPressure'] if finite(r.get('maxPressure')) else None,
            }
            if r.get('thin', False) is not False:
                models[m]['thin'] = True  # conservative: anything but a clean false is thin
    return {'saturation': value['saturation'], 'floor': value['floor'], 'models': models}


def reference_typical(reference, cell, table):
    """(usd per hour, basis) the zones compare with: this Mac's recent gemma pay, else its
    class's typical gemma (lib/pay-zones.ts referenceTypical)."""
    usd = reference.get('usdPerHour') if isinstance(reference, dict) else None
    if finite(usd) and usd > 0:
        return usd, 'own'
    found = class_row(cell, table)
    if found and finite(table[found[0]].get('typical')):
        return table[found[0]]['typical'], 'class'
    return None, None


# Hours of data a zone row needs before a model reads as low pay (lib/pay-zones.ts THIN_HOURS;
# Andrew, Oct 13: Qwen 3.6 35B read "Low pay" on 1-2 Macs' data while it earned well on his Mac).
THIN_HOURS = 30


def unsure_low_pay(zones, curve, curves, typical):
    """lib/pay-zones.ts unsureLowPay: zones that never reach Fair are marked 'unsure' when that
    isn't evidence of low pay: this Mac's own curve pays at least Fair (half Gemma's typical) at
    the highest load it ran at ('own'), or the zones stand on under THIN_HOURS of data ('thin').
    Model demand then says "Not enough data", and so does the advice (judge)."""
    if zones.get('kind') != 'zones' or zones.get('fair') is not None or zones.get('good') is not None:
        return zones
    if (
        isinstance(curve, dict)
        and isinstance(curves, dict)
        and finite(curve.get('periods'))
        and curve['periods'] > 0
        and finite(curve.get('level'))
        and finite(typical)
        and typical > 0
    ):
        top = curve['maxPressure'] if finite(curve.get('maxPressure')) else curves['saturation']
        pay = curve['level'] * (min(max(0, top), curves['saturation']) + curves['floor']) ** curve[
            'exponent'
        ]
        if pay >= 0.5 * typical:
            return {**zones, 'unsure': 'own'}
    hours = (curve or {}).get('hours') if zones.get('source') == 'own' else zones.get('hours')
    if finite(hours) and hours < THIN_HOURS:
        return {**zones, 'unsure': 'thin'}
    return zones


def zones_for(model, curves, typical, cell, table):
    curve = (curves or {}).get('models', {}).get(model)
    zones = own_zones(curve, curves, typical) or table_zones(model, cell, table)
    return unsure_low_pay(zones, curve, curves, typical)


def pressure_text(p):
    """0.4257 -> '0.43', 0.5 -> '0.5', 1.84 -> '1.8' (lib/pay-zones.ts pressureText)."""
    if p >= 1:
        text = '%.1f' % p
        return text[:-2] if text.endswith('.0') else text
    text = ('%.2f' % p).rstrip('0').rstrip('.')
    return text or '0'


# -- detection (native/autopilot.py, S1a's contract) ---------------------------------------


def detect(raw, home=None, options=(), now=None):
    """Who owns this Mac's models (autopilot.state: daemon-state's `autopilot_state` or
    `autopilot`, and provider.toml)."""
    return autopilot.state(raw, home, options, now=now)


# -- the facts (pure) -------------------------------------------------------------------------

# Darkbloom's own advice, kept apart from the pay evidence (BK Strategy Lab, Oct 1): it applies
# when this Mac has no pay curve of its own for the model, before the class zones. Strategy Lab
# rechecks MiMo on Oct 8; deleting the entry lets the class zones decide.
DARKBLOOM_ADVICE = {
    'mimo': {
        'minGB': 256,
        'fact': 'Darkbloom’s advice, Oct 1: 256 GB Macs do best on MiMo for now.',
    },
}
# A Good zone from at most this demand is "pays well" (Gemma's own Good zone starts at 0.25 on
# every class, PAY-ZONES.md); from more, it pays as well as Gemma only when demand is high.
EASY_GOOD = 0.25
# Darkbloom 0.9.17 (BK Main, Oct 1): while Autopilot is testing (shadow), the Mac serves only its
# normal startup selection; every downloaded model is only Autopilot's planning inventory.
LIMIT_NOTE = (
    'While Autopilot is testing, your Mac serves only the models you chose. When Darkbloom turns '
    'Autopilot on, it can choose from any model you’ve downloaded; these are the ones that pay on this Mac.'
)
SHARING_NOTE = (
    'Gemma earned about half as much while it shared memory with another model (network data, '
    'Sep 27–Oct 1; not a Darkbloom rule). Any two models together earned about two thirds as much '
    'as one (public data, week to Oct 20). Autopilot can load a second model next to it.'
)
# Row order: the home model, models that pay, no data yet, models that rarely pay; then models
# not on this Mac that pay on Macs like it, then models Autopilot doesn't offer.
VERDICT_ORDER = {'home': 0, 'pays': 1, 'unknown': 2, 'rarely': 3, 'download': 4, 'not-offered': 5}
NOT_ENOUGH = 'Not enough data yet'
# Models not on this Mac are named only on real evidence (BK Main from BK Strategy Lab, Oct 8,
# after a one-bin Qwen3.5-9B row of 26 windows read "pays well" on M5 Pro 48 GB, and M4 Pro 48
# GB's $0.013/h gemma made almost anything clear "Gemma's usual rate"): never from thin evidence,
# and only when Macs of this class reach the model's good zone in >= DOWNLOAD_MIN_REACH of the
# network view's zone windows (ZONE_SPAN), or the model's $/h at its typical demand there (the bin
# holding the median window) beats Gemma's typical. Without those windows on this Mac (no network
# view, or no row for the model): never on a class whose typical gemma is under
# DOWNLOAD_MIN_CLASS_TYPICAL. Darkbloom's own advice (DARKBLOOM_ADVICE) is not pay data: kept.
DOWNLOAD_MIN_REACH = 0.25
DOWNLOAD_MIN_CLASS_TYPICAL = 0.02
ZONE_KEYS = ('kind', 'fair', 'good', 'great', 'top', 'source', 'cell', 'for', 'from', 'method')
# How a network row's Macs were counted (network_view.METHODS); 'legacy' rows also counted Macs
# that offered the model without it loaded (as $0), so the detail says so.
METHODS = ('loaded', 'legacy')
LEGACY_NOTE = ', including Macs without the model loaded'


def _cell_name(cell):
    chip, _, memory = (cell or '').partition('|')
    if memory == 'all':
        return '%s, any memory' % chip
    return '%s %s GB' % (chip, memory) if memory else chip


def _period(zones):
    """When class zones are from; a network row still counted the earlier way (zones_method
    'legacy', Oct 3) says its Macs include ones without the model loaded. The static table counts
    only Macs with it loaded."""
    if zones.get('from') != 'network':
        return static_table().get('range', 'Oct 1–Oct 20')
    return ZONE_SPAN + (LEGACY_NOTE if zones.get('method') == 'legacy' else '')


def _whose(zones):
    """When (and, for a stand-in class, whose) class zones are from, for the detail: the fact
    already says "Macs like yours"."""
    if zones['source'] == 'class':
        return _period(zones)
    if zones.get('for'):
        return 'Estimated from %s Macs (no public data yet for %s Macs on this model); %s' % (
            similar_class.cell_name(zones['cell']),
            similar_class.cell_name(zones['for']),
            _period(zones),
        )
    return 'similar Macs (%s), %s' % (_cell_name(zones['cell']), _period(zones))


def darkbloom_advice(model, memory_gb):
    """Darkbloom's own advice for this model on a Mac this size (DARKBLOOM_ADVICE), or None."""
    entry = DARKBLOOM_ADVICE.get(short_key(model))
    if entry and finite(memory_gb) and memory_gb >= entry['minGB']:
        return entry['fact']
    return None


def thin(zones, curve):
    """Whether the evidence behind the zones is thin: this Mac's own curve, or a class row, flagged
    so (a flag that isn't a clean false counts)."""
    if zones.get('source') == 'own':
        return isinstance(curve, dict) and curve.get('thin', False) is not False
    return zones.get('thin', False) is not False


def live_bins(live, cell, model):
    """The network view's zones for `model` on `cell`: [[windows, $/h] x bins] (the one
    with the most windows among ids sharing the short name; never a 'legacy' row, which counted
    Macs without the model loaded), or None without any windows."""
    c = ((live or {}).get('classes') or {}).get(cell) if isinstance(cell, str) else None
    if not c:
        return None
    best = None
    for m, bins in c['models'].items():
        if short_key(m) != short_key(model) or (c.get('methods') or {}).get(m) == 'legacy':
            continue
        if sum(w for w, _ in bins) > (sum(w for w, _ in best) if best else 0):
            best = bins
    return best


def reach(bins, good):
    """Share of the windows at or above the good zone's lowest demand (0 without a good zone)."""
    total = sum(w for w, _ in bins)
    if good is None or total <= 0:
        return 0.0
    return sum(w for (w, _), edge in zip(bins, edges()) if edge >= good - 1e-9) / total


def typical_pay(bins):
    """$/h in the bin holding the median window (the model's typical demand), or None when that
    bin has under MIN_BIN_WINDOWS windows or no figure."""
    total = sum(w for w, _ in bins)
    seen = 0
    for w, usd in bins:
        seen += w
        if total > 0 and seen >= total / 2:
            return usd if w >= MIN_BIN_WINDOWS and finite(usd) else None
    return None


def download_held(model, zones, curve, live, cell, table, typical):
    """Why a model that pays on this evidence still isn't named for download, or None:
    'thin', 'reach' (the zone windows say its good zone is rare and its typical demand
    pays under Gemma's typical) or 'low-class' (no such windows here, and this class's typical
    gemma, or the stand-in class's the zones are from, is under DOWNLOAD_MIN_CLASS_TYPICAL)."""
    if thin(zones, curve):
        return 'thin'
    bins = live_bins(live, cell, model)
    if bins is None and zones.get('cell') and zones['cell'] != cell:
        bins = live_bins(live, zones['cell'], model)  # a stand-in class: its windows
    if bins is not None:
        usd = typical_pay(bins)
        if reach(bins, zones.get('good')) >= DOWNLOAD_MIN_REACH:
            return None
        if finite(usd) and finite(typical) and usd > typical:
            return None
        return 'reach'
    found = class_row(cell, table)
    # This class's row, and the stand-in's whose bins the zones are from: either under the floor.
    for c in {found[0] if found else None, zones.get('cell')} - {None}:
        class_typical = (table.get(c) or {}).get('typical')
        if finite(class_typical) and class_typical < DOWNLOAD_MIN_CLASS_TYPICAL:
            return 'low-class'
    return None


def judge(model, zones, curve, memory_gb):
    """(verdict, evidence, fact, detail) for a model, in BK Strategy Lab's order: this Mac's own
    pay, then Darkbloom's own advice, then the class zone (static table or live zones), then
    neutral. verdict: pays, rarely or unknown. fact: one plain sentence; detail: the numbers and
    whose pay they are, or None."""
    source = zones['source']
    good, fair = zones['good'], zones['fair']
    if thin(zones, curve) or zones.get('unsure'):
        # Few windows or hours behind it (BK Strategy Lab, Oct 8), or low pay that isn't evidence
        # of it (unsure_low_pay, as Model demand reads it): no verdict either way.
        return 'unknown', source, NOT_ENOUGH, None
    if source == 'own':
        hours = curve.get('hours') if isinstance(curve, dict) else None
        span = '%s h' % round(hours) if finite(hours) else 'its own pay'
        if good is not None:
            fact = 'Pays well on this Mac' if good <= EASY_GOOD else 'Pays as well as Gemma on this Mac when demand is high'
            return 'pays', 'own', fact, 'Gemma’s usual rate from %s requests per warm Mac; this Mac’s own pay, %s' % (
                pressure_text(good),
                span,
            )
        if fair is not None:
            return 'rarely', 'own', 'Rarely pays on this Mac', (
                '%s never reached Gemma’s rate; half of it from %s requests per warm Mac' % (span, pressure_text(fair))
            )
        return 'rarely', 'own', 'Rarely pays on this Mac', '%s, low pay at any demand' % span
    advice = darkbloom_advice(model, memory_gb)
    if advice:
        return 'pays', 'darkbloom', advice, None
    if source in ('class', 'similar'):
        whose = _whose(zones)
        # A stand-in class (no public data yet for this Mac's): "most like", never "like yours".
        who = 'Macs most like yours' if zones.get('for') else 'Macs like yours'
        if zones['kind'] == 'steady':
            return 'pays', source, 'Pays well on %s at any demand' % who, whose
        if good is not None:
            fact = (
                'Pays well on %s' % who
                if good <= EASY_GOOD
                else 'Pays as well as Gemma on %s when demand is high' % who
            )
            return 'pays', source, fact, 'Gemma’s usual rate from %s requests per warm Mac; %s' % (pressure_text(good), whose)
        if fair is not None:
            return 'rarely', source, 'Never paid as well as Gemma on %s' % who, (
                'half of Gemma’s rate from %s requests per warm Mac; %s' % (pressure_text(fair), whose)
            )
        return 'rarely', source, '%s rarely earn on it' % who, whose
    # Cautious starting zones are not pay data: neutral, as with none.
    return 'unknown', 'generic' if source == 'generic' else 'none', 'No data yet', None


def advise(ctx):
    """The facts from this Mac's data (pure). ctx: cell, chip, memoryGB, catalog [rows], local
    [`models list` rows], payCurves (collector.pay_curves), reference (collector.gemma_reference),
    classZones (network_view.class_zones), homes [the saved/pinned model, the Manager's home],
    state (detect()), table (optional, the static table's classes)."""
    from darkbloom_setup import fits, fits_here

    cell = ctx.get('cell') if isinstance(ctx.get('cell'), str) else None
    memory_gb = ctx.get('memoryGB')
    chip = ctx.get('chip')
    st = ctx.get('state') if isinstance(ctx.get('state'), dict) else {}
    base = ctx.get('table')
    if not isinstance(base, dict):
        base = static_table().get('classes') or {}
    live = read_live_zones(ctx.get('classZones'))
    table = zone_table(live, base)
    curves = read_curves(ctx.get('payCurves'))
    typical, basis = reference_typical(ctx.get('reference'), cell, table)
    catalog = {
        r['id']: r
        for r in ctx.get('catalog') or []
        if isinstance(r, dict) and isinstance(r.get('id'), str)
    }
    local = {}
    for r in ctx.get('local') or []:
        if isinstance(r, dict) and isinstance(r.get('id'), str) and finite(r.get('size_bytes')) and r['size_bytes'] > 0:
            local[r['id']] = r
    homes = [m for m in ctx.get('homes') or [] if isinstance(m, str) and m]
    if not catalog:
        local = {}  # before the first catalog read nothing can be said
    sized = finite(memory_gb) and memory_gb > 0  # before the hardware read: no fit test, no downloads
    enrolled = bool(st.get('enrolled'))
    pay = (curves or {}).get('models', {})

    def name(model):
        row = catalog.get(model) or {}
        label = row.get('display_name') or row.get('name')
        return label if isinstance(label, str) and label.strip() else model

    rows = []
    for model, disk in local.items():
        c = catalog.get(model)
        row = {'model': model, 'name': name(model), 'downloaded': True,
               'sizeGB': round(disk['size_bytes'] / 1e9, 1), 'zones': None}  # fmt: skip
        why = None
        if c is None:
            why = 'not in Darkbloom’s catalog'
        elif c.get('active') is False or c.get('status') not in ('active', 'beta'):
            why = 'Darkbloom no longer serves it'
        elif sized and fits(c, memory_gb, chip, downloaded=True) is not None:
            why = 'too big for this Mac'
        if why:
            row.update(verdict='not-offered', evidence='catalog', fact='Autopilot doesn’t offer it', detail=why)
            rows.append(row)
            continue
        zones = zones_for(model, curves, typical, cell, table)
        row['zones'] = {k: zones.get(k) for k in ZONE_KEYS}
        if model in homes:
            row.update(verdict='home', evidence='home', fact='The Manager’s model',
                       detail='pinned, so Autopilot won’t unload it' if enrolled else None)  # fmt: skip
        else:
            verdict, evidence, fact, detail = judge(model, zones, pay.get(model), memory_gb)
            row.update(verdict=verdict, evidence=evidence, fact=fact, detail=detail)
        rows.append(row)
    for model, c in catalog.items() if sized and local else ():
        if model in local or c.get('active') is False or c.get('status') not in ('active', 'beta'):
            continue
        if fits_here(c, memory_gb, chip, downloaded=False) is not None:
            continue  # never suggest downloading a model this Mac can't load
        zones = zones_for(model, curves, typical, cell, table)
        verdict, evidence, fact, detail = judge(model, zones, pay.get(model), memory_gb)
        if verdict != 'pays':
            continue  # only models that pay on Macs like this one are worth naming
        if evidence != 'darkbloom' and download_held(model, zones, pay.get(model), live, cell, table, typical):
            continue  # thin or rare: not named (DOWNLOAD_MIN_REACH)
        size = c.get('size_gb')
        rows.append({
            'model': model, 'name': name(model), 'downloaded': False,
            'sizeGB': round(size, 1) if finite(size) else None,
            'zones': {k: zones.get(k) for k in ZONE_KEYS},
            'verdict': 'download', 'evidence': evidence, 'fact': fact, 'detail': detail,
        })  # fmt: skip
    rows.sort(key=lambda r: (VERDICT_ORDER[r['verdict']], r['name'].lower()))
    offered = [r['model'] for r in rows if r['downloaded'] and r['verdict'] != 'not-offered']
    sharing = any(short_key(m) == 'gemma' for m in offered) and len(offered) > 1
    return {
        'cell': cell,
        'typical': {'usdPerHour': typical, 'basis': basis},
        'homes': homes,
        'rows': rows,
        # Every model `darkbloom autopilot models` would offer now: Autopilot can choose any.
        'offered': sorted(offered),
        'sharingNote': SHARING_NOTE if sharing else None,
        'limitNote': LIMIT_NOTE,
    }


# -- the view ---------------------------------------------------------------------------------


def macos_major(text):
    found = re.match(r'\s*(\d+)', text or '')
    return int(found.group(1)) if found else None


class AutopilotAdvice:
    """GET /api/autopilot/advice: information only (Andrew, Oct 1: never delete models; Darkbloom
    0.9.16 has no other way to limit Autopilot's list). `context()` returns advise()'s ctx plus
    'raw' (daemon-state), 'home', 'options' (launch options) and 'macOS'."""

    def __init__(self, context, clock=time.time):
        self.context = context
        self.clock = clock

    def view(self):
        now = self.clock()
        ctx = self.context() or {}
        st = detect(ctx.get('raw'), ctx.get('home'), ctx.get('options') or (), now)
        advice = advise({**ctx, 'state': st})
        enrolled = bool(st.get('enrolled'))
        major = macos_major(ctx.get('macOS'))
        return {
            'at': now,
            'enrolled': enrolled,
            'phase': st.get('phase'),
            # Not in Autopilot yet: the same facts, compact, for macOS 27 Macs ("If you join").
            'preview': not enrolled,
            'eligible': enrolled or (major is not None and major >= 27),
            'macOS': ctx.get('macOS'),
            'version': st.get('version'),
            **advice,
        }


def mac_os():
    return platform.mac_ver()[0] or None
