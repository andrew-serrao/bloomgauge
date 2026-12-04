"""Pay now (1.63): the Manager's Standard rule reads the number the page graphs.

Andrew, Oct 19: "Pay now, over time" is what users follow, so the Manager should decide on it.
The graph (lib/model-pay.ts) prices each model's load per warm Mac through this Mac's pay curve:
the own calibrated curve (pay_calibration, from MIN_OWN_PERIODS steady half-hours), else the
bin of Macs like yours (network_view.class_zones, autopilot_advice.zone_table). This module is
the same estimate in Python, for the two sources the Manager trusts, with one correction the graph
does not make: a model priced from Macs like yours is compared with home on the same footing (home
priced from them too), then scaled by how this Mac's own pay compares with them at home. Own pay and
the class's list-price, idle-counted pay differ in basis (lib/pay-zones.ts header), so a raw
own-versus-class gap would shift every comparison by that difference.

The test (switch_rules.pay_signal): the model's pay now, minus home's, covers the switch's cost over
AMORTIZE_HOURS plus TAU, plus an allowance for how far the estimate is off, a share of home's
pay. That replaces the evidence lane's fixed 1.5x bar here: where home pays little the cost test
asks for more than 1.5x, where it pays well the allowance asks for about 1.4x. Public data, week to
Oct 19 (bloomgauge/manager-rules-163/margin_backtest.py): estimate over realized pay the same hour
ran 0.57x to 1.74x for Gemma and 0.46x to 2.65x for other models (10th to 90th percentile), only
half within 25%. NOISE_SHARE (0.4) is the share until this Mac has history; then it is the share
measured from R3's predicted-versus-earned blocks on this Mac (pay_calibration.margin), for a pair
priced on this Mac's own curves (margin_share). A pair priced from Macs like yours keeps NOISE_SHARE:
the Mac's own error says nothing about that estimate. Pure: nothing here reads or decides anything.

1.63.1 (Andrew, Oct 23): the curve prices a load at the request sizes of the last 30 days, so when
requests shrink for hours (Oct 22 night) every price reads far above what the Mac is paid. compare
scales both prices by pay_calibration.recent_ratio (paid over estimated, last 3 hours, at most 1).
"""

import bisect

import autopilot_advice as advice
import pay_calibration
import wave_check

finite = advice.finite

NOISE_SHARE = pay_calibration.MARGIN_DEFAULT
OWN_MIN_PERIODS = advice.MIN_OWN_PERIODS
MIN_BIN_WINDOWS = advice.MIN_BIN_WINDOWS
# The own-to-class correction for a model priced from Macs like yours: this Mac's own pay at home
# over the class's at the same load, held to what R3 trusts (pay_calibration.bounded).
SCALE_MIN, SCALE_MAX = 0.5, 2.0


def class_table(zones):
    """The class rows of network_view.class_zones (and the static table behind them), or {}."""
    live = advice.read_live_zones(zones)
    return advice.zone_table(live, advice.static_table().get('classes') or {}) if live else {}


def class_pay(table, cell, model, pressure):
    """What Macs of `cell` earned per hour on `model` in the bin that holds `pressure` (list
    prices, idle Macs counted as 0), or None: no class row, no bin with MIN_BIN_WINDOWS windows."""
    if not (isinstance(cell, str) and finite(pressure) and pressure >= 0):
        return None
    usd = ((table.get(cell) or {}).get('models') or {}).get(advice.short_key(model), {}).get('usd')
    if not isinstance(usd, list):
        return None
    edges = advice.edges()
    value = usd[max(0, bisect.bisect_right(edges, pressure) - 1)] if usd else None
    return value if finite(value) else None


def own_pay(cal, model, pressure):
    """This Mac's calibrated curve at `pressure` (R3's factor x the pressure curve), or None until
    the curve has OWN_MIN_PERIODS steady half-hours, as the page's own zones need."""
    c = pay_calibration.curve(cal, model)
    if c is None or not (finite(c.get('periods')) and c['periods'] >= OWN_MIN_PERIODS):
        return None
    return pay_calibration.rate(cal, model, pressure)


def estimate(model, pressure, cal, table, cell):
    """(usd per hour, 'own' | 'class') for `model` at `pressure`, or (None, None)."""
    usd = own_pay(cal, model, pressure)
    if finite(usd):
        return usd, 'own'
    usd = class_pay(table, cell, model, pressure)
    return (usd, 'class') if finite(usd) else (None, None)


def compare(home, p_home, model, p_model, cal, table, cell, bound=False, waves=None, serving=None):
    """_compare's pair, both prices scaled by the calibration's recent ratio (pay_calibration.recent:
    what this Mac was paid over the last hours against what its estimate said) when that is under 1,
    and 'ratio' says so. The same factor on home and on the model, so a quiet market makes the
    Manager hold more (the gap shrinks while the switch's costs do not), never less.

    Small-request waves (1.64, Andrew Oct 24; wave_check): `waves` is wave_check.waves for this
    Mac's class and `serving` the model this Mac serves (home, or the model on a trip). The serving
    model keeps the ratio, never above its own wave factor while it is in one
    (wave_check.serving_scale). The other is scaled by wave_check.other_scale: the ratio as above,
    never above its own wave factor, and, when the serving model is in a wave on this class, its
    own factor instead (1 when it is in none): the shortfall is the serving model's, not this
    Mac's. 'wave' then names the serving model and both scales ('own', 'other'). Without `waves`
    (or `serving`) the pair is as before."""
    pair = _compare(home, p_home, model, p_model, cal, table, cell, bound)
    ratio = pay_calibration.recent_ratio(cal)
    if not pair:
        return pair
    if serving in (home, model) and isinstance(waves, dict):
        other = model if serving == home else home
        own = wave_check.serving_scale(waves, serving, ratio)
        scale = wave_check.other_scale(waves, serving, other, ratio)
        if own == scale == ratio and ratio >= 1.0:
            return pair
        own_key, other_key = ('home', 'model') if serving == home else ('model', 'home')
        pair = {**pair, own_key: pair[own_key] * own, other_key: pair[other_key] * scale}
        if ratio < 1.0:
            pair['ratio'] = ratio
        if wave_check.on(waves, serving) or wave_check.on(waves, other):
            pair['wave'] = {'serving': serving, 'own': round(own, 4), 'other': round(scale, 4)}
        return pair
    if ratio < 1.0:
        pair = {**pair, 'home': pair['home'] * ratio, 'model': pair['model'] * ratio, 'ratio': ratio}
    return pair


def _compare(home, p_home, model, p_model, cal, table, cell, bound=False):
    """{'home', 'model', 'basis'}: both in dollars an hour on one footing, or None when no honest
    pair exists. 'own': both from this Mac's curves. 'class': both from Macs like yours, `model`
    scaled by this Mac's own pay at home over the class's when home has both: a model with no curve
    against a home with one is class-priced and scaled, or not compared.
    Never an own figure against a class figure.
    `bound` (a switch to the model is being weighed, not one it is serving): a model priced from
    its own curve needs Macs like yours to corroborate it, and may not claim more than SCALE_MAX
    times what they earned on it at that load. A curve from a few hours can run well above anything
    seen (Oct 20: GPT-OSS read 8 cents an hour where Macs like this one earn 1.7 to 2.2); with no
    class bin to check it against, no honest pair exists and the Manager acts on nothing. The price
    is left as it is below the bound; 'capped' says when the bound applied. Home is never bounded:
    it is priced on its own earnings, and a bound on it would favor a switch."""
    h_own = own_pay(cal, home, p_home)
    m_own = own_pay(cal, model, p_model)
    if finite(h_own) and finite(m_own):
        pair = {'home': h_own, 'model': m_own, 'basis': 'own'}
        if bound:
            m_class = class_pay(table, cell, model, p_model)
            if not (finite(m_class) and m_class > 0):
                return None
            if m_own > SCALE_MAX * m_class:
                pair['model'], pair['capped'] = SCALE_MAX * m_class, True
        return pair
    h_class = class_pay(table, cell, home, p_home)
    m_class = class_pay(table, cell, model, p_model)
    if not (finite(h_class) and finite(m_class)):
        return None
    if finite(h_own) and h_class > 0:
        scale = min(max(h_own / h_class, SCALE_MIN), SCALE_MAX)
        return {'home': h_own, 'model': m_class * scale, 'basis': 'class'}
    return {'home': h_class, 'model': m_class, 'basis': 'class'}


def margin_share(pair, cal):
    """(share, 'measured' | 'default') of home's pay to allow for this pair's estimate error: the
    share measured on this Mac when the pair is priced on its own curves, else NOISE_SHARE."""
    if (pair or {}).get('basis') == 'own':
        share = pay_calibration.margin_share(cal)
        if finite(share):
            return share, 'measured'
    return NOISE_SHARE, 'default'


def allowance(home_usd, share=NOISE_SHARE):
    """What the estimate may be off by, in dollars an hour: `share` of home's pay."""
    return share * home_usd if finite(home_usd) and finite(share) and home_usd > 0 else 0.0
