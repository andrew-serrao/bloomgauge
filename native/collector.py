#!/usr/bin/env python3
"""Loopback dashboard with owner-authenticated manual model control and opt-in experiments."""

from pulse_history import model_history as pulse_model_history
import argparse, collections, copy, gzip, hmac, http.cookies, json, math, os, pathlib, re, signal, subprocess, threading, time
import urllib.error, urllib.request
from datetime import datetime
import gc
import logging
import sys
import bloom_log
import retention
import single_instance

log = logging.getLogger('bloom.collector')
# The browser closed the connection mid-answer (a phone locked or switched apps).
CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)
# Failed reads, one line a minute per endpoint, and closed connections, one a minute.
request_notes = bloom_log.Throttle()


def left_out(error, name, what):
    """An optional Guardian module (private until released) failed to import: quietly when this
    build doesn't have it (the public tree), else logged with the error as soon as logging is
    set up (bloom_log.left_out). Either way the collector starts without it."""
    bloom_log.left_out(error, name, log, '%s: %s could not load' % (what, name))


import http.server
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlsplit, unquote, parse_qs
from history import History, epoch as credit_epoch
import earning_kinds
from network import Network
from network_evidence import NetworkEvidence
import network_board
from ceiling_check import CeilingCheck
import network_cells10m
import spot_price
import network_view
import shared_pay
import unpaid_builds
import live_group
import expected_source
import expected_pay
import autopilot_advice

try:  # Guardian fit advice (private until released): the public build runs without it.
    import guardian_fit
except Exception as error:  # present but broken: the app runs without fit advice
    left_out(error, 'guardian_fit', 'Fit advice is off')
    guardian_fit = None

from model_builds import ModelBuildWatch
from model_catalog_watch import ModelCatalogWatch, optimizer_sources
from network_health import NetworkHealth
from serving_health import ServingHealth
from opportunity_lab import OpportunityLab
from public_leaderboard import PublicLeaderboard
from predictive_lab import PredictiveLab
from earnings_forecast_journal import ForecastJournal
from demand_curve_journal import CurveJournal
import demand_curves
import demand_fallback
import pay_calibration
import wave_check
from pay_levels import PayLevels
from model_combinations import members, selection_key
from energy import Energy
from setup import Setup
import bloom_events
import activity_log
import darkbloom_setup
import darkbloom_card
import nudge_key
import agent_access
import model_slots
import sandbox_control
import switch_rules
import update_remote
import app_restart
from setup_manager import SetupManager, running_with_model
from setup_counts import SetupCounts
import copied_identities
import activity_sharing
import feature_counts
import installation
from installation import installation_id, personal_edition
from bulk_macs import ACTIONS as BULK_ACTIONS
from bulk_macs import BODY_MAX as BULK_BODY_MAX
from bulk_macs import BulkError, BulkMacs
from machines import LIMIT as MACS_LIMIT
from machines import PAGE as MACS_PAGE
from machines import Machines, local_summary
from concurrency_history import ConcurrencyHistory
from ttft_history import TtftHistory
from disk_writes import DiskWrites
from activity_hours import ActivityHours
from autopilot_view import AutopilotView
from remote import Remote
from forecast import forecast, hour_start
from optimizer import Optimizer, chip_temperatures, hardware_current, mac_host
from model_demand import model_demand
from model_insights import ModelInsights, InsightsUnavailable
from network_contributions import NetworkContributions, ContributionsUnavailable
import network_model_requests
import network_supply_demand
import network_volume
from reputation import Reputation
from model_projection import ModelProjection
from provider_sessions import ProviderSessions
from provider_reporting import (
    ProviderReporting,
    observed_models,
    offered_not_downloaded,
    preloading,
    state_fresh,
)
from live_earnings import EarningsPulse, LocalClock, POLL_SECONDS, CACHE_SECONDS, credit_rows, hour_normals, retry_delay
from earnings_gaps import GapLumps
from traffic_pulse import TrafficPulse
import serving_now
from serving_now import ServingNow
from pulse_demand import PulseDemand
from web_push import WebPush
from notify_settings import NotificationSettings
from alerts import Alerts
from no_model_watch import NoModelWatch
from usage_integration import UsageIntegration
from feature_discovery import FeatureDiscovery
from whats_changed import WhatsChanged
from star_prompt import StarPrompt
from earn_more_card import EarnMoreCard
from add_another_mac import AddAnotherMac, qr_png as add_another_mac_qr
from optimizer_store import device_id
from update_guard import NativeUpdateState, UpdateBlocked

try:  # Guardian's release guard (private until released): the public build runs without it.
    import guardian_release_guard
except Exception as error:  # present but broken: the app runs without the update check
    left_out(error, 'guardian_release_guard', 'The update check is off')
    guardian_release_guard = None
from support_reports import (
    SupportReports,
    SupportError,
    loads as support_loads,
    MAX_BYTES as SUPPORT_MAX_BYTES,
)
from user_contact import UserContact
from pay_sharing import PaySharing, SharingError
import reliability_counts
import browser_view

try:  # Guardian's restart budget (private for now): one limit for every provider command
    import guardian_budget
except Exception as error:  # the public build: provider commands go ahead as they always have
    left_out(error, 'guardian_budget', 'The restart budget is off')
    guardian_budget = None
try:  # Guardian (private until released): the public build runs without it.
    import guardian_verdict
except Exception as error:  # present but broken: the app runs without Darkbloom's verdict
    left_out(error, 'guardian_verdict', 'Guardian health is off')
    guardian_verdict = None
try:
    # Power and sleep alerts: an optional module that not every build has.
    from guardian_power import GuardianPower
except Exception as error:  # present but broken: the app runs without power alerts
    left_out(error, 'guardian_power', 'Power alerts are off')
    GuardianPower = None
try:  # Guardian's outside alarm (private until released): the public build runs without it.
    import guardian_heartbeat
except Exception as error:  # present but broken: the app runs without offline notices
    left_out(error, 'guardian_heartbeat', 'Offline notices are off')
    guardian_heartbeat = None
import menubar_glance  # after Guardian: it reads the verdict's idle threshold when there is one
import menubar_panel

ROOT = pathlib.Path(__file__).resolve().parent
APPLE_EPOCH = 978307200
GIB = 1073741824

try:  # Guardian G8 (private until released): the public build runs without it.
    import guardian_report
except Exception as error:  # present but broken: the app runs without Why not earning?
    left_out(error, 'guardian_report', 'The reliability report is off')
    guardian_report = None
try:  # Guardian G11 shadow loop (private; logs what it would do, never acts)
    import guardian_shadow
except Exception as error:  # present but broken: the app runs without it
    left_out(error, 'guardian_shadow', 'The shadow loop is off')
    guardian_shadow = None
try:  # Autopilot earnings: the floor estimate and the Manager comparison (private for now)
    import autopilot_compare
except Exception as error:  # present but broken: the app runs without them
    left_out(error, 'autopilot_compare', 'Autopilot earnings are off')
    autopilot_compare = None


# Darkbloom Autopilot refusals from the command guard (autopilot.AutopilotOwns,
# DarkbloomCantTakeCommands): nothing was sent, and the page offers a choice.
AUTOPILOT_CODES = ('autopilot', 'darkbloom-0.9.15')


def autopilot_payload(error):
    """`error.payload()` when the refusal has one with an Autopilot code (autopilot.py's
    AutopilotOwns / DarkbloomCantTakeCommands: {code, phase, choices, error} or {code, version,
    error}); else None."""
    payload = getattr(error, 'payload', None)
    if not callable(payload):
        return None
    try:
        body = payload()
    except Exception:
        return None
    if not isinstance(body, dict) or body.get('code') not in AUTOPILOT_CODES:
        return None
    return {**body, 'error': body.get('error') or str(error)}


def autopilot_refusal(error):
    """The 409 body for an Autopilot refusal: its payload() when it has one, else {error, code}
    plus phase and choices ('disable', 'keep') while enrolled."""
    body = autopilot_payload(error)
    if body is not None:
        return body
    code = getattr(error, 'code', None)
    body = {'error': str(error), 'code': code}
    if code == 'autopilot':
        phase, choices = getattr(error, 'phase', None), getattr(error, 'choices', None)
        body['phase'] = phase if isinstance(phase, str) else None
        body['choices'] = (
            [c for c in choices if c in ('disable', 'keep')]
            if isinstance(choices, (list, tuple))
            else ['disable', 'keep']
        )
    return body


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# How often a wait for earnings looks at the login file (its existence and identity only).
LOGIN_WATCH_SECONDS = 5
# A missing login is a local check with no network request: never back off past a minute.
MISSING_LOGIN_MAX_SECONDS = 60


def login_signature(path):
    """The login file's identity, to notice a new sign-in: inode, size and modification
    time, or None when it doesn't exist. Never its contents."""
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_ino, info.st_size, info.st_mtime_ns)


def read_json(path):
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('Source file exceeds the read limit')
    return json.loads(path.read_text())


def counter_rate(previous, current, now):
    """Use the source write time, and break the line across resets/stale samples."""
    if not previous or now - current['at'] > 15 or now - previous['at'] > 20:
        return None
    elapsed = current['at'] - previous['at']
    if current['session'] != previous['session'] or not 0 < elapsed <= 20:
        return None
    delta = current['tokens'] - previous['tokens']
    return delta / elapsed if delta >= 0 else None


RUN_KEYS = (
    'at',
    'mode',
    'status',
    'detail',
    'selected',
    'controlVersion',
    'canManage',
    'busy',
    'currentModel',
    'currentModels',
    'originalModel',
    'requestedModel',
    'requestedKind',
    'controlError',
    'discoveryError',
    'nextSwitchAt',
    'warmup',
    'reporting',
    'lastSwitchResult',
    'paidBuilds',
)


def mac_working(traffic):
    """This Mac completed requests in the last 5 minutes (traffic_pulse windows), or None when
    its counters can't tell: the network banner's "your Mac is still getting work"."""
    try:
        if traffic.get('status') != 'live':
            return None
        rate = traffic['windows']['300']['requestsPerMinute']
    except (AttributeError, KeyError, TypeError):
        return None
    return rate > 0 if isinstance(rate, (int, float)) else None


VERDICT_KEYS = ('strategy', 'active', 'pinned', 'home', 'recommended', 'following')


def run_view(data):
    """The Pulse card's run chip reads a few live fields every 15 s; the full
    optimizer response is ~300 KB of per-model evidence and history."""
    out = {k: data[k] for k in RUN_KEYS if k in data}
    out.update(models=[], events=[])
    auto = data.get('demandAuto')
    if isinstance(auto, dict):
        out['demandAuto'] = {
            **({'enabled': auto['enabled']} if 'enabled' in auto else {}),
            'runs': [],
        }
        # The Overview's verdict line (components/dashboard/verdict-line.tsx) reads the Manager's
        # mode and the advisor's call (recommended.advice), not its evidence, ledger or graded calls.
        manager = auto.get('manager')
        kept = {k: manager[k] for k in VERDICT_KEYS if k in manager} if isinstance(manager, dict) else {}
        if isinstance(kept.get('recommended'), dict):
            kept['recommended'] = {k: v for k, v in kept['recommended'].items() if k != 'calls'}
        if kept:
            out['demandAuto']['manager'] = kept
    return out


def pay_curves(cal):
    """This Mac's calibrated pay curves for the Model demand card's pay zones
    (lib/pay-zones.ts): pay_calibration's rate() per model, R3's factor x demand_curves' pressure
    curve, the $ estimate the Manager's lanes read. 'level' already carries the factor, so the
    predicted steady $/warm-hour at pressure p is level * (min(p, saturation) + floor) ** exponent.
    minPressure / maxPressure: the pressures the curve was fitted on; zones never extrapolate past
    the top one. {'saturation', 'floor', 'models': {}} without a usable calibration.
    'recent' (1.63.1): {'ratio', 'ring', 'hours'}, what this Mac was paid over the last 3 hours
    against what these curves said (pay_calibration.recent; ratio at most 1, ring up to 1.5), or
    None: the Overview scales the estimates that mean "now" by ring (lib/pay-zones.ts
    scaleEstimate)."""
    out = {
        'saturation': demand_curves.SATURATION,
        'floor': demand_curves.PRESSURE_FLOOR,
        'models': {},
        'recent': None,
    }
    if not isinstance(cal, dict):
        return out
    recent = cal.get('recent') if cal.get('status') == 'ok' else None
    if isinstance(recent, dict) and finite(recent.get('ratio')):
        out['recent'] = {
            'ratio': round(pay_calibration.recent_ratio(cal), 4),
            'ring': round(pay_calibration.ring_ratio(cal), 4),
            'hours': round(recent.get('hours') or 0.0, 2),
        }
    for model in sorted(cal.get('curves') or {}):
        c = pay_calibration.curve(cal, model)
        if c is None:
            continue
        k = pay_calibration.factor(cal, model)
        span = [
            round(max(0.0, math.exp(c[x]) - demand_curves.PRESSURE_FLOOR), 4)
            if finite(c.get(x))
            else None
            for x in ('xmin', 'xmax')
        ]
        out['models'][model] = {
            'level': round(k * c['level'], 6),
            'exponent': round(c['exponent'], 4),
            'factor': round(k, 4),
            'hours': round(c['hours'], 2) if finite(c.get('hours')) else 0.0,
            'periods': c['periods'] if isinstance(c.get('periods'), int) else 0,
            'minPressure': span[0],
            'maxPressure': span[1],
        }
    return out


def waves_view(waves, serving):
    """The Overview's part of wave_check.waves (small-request waves on this Mac's class), riding
    on payCurves as 'waves': {'serving' (the model this Mac serves), 'servingOn' (it is in a wave),
    'models': {model: factor} (only models in one)}, or None when nothing is known. The card
    prices a model it is not serving by its own factor while the serving model is in a wave
    (lib/pay-zones.ts scaleEstimate), as the Manager's Standard test does (pay_now.compare)."""
    models = (waves or {}).get('models') if isinstance(waves, dict) else None
    if not isinstance(models, dict):
        return None
    return {
        'serving': serving if isinstance(serving, str) else None,
        'servingOn': wave_check.on(waves, serving),
        'models': {m: wave_check.factor(waves, m) for m in sorted(models) if wave_check.on(waves, m)},
    }


def class_answer_sizes(facts, waves):
    """The Network demand card's facts (network_supply_demand.summary) with, for each model in a
    small-request wave on this Mac's class, 'classWave': {'completion', 'usual'} (completion
    tokens a request on Macs like this one lately, and before). Darkbloom's file is the whole
    network, where such a wave barely shows (Gemma, Oct 23: about 60 out a request network-wide,
    13 on M5 Pro 48 GB against a usual 113). `facts` unchanged without a wave."""
    models = (facts or {}).get('models') if isinstance(facts, dict) else None
    known = (waves or {}).get('models') if isinstance(waves, dict) else None
    if not isinstance(models, dict) or not isinstance(known, dict):
        return facts
    out = dict(models)
    for model in sorted(known):
        e = wave_check.entry(waves, model)
        if not (e and e.get('on') and wave_check.finite(e.get('completion')) and wave_check.finite(e.get('usual'))):
            continue
        fid = network_supply_demand.feed_id(model, models)
        if fid and isinstance(out.get(fid), dict):
            out[fid] = {**out[fid], 'classWave': {'completion': e['completion'], 'usual': e['usual']}}
    return {**facts, 'models': out}


# The Model demand card's reference pay ("typical"; BK Strategy Lab, Oct 1): this Mac's own
# recent gemma $/h, the MEDIAN of its clock hours in the last 72 h with >= 30 ready minutes, once
# it has >= 24 such hours; else the card uses its class's typical gemma (lib/pay-zone-table.ts).
# Not the Manager's evidence bar (excursions.home_rate: time-weighted mean of the last 72 h,
# >= 4 ready hours, of whatever is home): a median of hours is steadier against one busy spell,
# and it is gemma either way, like the class table. On Andrew's Mac, Oct 1: see the report.
REFERENCE_MODEL = 'gemma-4-26b-qat-4bit'
REFERENCE_SECONDS = 72 * 3600
REFERENCE_MIN_HOURS = 24
REFERENCE_HOUR_SECONDS = 1800
REFERENCE_REFRESH_SECONDS = 600  # recomputed at most every 10 minutes
REFERENCE_RETRY_SECONDS = 120


def quantile(values, q):
    """Linear-interpolated quantile of sorted values."""
    i = (len(values) - 1) * q
    lo = math.floor(i)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (i - lo)


def _hour_rates(minutes, now, window):
    """$ per ready hour of each clock hour with >= REFERENCE_HOUR_SECONDS ready seconds, sorted,
    from ready minutes ({'at', 'usd', 'seconds'}) in [now - window, now)."""
    hours = {}
    for m in minutes or []:
        at, usd, seconds = m.get('at'), m.get('usd'), m.get('seconds')
        if not (finite(at) and finite(usd) and finite(seconds)) or seconds <= 0:
            continue
        if not now - window <= at < now:
            continue
        h = hours.setdefault(int(at // 3600), [0.0, 0.0])
        h[0] += usd
        h[1] += seconds
    return sorted(usd * 3600 / s for usd, s in hours.values() if s >= REFERENCE_HOUR_SECONDS)


def gemma_reference(minutes, now):
    """Pure: {'model', 'hours', 'usdPerHour', 'p25', 'p75'} from paid ready minutes
    ({'at', 'usd', 'seconds'}) of the reference model; the $ fields are None with fewer than
    REFERENCE_MIN_HOURS qualifying hours. Hours from before the hosted file's pay epoch are put on
    the pay since (demand_curves.rebase_minutes)."""
    minutes = demand_curves.rebase_minutes(minutes, demand_curves.pay_epoch(now), REFERENCE_MODEL, now)
    rates = _hour_rates(minutes, now, REFERENCE_SECONDS)
    out = {'model': REFERENCE_MODEL, 'hours': len(rates), 'usdPerHour': None, 'p25': None, 'p75': None}
    if len(rates) >= REFERENCE_MIN_HOURS:
        out.update(
            usdPerHour=round(quantile(rates, 0.5), 6),
            p25=round(quantile(rates, 0.25), 6),
            p75=round(quantile(rates, 0.75), 6),
        )
    return out


# The Model demand card's yardstick since beta 56 (Andrew, Oct 7: "this shouldn't be vs just
# Gemma, it should be vs an ideal 'good' earnings rate across all models"): this Mac's own warm
# clock hours over the last 7 days, whatever model it served, each the paid credits it earned
# (base rewards left out, as warm_evidence reads them) per ready hour. A warm hour has >= 30 ready
# minutes (REFERENCE_HOUR_SECONDS) of any model loaded and ready: zero-pay warm hours count, hours
# offline or with no model ready don't. Pairs (two models at once) aren't counted, as
# warm_evidence leaves them out. The card reads percentiles of those hours (BK Main, Oct 7):
# Fair from p50 (its usual hour), Good from p75 (a good hour), Great from p90 (a top hour). $
# fields None with fewer than REFERENCE_MIN_HOURS warm hours: the card then compares with the
# gemma reference, as before.
#
# The Pulse's money ruler since beta 57 (Andrew, Oct 7: the meter "should always be the same
# scale … based on the average of warm hours historically"; "If I see Gemma at 20 cent per hour
# at 1pm and it says supercharged …, I should see that exact same readout at 2am"): the SAME
# hours, so the meter's Quiet / Fair / Good / Great are Model demand's, plus
#   avg        paid $ per warm hour over those 7 days (the meter's and graph's 'avg' mark)
#   p99Hour    the 99th percentile of those hours: On fire, above this Mac's best hours
#   p99Minute  the 99th percentile of its warm minutes' pay ×60: the meter's and hour graph's
#              top, rounded up (lib/hero-pace niceMoneyCeiling); a finished request pays in one
#              lump, so single minutes run far past any hour (439¢/h on Andrew's Mac, Oct 7)
#   hourNormals  {local hour: {'ratePerHour', 'hours', 'days'}}: this Mac's usual $/h at each
#              clock hour ±1 h over the last 14 days before today, every day alike (never one
#              weekday), live_earnings.hour_normals (historical_baseline's ≥3 dates / ≥2 h rule):
#              the "2.3× normal for 5 PM" line under the meter
# The $ fields need REFERENCE_MIN_HOURS warm hours, like p50 / p75 / p90.
MAC_REFERENCE_SECONDS = 7 * 24 * 3600
MAC_NORMAL_SECONDS = 14 * 24 * 3600
MAC_REFERENCE_QUANTILES = (('p50', 0.5), ('p75', 0.75), ('p90', 0.9), ('p99Hour', 0.99))


def mac_reference(evidence, now):
    """Pure: {'hours', 'p50', 'p75', 'p90', 'p99Hour', 'avg', 'p99Minute', 'models',
    'hourNormals'} from warm_evidence's result for every model this Mac served ({model:
    {'minutes': [{'at', 'usd', 'seconds'}]}}). A minute two models were both ready in (a switch)
    counts once, with both models' pay. Minutes from before the hosted file's pay epoch are put on
    the pay since, model by model (demand_curves.rebase_minutes)."""
    merged = {}
    models = set()
    epoch = demand_curves.pay_epoch(now)
    for model, e in (evidence or {}).items():
        for m in demand_curves.rebase_minutes((e or {}).get('minutes') or [], epoch, model, now):
            at, usd, seconds = m.get('at'), m.get('usd'), m.get('seconds')
            if not (finite(at) and finite(usd) and finite(seconds)) or seconds <= 0:
                continue
            slot = merged.setdefault(int(at // 60) * 60, [0.0, 0.0])
            slot[0] += usd
            slot[1] = max(slot[1], seconds)
            if now - MAC_REFERENCE_SECONDS <= at < now:
                models.add(model)
    minutes = [{'at': at, 'usd': usd, 'seconds': s} for at, (usd, s) in merged.items()]
    rates = _hour_rates(minutes, now, MAC_REFERENCE_SECONDS)
    enough = len(rates) >= REFERENCE_MIN_HOURS
    out = {'hours': len(rates), 'models': len(models)}
    for name, q in MAC_REFERENCE_QUANTILES:
        out[name] = round(quantile(rates, q), 6) if enough else None
    week = [m for m in minutes if now - MAC_REFERENCE_SECONDS <= m['at'] < now]
    seconds = sum(m['seconds'] for m in week)
    paces = sorted(m['usd'] * 3600 / m['seconds'] for m in week)
    out['avg'] = round(sum(m['usd'] for m in week) * 3600 / seconds, 6) if enough and seconds else None
    out['p99Minute'] = round(quantile(paces, 0.99), 6) if enough and paces else None
    # Earlier days only: the reading now is never part of its own "normal".
    clock = LocalClock()
    today = clock.parts(now)[0]
    out['hourNormals'] = hour_normals(
        m
        for m in minutes
        if now - MAC_NORMAL_SECONDS <= m['at'] < now and clock.parts(m['at'])[0] < today
    )
    return out


def class_typicals(zones):
    """The network's typical Gemma $/h per class of this chip from class_zones ({class:
    {'typical', 'typicalWindows'}}, classes with a typical only), or None without class zones.
    The readers use a typical from LIVE_TYPICAL_MIN_WINDOWS windows, as Model demand's zoneTable
    does, else the static table's (nightly check Oct 9: the Pulse read only the static table)."""
    classes = zones.get('classes') if isinstance(zones, dict) else None
    if not isinstance(classes, dict):
        return None
    return {
        cls: {'typical': c['typical'], 'typicalWindows': c.get('typicalWindows') or 0}
        for cls, c in classes.items()
        if isinstance(c, dict) and c.get('typical') is not None
    }


def pulse_ruler(mac, gemma, cell, now, typicals=None, levels=None):
    """The snapshot's pulse.ruler (beta 57): mac_reference's numbers without its 24 hourNormals,
    `normal` for this local clock hour (None when hour_normals has none), and Gemma's reference
    and the hardware class, which the meter falls back to with too few warm hours, as Model
    demand does (lib/pulse-ruler.ts reads it through lib/pay-zones.ts cardYardstick).
    classTypicals (class_typicals, 58): the network's live class typicals, so that fallback is
    Model demand's own number (zoneTable), not only the static table's. levels (PayLevels.view):
    the owner's Fair, Good and Great, which the meter uses before any of those (Andrew, Oct 27)."""
    mac = mac if isinstance(mac, dict) else {}
    out = {'hours': mac.get('hours') or 0, 'models': mac.get('models') or 0}
    for name in ('p50', 'p75', 'p90', 'p99Hour', 'avg', 'p99Minute'):
        out[name] = mac.get(name)
    hour = datetime.fromtimestamp(now).astimezone().hour
    normal = (mac.get('hourNormals') or {}).get(hour)
    out['normal'] = {'hour': hour, **normal} if normal else None
    out['gemma'] = (
        {k: gemma.get(k) for k in ('hours', 'usdPerHour', 'p25', 'p75')}
        if isinstance(gemma, dict)
        else None
    )
    out['cell'] = cell if isinstance(cell, str) and cell else None
    out['classTypicals'] = typicals or None
    out['levels'] = levels
    return out


def zones_view(data, cal, cell=None, reference=None, mac=None, tiny=None, levels=None):
    """GET /api/optimizer?view=zones: the Model demand card (components/dashboard/demand-glance.tsx)
    reads what the Manager is doing, its evidence, this Mac's hardware class and pay curves once a
    minute; the full optimizer response is ~300 KB of per-model evidence and history. The handler
    adds classZones (Collector.class_zones) for the class this returns."""
    out = {k: data[k] for k in ('at', 'mode', 'currentModel') if k in data}
    # Catalog display names ('Qwen 3.8 27B'), as the Manager card labels models.
    out['names'] = {
        m['id']: m['name']
        for m in data.get('models') or []
        if isinstance(m, dict) and isinstance(m.get('id'), str) and isinstance(m.get('name'), str)
    }
    auto = data.get('demandAuto') if isinstance(data.get('demandAuto'), dict) else {}
    manager = auto.get('manager') if isinstance(auto.get('manager'), dict) else None
    out['manager'] = manager
    evidence = (manager or {}).get('evidence')
    out['cell'] = (evidence.get('cell') if isinstance(evidence, dict) else None) or cell
    out['payCurves'] = pay_curves(cal)
    # tiny_jobs.summarize for the last hour, or None: the Overview says when 1-token jobs are
    # a big share of this Mac's work (they pay nothing).
    out['tiny'] = tiny
    out['reference'] = reference
    # The card's yardstick (mac_reference): this Mac's warm hours across all models, percentiles.
    out['macReference'] = mac
    # The owner's Fair, Good and Great (PayLevels.view): the card's levels before macReference's
    # (Andrew, Oct 27).
    out['payLevels'] = levels
    # The Manager's last-resort model, so the card calls only that one a "fallback".
    out['fallbackModel'] = demand_fallback.MODEL
    return out


# Seconds between process-list reads (`ps`); the top-process lists tolerate this much age.
PROCESS_READ_EVERY = 5


def next_sample_delay(now):
    """Seconds until 0.1 s into the next wall-clock second. Samples are keyed by
    int(at), so a fixed wait(1) after the work drifted and lost ~7-25% of seconds;
    aiming at the next second absorbs work time and survives clock changes."""
    return 1 - ((now - 0.1) % 1)


class MonitorReader:
    """monitor_snapshot(), parsed again only when Darkbloom Monitor's file changed.

    The collector reads it every second, but the Monitor rewrites it about once a minute, and
    parsing its hours and credit ids dominated a second's work. The parse is kept by the
    file's identity (inode, size, times); the status word still follows `now`. Callers treat
    the hour and id lists as read-only (they always have: the first reading is shared too)."""

    def __init__(self, path):
        self.path = path
        self.key = self.parsed = None

    def read(self, now):
        info = self.path.stat()
        key = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        if key != self.key:
            self.parsed, self.key = monitor_snapshot(self.path, now), None
            # Keyed only after the parse: a file that changed meanwhile misses the cache.
            after = self.path.stat()
            if (after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) == key:
                self.key = key
        return {**self.parsed, 'status': monitor_status(self.parsed['updatedAt'], now)}


def monitor_status(updated, now):
    return 'ok' if now - updated < 180 else 'stale'


def monitor_snapshot(path, now):
    d = read_json(path)
    updated = path.stat().st_mtime
    return {
        '_account': d.get('accountID', ''),
        'status': monitor_status(updated, now),
        'updatedAt': updated,
        'observedAt': d.get('lastIngestedAt', updated - APPLE_EPOCH) + APPLE_EPOCH,
        'coverageIntervals': [
            {
                'start': g['start'] + APPLE_EPOCH,
                'end': g.get('end', g['start'] + g.get('duration', 0)) + APPLE_EPOCH,
            }
            for g in d.get('coverageGaps', [])
            if 'start' in g and ('end' in g or 'duration' in g)
        ],
        'coverageStartedAt': d.get('coverageStartedAt', 0) + APPLE_EPOCH,
        'gaps': len(d.get('coverageGaps', [])),
        '_recentEarningIDs': d.get('recentEarningIDs'),
        '_categorizedEarningIDs': d.get('categorizedEarningIDs'),
        'hours': sorted(
            [
                {
                    'at': h['hour'] + APPLE_EPOCH,
                    'usd': h['microUSD'] / 1e6,
                    'jobs': h['jobs'],
                    'categories': {
                        k: v['microUSD'] / 1e6 for k, v in h.get('earningsByCategory', {}).items()
                    },
                    'categoryJobs': {
                        k: v['entries']
                        for k, v in h.get('earningsByCategory', {}).items()
                        if type(v.get('entries')) is int and v['entries'] >= 0
                    },
                }
                for h in d.get('hours', [])
            ],
            key=lambda h: h['at'],
        ),
    }


def earnings_snapshot(d, now):
    required = ['available_balance_micro_usd', 'total_micro_usd', 'count']
    if not all(finite(d.get(k)) for k in required) or not isinstance(d.get('earnings'), list):
        raise ValueError('Unexpected earnings response')
    return {
        'status': 'ok',
        'error': None,
        'updatedAt': now,
        'balance': d['available_balance_micro_usd'] / 1e6,
        'lifetime': d['total_micro_usd'] / 1e6,
        'count': d['count'],
        'entries': [
            {
                'id': x['id'],
                'model': earning_kinds.shown_model(x),
                'usd': x['amount_micro_usd'] / 1e6,
                'at': x['created_at'],
                'outputTokens': x.get('completion_tokens', 0),
            }
            for x in d['earnings']
        ],
    }


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Collector:
    def __init__(
        self,
        home=None,
        data_path=None,
        native_token='',
        usage_network_enabled=True,
        discovery_enabled=True,
        support_network_enabled=True,
        forecast_enabled=True,
    ):
        self.home = pathlib.Path(home) if home else pathlib.Path.home()
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.history = History(data_path or ':memory:')
        self.setup = Setup(self.history, self.home)
        # A test build (installation.test_build: product-config.json's testBuild or setupTest)
        # sends nothing to the website's counters. Setup counts, feature counts and usage reports
        # each check it themselves; the setup screen leaves out its usage data sentence
        # (GET /api/setup's testBuild).
        self.test_build = installation.test_build()
        # Anonymous setup counts (Andrew, Sep 30): new installs only, nothing sent before a
        # ticked press on the setup screen; nothing kept or sent in the setup preview.
        self.setup_counts = SetupCounts(
            self.history, enabled=discovery_enabled, network_enabled=support_network_enabled
        )
        # Anonymous feature counts ("anonymous usage data", Andrew, Oct 2 23:05): on with a new
        # install's Agree on the setup screen; an updated install only with optional usage
        # sharing on (self.usage, made below) or its switch turned on. Nothing kept or sent in
        # the setup preview. Kept next to the history.
        self.feature_counts = feature_counts.FeatureCounts(
            pathlib.Path(data_path).parent
            if data_path and str(data_path) != ':memory:'
            else None,
            sharing=lambda: self.usage.sharing_on(),
            enabled=discovery_enabled,
            network_enabled=support_network_enabled,
        )
        # "Finish setting up Darkbloom" on Overview until this Mac first serves. Its model is
        # in-app setup's default pick (darkbloom_setup.pick_order), once setup is attached.
        self.darkbloom_setup = None
        self.darkbloom_card = darkbloom_card.DarkbloomCard(
            self.history, self.home, time.time(), pick=self.setup_pick
        )
        self.installation = installation_id(
            self.history,
            mac_host(),
            on_move=lambda: copied_identities.reset(
                self.history,
                pathlib.Path(data_path).parent / 'usage'
                if data_path and str(data_path) != ':memory:'
                else None,
            ),
        )
        self.machines = Machines(self)
        self.bulk_macs = BulkMacs(self.machines, stop=self.stop)
        self.account = self.history.cache('account') or ''
        self.network = Network(self.history, self.stop)
        self.optimizer = Optimizer(self.history, self.network, self.home, self.stop)
        # Control → Now → Nudge key: the stall test request's Darkbloom key, saved in the
        # Keychain from the Mac's window (no Terminal), and "Test my Mac". Mac only.
        self.nudge_key = nudge_key.attach(self.optimizer)
        # Settings › Let your agent make changes: the owner's own agent (agent_mcp.py) may make
        # the phone's few changes with a key file next to the history. Off by default; never on
        # the phone.
        self.agent_access = agent_access.AgentAccess(
            pathlib.Path(data_path).parent
            if data_path and str(data_path) != ':memory:'
            else None
        )
        # Optimizer → Model controls → Models held at once: Darkbloom's max_model_slots, set after
        # the person confirms (Mac or phone), then a plain restart (model_slots.py).
        self.model_slots = model_slots.attach(self.optimizer)
        self.optimizer.model_slots = self.model_slots  # the Guardian card names a rotation
        # More → This Mac → Sandbox: status, Pause and Resume, jobs at a time, Repair through the
        # `darkbloom sandbox` commands, after the person confirms (sandbox_control.py).
        self.sandbox_control = sandbox_control.attach(self.optimizer, self.demand_identity)
        # Control → Manager Switching Rules (beta 52): your own points for leaving home and coming back,
        # on the Mac and the owner's phone; the Manager's own RuleData (switch_rules.py).
        self.switch_rules = switch_rules.attach(self.optimizer)
        # Setup's pre-ticked "Manager on" line (Andrew, Sep 30): on at Agree or first serve.
        self.setup_manager = SetupManager(self.history, self.optimizer.automatic_control)
        self.network_evidence = NetworkEvidence(
            self.history, self.network_self_ids, lambda: self.hardware
        )
        self.network.listeners.append(self.network_evidence.on_network)
        self.optimizer.network_evidence = self.network_evidence  # manager excursions
        # The Manager's last-resort home ranks by this class's starting estimates (manager.py).
        self.optimizer.hardware_class = self.hardware_class
        # Why no model is loaded, and a model that fits (/api/guardian/fit); None without it.
        self.guardian_fit = guardian_fit.attach(self) if guardian_fit else None
        # Network news: models joining/leaving and warm-capacity swings, from the same fetches.
        self.catalog_watch = ModelCatalogWatch(
            self.history,
            self.network_evidence,
            self.optimizer,
            notify=lambda key, title, body: self.alerts.channel('networkNews').enqueue_notice(
                self.account, key, title, body, screen='demand'
            ),
            # "New model pays well" on the Manager's figure (expected_source's shared snapshot).
            expected=lambda models, now: expected_source.gather(
                self.optimizer, *self.demand_identity(), models, now
            ),
        )
        self.network.listeners.append(self.catalog_watch.on_network)
        # A model this Mac serves that Darkbloom moved to a newer build (Darkbloom 0.10.7+ leaves
        # the move to the operator): a line in Network news, from /v1/models and the catalog.
        self.catalog_watch.builds = ModelBuildWatch(
            self.history, optimizer_sources(self.optimizer)[0]
        )
        self.network.listeners.append(self.catalog_watch.builds.on_network)
        # The same link names a paid build missing from the Manager list (a notice, display only).
        self.optimizer.model_builds = self.catalog_watch.builds
        # "It's not you": Darkbloom-wide outages, from the same fetches (no extra polling).
        self.network_health = NetworkHealth(self.history, self.network_health_context)
        self.network.listeners.append(self.network_health.on_network)
        self.network.error_listeners.append(self.network_health.on_error)
        # Builds Darkbloom paid nothing for network-wide over 7 days (/v1/stats model_earnings, the
        # same fetch): the Manager in Recommended mode never runs, recommends or tries one.
        self.unpaid_builds = unpaid_builds.UnpaidBuilds(self.history)
        self.network.listeners.append(self.unpaid_builds.on_network)
        self.optimizer.unpaid_builds = self.unpaid_builds
        # Darkbloom's public API answering this Mac: its own internet works (earnings_on_darkbloom).
        self.network.listeners.append(self.note_darkbloom_answer)
        # Ten-minute public data per cell and model, kept 90 days for replays (B33). Last, so
        # the listeners above run as before; nothing reads it for a decision.
        self.network_cells = network_cells10m.NetworkCells10m(self.history, self.network_self_ids)
        self.network.listeners.append(self.network_cells.on_network)
        # "Macs like yours" (B44): BK Release's public hourly file, the same fetch on every Mac,
        # filtered to this Mac's class here (/api/network/view). Kept next to the history.
        self.network_view = network_view.NetworkView(
            self.history,
            pathlib.Path(data_path).parent
            if data_path and str(data_path) != ':memory:'
            else None,
            network_enabled=support_network_enabled,
            context=self.network_view_context,
        )
        self.optimizer.network_view = self.network_view  # the Manager's load chances (b53)
        # What Macs like this one were really paid (shared_pay.py, from shared detailed usage data):
        # expected_pay's class tier uses it ahead of list prices. One public file, same on every Mac.
        self.shared_pay = shared_pay.SharedPay(self.history, network_enabled=support_network_enabled)
        # Macs like yours leaves this Mac out (Oct 30: a 1-Mac live group was this Mac itself).
        self.shared_pay.own = lambda model, generated: (
            self.activity_sharing.own_shared(model, generated)
            if getattr(self, 'activity_sharing', None)
            else ({}, None)
        )
        expected_pay.use_shared(self.shared_pay_hours, self.shared_pay_spread)
        # Darkbloom Autopilot: which downloaded models pay here (/api/autopilot/advice), facts only.
        self.autopilot_advice = autopilot_advice.AutopilotAdvice(self.autopilot_advice_context)
        self.optimizer.network_health = self.network_health  # stall ladder, manager
        # OpenRouter's status for Darkbloom's endpoint per model (serving_health.py, BK Release's
        # site file): the stall ladder waits while OpenRouter steers requests away from a model.
        self.serving_health = ServingHealth(network_enabled=support_network_enabled)
        self.optimizer.serving_health = self.serving_health
        # The request Darkbloom is working on (serving_now.py): automatic restarts and switches
        # wait for it (Optimizer.guardian_check, the stall ladder).
        self.serving_now = ServingNow()
        self.optimizer.serving_now = self.serving_now
        # A request that ran while the app restarted keeps its clock (an install hid Force restart).
        self.serving_kept = (getattr(self.optimizer, 'state', None) or {}).get('servingSpell')
        self.serving_kept_at = 0
        if self.serving_kept:
            self.serving_now.restore(self.serving_kept)
        if guardian_budget is not None:
            self.optimizer.guardian_budget = guardian_budget.attach(self.history, self.optimizer)
        self.catalog_watch.health = self.network_health  # no 'left' news during an outage
        self.opportunity_lab = OpportunityLab(self.optimizer.store)
        self.public_leaderboard = PublicLeaderboard()
        self.predictive_lab = PredictiveLab(self.optimizer.store, enabled=personal_edition())
        self.earnings_forecast = ForecastJournal(self.optimizer.store, enabled=forecast_enabled)
        self.demand_curves = CurveJournal(self.optimizer.store, enabled=forecast_enabled)
        self._reference = None  # gemma_reference cache: (key, at, value, ttl)
        self._reference_lock = threading.Lock()
        self._mac_reference = None  # mac_reference cache: (key, at, value, ttl)
        self._mac_reference_lock = threading.Lock()
        self._ruler_refreshing = False  # pulse_ruler: a background refresh is running
        self._ruler_cell = None  # pulse_ruler: the hardware class, read by the refresh
        self._ruler_typicals = None  # pulse_ruler: the network's class typicals (class_typicals)
        self.retention_enabled = forecast_enabled  # never trims a setup-preview or test history
        self.energy = Energy(self.optimizer.store)
        # Disk writes (More > This Mac): Darkbloom's and the Mac's SSD writes, read every 5 minutes.
        self.disk_writes = DiskWrites(
            self.optimizer.store, enabled=forecast_enabled and sys.platform == 'darwin'
        )
        # Activity log › Hours: one row per closed hour, built from the minute tables above.
        self.activity_hours = ActivityHours(
            self.optimizer.store,
            self.activity_scope,
            enabled=forecast_enabled,
            context=self.activity_context,
        )
        self.concurrency_history = ConcurrencyHistory(self.optimizer.store)
        # First-token readout under Overview's graph (1.63): the network estimate per model
        # from the capacity feed, this Mac's figure from the reputation reading.
        self.ttft_history = TtftHistory(self.optimizer.store)
        self.network.listeners.append(self.ttft_history.on_network)
        # Darkbloom Autopilot (v0.9.15+): its journal and the person's Turn off (/api/autopilot).
        self.autopilot = AutopilotView(
            self.history, self.optimizer, self.home, served=self.darkbloom_card.served
        )
        # A timed Manual run's "Then: Autopilot" joins through this card's own request (59).
        self.optimizer.autopilot_view = self.autopilot
        self.sessions = ProviderSessions(self.history, self.home)
        # "Why am I not earning?" and the Reliability card (/api/guardian/report); None without.
        self.guardian_report = guardian_report.attach(self) if guardian_report else None
        self.model_projection = ModelProjection(self.optimizer.store)
        self.pulse = EarningsPulse(self.history, self.model_projection)
        # What a gap in the recording earned, from Darkbloom's lifetime total (earnings_gaps).
        self.gap_lumps = GapLumps(self.history)
        self.pulse_demand = PulseDemand(self.optimizer.store, self.network)
        self.traffic = TrafficPulse(self.history)
        # Log-only (1.63): would the Kept busy ceiling have capped the Standard rule's prices? Reads
        # this Mac's own traffic history once a day on a background thread; decides nothing.
        self.ceiling_check = CeilingCheck(self.history, self.traffic_models_history, self.network_board_report)
        self.optimizer.ceiling_check = self.ceiling_check
        self.demand_alerts = self.optimizer.demand_auto.alerts
        # Expected pay per hour on each model (expected_pay) rides on the chooser's rows.
        self.model_insights = ModelInsights(
            self.optimizer.store,
            self.demand_identity,
            network=self.expected_pay_inputs,
            typical=self.typical_band,
        )
        # Recommended and the Standard rule's guard read expected pay through these inputs
        # (expected_source).
        self.optimizer.expected_pay_inputs = self.expected_pay_inputs
        self.network_contributions = NetworkContributions(self.history, self.demand_identity)
        self.web_push = WebPush(
            pathlib.Path(data_path).parent if data_path and str(data_path) != ':memory:' else None,
            self.stop,
        )
        # Which alerts go to this Mac and the phones (notify_settings.py, alerts.py).
        self.notify_settings = NotificationSettings(self.history, self.catalog_watch)
        self.alerts = Alerts(self.history, self.notify_settings, self.web_push)
        # No model loaded for 15 minutes (no_model_watch.py): reads daemon-state, tells you, sends nothing to Darkbloom.
        self.no_model = NoModelWatch(self.history)
        # The owner's Fair, Good and Great (pay_levels.py): Model demand and the Pulse.
        self.pay_levels = PayLevels(self.history)
        # Warnings before the Mac sleeps (on battery, low battery) and power/sleep events.
        # Optional: a monitor that can't start (a locked database) must not stop the app.
        self.power = None
        if GuardianPower is not None:
            try:
                self.power = GuardianPower(self.history, self.alerts)
            except Exception:
                log.exception('Power alerts are off: the power monitor could not start')
        self.alerts.power = self.power
        self.reputation = Reputation(
            self.history, self.home, native_token, self.sessions, self.reputation_identity
        )
        # Darkbloom and macOS updates checked end to end (/api/guardian/updates); None without it.
        self.guardian_release_guard = (
            guardian_release_guard.attach(self) if guardian_release_guard else None
        )
        # The stall ladder's serving-verification restart reads its /v1/stats row (hotfix, Oct 8).
        self.optimizer.release_guard = self.guardian_release_guard
        self.hardware = {}
        self.hardware_at = 0
        self.processes = []
        self.previous = None
        self.provider_reporting = ProviderReporting()
        self.samples = collections.deque(maxlen=2)
        self.earnings = {
            'status': 'connecting',
            'error': None,
            'updatedAt': None,
            'balance': None,
            'lifetime': None,
            'count': None,
            'entries': [],
        }
        # The failing streak behind an earnings error (earnings_error), None while they read fine.
        self.earnings_failure = None
        # When Darkbloom's public API (network.py, the same host) last answered this Mac.
        self.darkbloom_answered_at = None
        cached = self.history.cache('earnings:' + self.account) if self.account else None
        if cached:
            self.earnings = {**cached, 'status': 'stale', 'error': 'Reconnecting to Darkbloom…'}
        self.snapshot = None
        self.monitor_reader = None
        self.forecast = None
        self.forecast_source = None
        self.forecast_inputs_key = None
        self.forecast_minutes, self.forecast_recent = [], []
        self.monitor = {
            'status': 'missing',
            'updatedAt': None,
            'coverageStartedAt': None,
            'gaps': 0,
            'hours': [],
        }
        # /api/snapshot omits monitor.hours when the client already has this revision.
        self.hours_list, self.hours_serial, self.hours_epoch = None, 0, f'{time.time():.0f}'
        cached_monitor = self.history.cache('monitor:' + self.account) if self.account else None
        if cached_monitor:
            self.monitor = {**cached_monitor, 'status': 'stale'}
        self.helper = None
        self.threads = []
        self.usage = UsageIntegration(self, data_path, network_enabled=usage_network_enabled)
        self.discovery = FeatureDiscovery(self, enabled=discovery_enabled)
        self.whats_changed = WhatsChanged(self, enabled=discovery_enabled)
        # Pay summaries, part of "anonymous usage data" (Andrew, Oct 3 11:48): on with a new
        # install's Agree on the setup screen, like feature counts; an updated install without
        # its own choice follows anonymous usage data (feature_counts.on; Andrew, Oct 7), else
        # is asked once (feature_counts.Ask). Weekly from the opportunity loop; nothing in setup
        # preview.
        self.pay_sharing = PaySharing(
            self,
            enabled=discovery_enabled,
            network_enabled=support_network_enabled,
            sharing=self.feature_counts.on,
        )
        # Daily reliability counts (beta 55, anonymous usage data: work/reliability/
        # WIRE-FORMAT.md DAILY-ONLY v1): this Mac's own row in each public /v1/stats fetch, the
        # day's 10-minute windows summed per model, sent once a day for the day before while the
        # "Share anonymous usage data" switch is on (feature_counts.on). Nothing kept or sent in
        # the setup preview.
        self.reliability_counts = reliability_counts.ReliabilityCounts(
            pathlib.Path(data_path).parent
            if data_path and str(data_path) != ':memory:'
            else None,
            sharing=self.feature_counts.on,
            self_ids=self.network_self_ids,
            mode=self.reliability_mode,
            metadata=self.usage.metadata,
            enabled=discovery_enabled,
            network_enabled=support_network_enabled,
        )
        self.network.listeners.append(self.reliability_counts.on_network)
        # The switch turned off deletes the reliability counts at once (feature_counts.set_on).
        self.feature_counts.on_change = self.reliability_counts.sync
        # Overview's one-time cards take turns in one_time_cards.ORDER, which names these
        # attributes: the anonymous usage data ask, the star card, then this one.
        # Add another Mac's one-time card on Overview; off in setup preview.
        self.add_another_mac = AddAnotherMac(self, enabled=discovery_enabled)
        # The quiet anonymous usage data ask on an updated Mac (feature counts and pay
        # summaries, whichever has no answer): ahead of the star and Add another Mac cards.
        self.feature_counts_ask = feature_counts.Ask(
            self, self.feature_counts, pay=self.pay_sharing
        )
        # Detailed usage data (Andrew, Oct 27): this Mac's event log and hourly summaries,
        # pseudonymous, about once an hour. On with a new install's Agree on the setup screen; an
        # updated install is asked once on Overview (first of the one-time cards after Earn more).
        # Nothing kept or sent in the setup preview.
        self.activity_sharing = activity_sharing.ActivitySharing(
            self, enabled=discovery_enabled, network_enabled=support_network_enabled
        )
        # The one-time GitHub star card on Overview; off in setup preview.
        self.star_prompt = StarPrompt(self, enabled=discovery_enabled)
        # "Earn more on this Mac?" for an existing provider whose setup left the Manager off
        # (setup's flow A): first in line, after the first earning day; off in setup preview.
        self.earn_more_card = EarnMoreCard(self, enabled=discovery_enabled)
        # What the Mac app says about its own update (Updates.swift), for problem reports.
        self.update_state = NativeUpdateState()
        # Restart BloomGauge from the Mac's page or the phone (1.60).
        self.app_restart = app_restart.AppRestart(self.optimizer, self.update_state)
        self.support_reports = SupportReports(self, network_enabled=support_network_enabled)
        # View from any browser (b57; in user builds since 1.62, browser_view.BROWSER_VIEW and
        # PERSONAL_ONLY): a read-only page at bloomgauge.io/v/<token>, off by default, turned on
        # on the Mac; its own thread PUTs the snapshot every 2 minutes. Nothing in setup preview.
        self.browser_view = browser_view.BrowserView(
            self, enabled=discovery_enabled, network_enabled=support_network_enabled
        )
        # Opt-in check-ins with bloomformac.com so a phone hears when this Mac goes quiet.
        self.outside_alarm = (
            guardian_heartbeat.attach(self, network_enabled=support_network_enabled)
            if guardian_heartbeat
            else None
        )
        self.demand_curves.hardware = self.hardware_class
        # Pay from before the file's epoch is put on the pay since (demand_curves, the references).
        demand_curves.set_pay_epoch_source(self.pay_rebase)
        self.demand_curves.calibration = self.pay_calibration  # R3: non-home curves calibrated
        self.contact = UserContact(self.history, network_enabled=support_network_enabled)
        # Health from Darkbloom's own verdict (/api/guardian/health); None without Guardian.
        self.guardian_verdict = guardian_verdict.attach(self) if guardian_verdict else None
        # BloomGauge sets up Darkbloom (/api/darkbloom-setup): nothing runs before the consent.
        self.darkbloom_setup = darkbloom_setup.attach(self)
        # G11 (/api/guardian/shadow): what one reconcile loop would do; None without it.
        self.guardian_shadow = guardian_shadow.attach(self) if guardian_shadow else None
        # /api/autopilot/earnings: records only while Darkbloom Autopilot is on; None without it.
        self.autopilot_earnings = autopilot_compare.attach(self) if autopilot_compare else None

    def reputation_identity(self, now, raw=None):
        try:
            raw = self.optimizer.read_state() if raw is None else raw
        except (OSError, ValueError, TypeError, AttributeError):
            return None
        if not isinstance(raw, dict):
            return None
        if len(observed_models(raw.get('advertised_models'))) > 2:
            return self.optimizer.reporting_identity(raw, now, self.account)
        with self.optimizer.lock:
            if (
                self.optimizer.identity_ok
                and now - self.optimizer.identity_at < 180
                and self.optimizer.identity_session == (raw.get('started_at'), raw.get('pid'))
            ):
                return self.optimizer.identity_provider
        return None

    def network_health_context(self):
        """This Mac's hardware cell and offered models: which model or cell outages concern it."""
        with self.optimizer.lock:
            raw = self.optimizer.raw or {}
            models = observed_models(raw.get('advertised_models'))
        return self.network_evidence.own_cell(), models

    def reliability_mode(self):
        """Who runs the model now, for the daily reliability counts (reliability_counts.MODES):
        the Guardian's latest scope, and whether it keeps the Manual model (or set) running."""
        guardian = getattr(self.optimizer, 'guardian', None)
        with self.optimizer.lock:
            current = copy.deepcopy(getattr(guardian, 'current', None)) or {}
        kept = bool(current.get('enabled') and (current.get('keepWarm') or current.get('set')))
        return reliability_counts.mode_of(current.get('scope'), kept)

    def network_self_ids(self):
        """This Mac's provider ids, to find it in /v1/stats; used in memory only."""
        ids = {self.optimizer.identity_provider}
        device = self.demand_identity()[1]
        if device:
            with self.history.lock:
                ids.update(
                    r[0]
                    for r in self.history.db.execute(
                        'SELECT provider FROM opt_identity WHERE device=?', (device,)
                    )
                )
        return ids - {None, ''}

    def start(self):
        self.network.start()
        self.optimizer.start()
        if self.darkbloom_setup is not None:
            try:  # old staging folders go; a setup the user agreed to continues (§8)
                self.darkbloom_setup.start()
            except Exception:
                log.exception('Darkbloom setup could not resume')
        self.web_push.start()
        if self.outside_alarm is not None:
            self.outside_alarm.start()
        loops = [
            self.hardware_loop,
            self.earnings_loop,
            self.darkbloom_card_loop,
            self.setup_manager_loop,
            self.setup_counts_loop,
            self.sample_loop,
            self.demand_loop,
            self.notification_loop,
            self.opportunity_loop,
            self.usage_loop,
        ]
        # My Macs' reads of the other Macs: asleep until the page, the phone or the browser view asks.
        loops.append(lambda: self.machines.loop(self.stop))
        if self.sandbox_control is not None:  # reads the Sandbox status, watches for a stuck slot
            loops.append(lambda: self.sandbox_control.loop(self.stop))
        if self.feature_counts.enabled:  # its own thread: the site never holds anything up
            loops.append(lambda: self.feature_counts.loop(self.stop))
        if self.activity_sharing.enabled:  # its own thread: the site never holds anything up
            loops.append(lambda: self.activity_sharing.loop(self.stop))
        if self.guardian_release_guard is not None:
            loops.append(lambda: self.guardian_release_guard.loop(self.stop))
        if self.network_view.enabled:
            loops.append(lambda: self.network_view.loop(self.stop))
        if self.shared_pay.network_enabled:
            loops.append(lambda: self.shared_pay.loop(self.stop))
        if self.serving_health.enabled:  # its own thread: the site never holds anything up
            loops.append(lambda: self.serving_health.loop(self.stop))
        if self.retention_enabled:
            loops.append(lambda: retention.loop(self.history, self.stop))
        if self.disk_writes.enabled:
            loops.append(lambda: self.disk_writes.loop(self.stop, lambda: self.processes))
        if self.activity_hours.enabled:
            loops.append(lambda: self.activity_hours.loop(self.stop))
        if self.guardian_verdict is not None:
            loops.append(lambda: self.guardian_verdict.loop(self.stop))
        if self.guardian_shadow is not None:
            loops.append(lambda: self.guardian_shadow.loop(self.stop))
        if self.autopilot_earnings is not None:
            loops.append(lambda: self.autopilot_earnings.loop(self.stop))
        if self.browser_view.wanted():  # its own thread: the site never holds anything up
            loops.append(lambda: self.browser_view.loop(self.stop))
        if self.contact.network_enabled:
            # Stay in touch left the app (beta 56): a contact saved before is removed once,
            # quietly, after startup settles (user_contact.UserContact.retire).
            loops.append(lambda: self.stop.wait(30) or self.contact.retire())
        for target in loops:
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self.threads.append(thread)

    def setup_pick(self, rows):
        """The checklist card's model: in-app setup's default pick (pick_order), with the
        optimizer's `models list` rows as what's on disk."""
        setup = self.darkbloom_setup
        return setup.recommended(rows) if setup is not None else None

    def setup_manager_state(self):
        """(Darkbloom runs with a model, this Mac has served) for setup's Manager-on line."""
        with self.lock:
            provider = dict((self.snapshot or {}).get('provider') or {})
        return running_with_model(provider), self.darkbloom_card.served()

    def setup_manager_choice(self, wanted, act=True, again=False):
        """Setup's Agree: save the Manager-on choice and, if Darkbloom runs with a model now,
        turn it on at once through the Optimizer's own path. Never in the setup preview.
        `again`: a later visible choice (the earn-more card's Turn on) replaces one still
        waiting or declined."""
        running, served = self.setup_manager_state()
        self.setup_manager.choose(wanted, running, time.time(), again=again)
        if act:
            try:
                self.setup_manager.tick(time.time(), running, served)
            except Exception:
                log.exception('Setup Manager on failed')  # the loop tries again

    def setup_manager_loop(self):
        """Turns the Manager on when setup's choice becomes due (first serve, or later)."""
        while not self.stop.is_set():
            try:
                running, served = self.setup_manager_state()
                self.setup_manager.tick(time.time(), running, served)
            except Exception:
                log.exception('Setup Manager on failed')
            self.stop.wait(10)

    def setup_counts_loop(self):
        """Anonymous setup counts: setup finished, the first paid job, and the sending (its own
        thread: a slow or missing website never holds up the dashboard or the manager)."""
        self.setup_counts.loop(self, self.stop)

    def darkbloom_card_loop(self):
        """Reads what the checklist card's model pick needs while the card can show; idle
        once this Mac has served."""
        while not self.stop.is_set():
            wait = darkbloom_card.IDLE_SECONDS
            if self.darkbloom_setup is not None and not self.darkbloom_card.served():
                try:
                    fresh = self.darkbloom_setup.refresh_pick()
                except Exception:
                    log.exception('Darkbloom setup model pick failed')
                    fresh = False
                wait = (
                    darkbloom_card.CATALOG_REFRESH_SECONDS
                    if fresh
                    else darkbloom_card.CATALOG_RETRY_SECONDS
                )
            self.stop.wait(wait)

    def usage_loop(self):
        while not self.stop.is_set():
            self.usage.observe()
            self.stop.wait(60)

    def pay_rebase(self):
        """The hosted file's pay epoch for this Mac (network_view.pay_rebase), or None. The file's
        classes are exact memory sizes ('M5 Pro|48'), the cell network_evidence names; not
        hardware_class(), the memory band ('M5 Pro|33-64') the shipped tables use."""
        return self.network_view.pay_rebase(self.network_evidence.own_cell())

    def hardware_class(self):
        try:
            meta = self.usage.metadata()
            return '%s|%s' % (meta['chipFamily'], meta['memoryBand'])
        except Exception:
            return None

    def pay_levels_view(self):
        """PayLevels.view: {'mine'}; None if it fails."""
        try:
            return self.pay_levels.view()
        except Exception:
            log.exception('Pay levels could not be read')
            return None

    def starting_curves(self):
        """This Mac's starting curves (shared-priors.json: its own class's only, never the
        all-hardware ones: shared_priors.class_curves) as the screens read them
        (earnings_outlook.starting_curve). Display only: no switch decision reads them. {} when
        the class is unknown or the file can't be read."""
        from earnings_outlook import starting_curves

        try:
            return starting_curves(self.display_curves())
        except Exception:
            log.exception('Starting curves unavailable')
            return {}

    def display_curves(self):
        """The curves the screens show where a Mac has too little of its own: its class's starting
        curves (shared_priors.class_curves), and for a model its class has none for, Darkbloom's
        network-scale one (network_supply_demand.scales: any class, a rough range, `scale`
        'network'). Display only: the Manager, the setup pick and the shadow estimator read
        class_curves alone."""
        import shared_priors

        curves = dict(shared_priors.class_curves(self.hardware_class()))
        try:
            pricing = (self.network.snapshot('pricing') or {}).get('data')
            for model, curve in network_supply_demand.scales(self.history, pricing).items():
                curves.setdefault(model, curve)
        except Exception:
            log.exception('Network-scale curves unavailable')
        return curves

    def network_view_context(self):
        """This Mac's facts for "Macs like yours" (network_view.NetworkView.build): its class
        (Darkbloom's roster, else the telemetry helper), the optimizer's catalog and local models,
        this app's own price list and capacity reading, the models it advertises (the last
        daemon-state reading; the view keeps only how many and whether Gemma is one, for the
        several-models row), and the ids its own pay is read with."""
        hardware = self.hardware if isinstance(self.hardware, dict) else {}
        with self.optimizer.lock:
            catalog = copy.deepcopy(self.optimizer.catalog)
            local = list(self.optimizer.local or [])
            live = dict(self.optimizer.live or {})
            raw = self.optimizer.raw if isinstance(self.optimizer.raw, dict) else {}
            advertised = observed_models(raw.get('advertised_models'))
        account, device = live.get('account', ''), live.get('device', '')
        if account != self.account:
            account, device = '', ''
        chip = hardware.get('chip')
        return {
            'cell': self.network_evidence.own_cell(),
            'chip': chip if isinstance(chip, str) else None,
            'memoryGB': hardware.get('memoryTotalGB'),
            'catalog': catalog,
            'downloaded': {
                r['id']
                for r in local
                if isinstance(r, dict)
                and isinstance(r.get('id'), str)
                and finite(r.get('size_bytes'))
                and r['size_bytes'] > 0
            },
            'pricing': (self.network.snapshot('pricing') or {}).get('data'),
            'capacity': self.network.snapshot('capacity'),
            # The one model this Mac advertises (none for a set: Several models covers those).
            # The live snapshot has no currentModel field, so it was always None before B51.
            'currentModel': advertised[0] if len(advertised) == 1 else None,
            'currentModels': advertised,
            'store': self.optimizer.store,
            'account': account,
            'device': device,
        }

    def autopilot_advice_context(self):
        """autopilot_advice's inputs: the Model demand card's (pay curves, gemma reference, class
        zones, class), the optimizer's catalog and downloads, daemon-state and launch options for
        Autopilot's state, and the home models (saved, pinned, the Manager's)."""
        now = time.time()
        o = self.optimizer
        hardware = self.hardware if isinstance(self.hardware, dict) else {}
        with o.lock:
            catalog = copy.deepcopy(o.catalog)
            local = copy.deepcopy(o.local or [])
            raw = copy.deepcopy(o.raw) or {}
            home = ((o.state.get('manager') or {}).get('home') or {}).get('model')
        options = o.config_options()  # the launch agent's --config, as autopilot.state reads it
        account, device = self.demand_identity()
        cell = self.network_evidence.own_cell() or self.hardware_class()
        st = autopilot_advice.detect(raw, o.home, options, now)
        # Home models: Autopilot's pins (`[backend] model` among them) and the Manager's home; else
        # the saved model, else the one serving.
        homes = list(st.get('pinned') or [])
        homes += [m for m in members(home) if m not in homes]
        if not homes:
            homes = list((st.get('savedSelection') or [])[:1])
        if not homes and isinstance(raw.get('current_model'), str):
            homes.append(raw['current_model'])
        return {
            'cell': cell,
            'chip': hardware.get('chip'),
            'memoryGB': hardware.get('memoryTotalGB'),
            'catalog': catalog,
            'local': local,
            'payCurves': pay_curves(self.pay_calibration(account, device, now)),
            'reference': self.gemma_reference(account, device, now),
            'classZones': self.class_zones(cell, now),
            'homes': homes,
            'raw': raw,
            'home': o.home,
            'options': options,
            'macOS': autopilot_advice.mac_os(),
        }

    def class_zones(self, cell, now):
        """The Model demand card's class rows from the hosted network view (B44 metric 5,
        network_view.NetworkView.class_zones): public aggregates for this Mac's chip, the same on
        the phone. None when there are none or they can't be read (the card's static table)."""
        try:
            return self.network_view.class_zones(cell, now)
        except Exception:
            log.exception('Network view zones for the Model demand card failed')
            return None

    def class_waves(self, cell, now):
        """network_view.NetworkView.waves for this Mac's class: small-request waves per model from
        the public file, or None (unknown: every estimate reads as before)."""
        try:
            return self.network_view.waves(cell, now)
        except Exception:
            log.exception('Small-request waves for the Model demand card failed')
            return None

    def typical_now(self, cell, now):
        """network_view.NetworkView.typical_now for this Mac's class: what the middle Mac of the
        class earned lately on each model at each load, from the public file, or None (the Overview
        row then shows no such figure)."""
        try:
            return self.network_view.typical_now(cell, now)
        except Exception:
            log.exception('Typical Mac now for the Overview row failed')
            return None

    def typical_band(self, now):
        """network_view.NetworkView.typical_band for this Mac's class, or None (Pays now keeps its
        own ranges). Display only: rides on /api/model-insights rows as `typical`."""
        try:
            bands = self.network_view.typical_band(self.hardware_class(), now)
        except Exception:
            log.exception('Typical Mac range for Pays now failed')
            bands = None
        # Macs like yours over their last 60 minutes, from one Mac, ahead of the hourly file (Oct 30).
        live = live_group.rows(self.shared_pay, shared_pay.cell_of(self.hardware))
        return live_group.overlay_bands(bands, live) if live else bands

    def live_group(self):
        """live_group.view for this Mac's type: Macs like yours over their last 60 minutes."""
        return live_group.view(self.shared_pay, shared_pay.cell_of(self.hardware))

    def gemma_reference(self, account, device, now):
        """collector.gemma_reference for this Mac, cached REFERENCE_REFRESH_SECONDS: one read of
        72 h of gemma ready minutes on its own read-only snapshot (no History lock held while
        it reads); None without an identity or after a failed read (retried in 2 minutes)."""
        if not account or not device:
            return None
        key = (account, device)
        with self._reference_lock:
            saved = self._reference
            if saved and saved[0] == key and 0 <= now - saved[1] < saved[3]:
                return copy.deepcopy(saved[2])
            try:
                from demand_baselines import read_view
                from model_insights import warm_evidence

                with read_view(self.optimizer.store) as view:
                    evidence = warm_evidence(
                        view, account, device, [REFERENCE_MODEL], now - REFERENCE_SECONDS, now, now, None
                    )
                value = gemma_reference((evidence.get(REFERENCE_MODEL) or {}).get('minutes'), now)
                self._reference = (key, now, value, REFERENCE_REFRESH_SECONDS)
            except Exception:
                log.exception('Gemma reference for the Model demand card failed')
                value = None
                self._reference = (key, now, None, REFERENCE_RETRY_SECONDS)
            return copy.deepcopy(value)

    def mac_reference(self, account, device, now):
        """collector.mac_reference for this Mac, cached REFERENCE_REFRESH_SECONDS like the gemma
        reference: one read of 14 days of ready minutes (7 for the ruler, 14 for its hourNormals),
        every model this Mac had ready, on its own read-only snapshot; None without an identity or
        after a failed read (retried in 2 min)."""
        if not account or not device:
            return None
        key = (account, device)
        with self._mac_reference_lock:
            saved = self._mac_reference
            if saved and saved[0] == key and 0 <= now - saved[1] < saved[3]:
                return copy.deepcopy(saved[2])
            try:
                from demand_baselines import read_view
                from model_insights import warm_evidence

                start = now - MAC_NORMAL_SECONDS
                with read_view(self.optimizer.store) as view:
                    ready = view.h.db.execute(
                        'SELECT DISTINCT model FROM opt_ready_minutes'
                        ' WHERE account=? AND device=? AND at>=? AND at<?',
                        (account, device, start, now),
                    )
                    models = [r[0] for r in ready if isinstance(r[0], str) and len(members(r[0])) == 1]
                    evidence = {}
                    if models:
                        evidence = warm_evidence(view, account, device, models, start, now, now, None)
                value = mac_reference(evidence, now)
                self._mac_reference = (key, now, value, REFERENCE_REFRESH_SECONDS)
            except Exception:
                log.exception('Mac reference for the Model demand card failed')
                # Keep the last good value for this Mac: the Pulse's scale and Model demand's
                # levels must not drop to the Gemma fallback for the 2 minutes until the retry.
                value = saved[2] if saved and saved[0] == key else None
                self._mac_reference = (key, now, value, REFERENCE_RETRY_SECONDS)
            return copy.deepcopy(value)

    def pulse_ruler(self, now):
        """The snapshot's pulse.ruler (collector.pulse_ruler) from the same caches as the Model
        demand card's (mac_reference, gemma_reference), never waiting on a read: the sample loop
        runs every second and a 14-day read takes ~0.5 s, so a stale or missing cache is refreshed
        on a thread of its own (one at a time) while the last values stand. None without an
        identity."""
        account, device = self.demand_identity()
        if not account or not device:
            return None
        key = (account, device)

        def held(saved):
            return saved[2] if saved and saved[0] == key else None

        def fresh(saved):
            return bool(saved and saved[0] == key and 0 <= now - saved[1] < saved[3])

        mac, gemma = self._mac_reference, self._reference
        if not (fresh(mac) and fresh(gemma)) and not self._ruler_refreshing:
            self._ruler_refreshing = True

            def refresh():
                try:
                    at = time.time()
                    self.mac_reference(account, device, at)
                    self.gemma_reference(account, device, at)
                    self._ruler_cell = self.hardware_class()
                    self._ruler_typicals = class_typicals(
                        self.class_zones(self._ruler_cell, at)
                    )
                except Exception:
                    log.exception('Pulse ruler refresh failed')
                finally:
                    self._ruler_refreshing = False

            try:
                threading.Thread(target=refresh, daemon=True, name='pulse-ruler').start()
            except Exception:
                log.exception('Pulse ruler refresh could not start')
                self._ruler_refreshing = False
        return pulse_ruler(
            held(mac), held(gemma), self._ruler_cell, now, self._ruler_typicals,
            self.pay_levels_view(),
        )

    def tiny_traffic(self, account, device, now):
        """tiny_jobs.summarize for this Mac's last hour of paid jobs; None without an identity
        or after a failed read (display only)."""
        try:
            return self.optimizer.store.tiny_jobs(account, device, now)
        except Exception:
            log.debug('tiny jobs read failed', exc_info=True)
            return None

    def pay_calibration(self, account, device, now):
        """This Mac's pay calibration (pay_calibration, R3) for the Manager's saved home."""
        with self.optimizer.lock:
            home = ((self.optimizer.state.get('manager') or {}).get('home') or {}).get('model')
        return self.optimizer.pay_calibration.current(account, device, home, now)

    def demand_identity(self):
        with self.optimizer.lock:
            live = self.optimizer.live or {}
            account = live.get('account', '')
            device = live.get('device', '')
        return (account, device) if account and account == self.account else ('', '')

    def demand_loop(self):
        while not self.stop.is_set():
            try:
                now = time.time()
                account, device = self.demand_identity()
                with self.optimizer.lock:
                    live = copy.deepcopy(self.optimizer.live) or {}
                    settings = copy.deepcopy(self.optimizer.state)
                    raw = copy.deepcopy(self.optimizer.raw)
                    fresh = 0 <= now - self.optimizer.discovery_at < 600
                if account and device:
                    candidates = self.optimizer.candidates({}, {}, live, settings) if fresh else []
                    eligible = [m['id'] for m in candidates if m['available']]
                    current = (
                        raw.get('advertised_models', [])
                        if live.get('provider', {}).get('tracking', {}).get('counting')
                        else []
                    )
                    self.demand_alerts.scan(account, device, eligible, current, now)
            except Exception:
                log.exception('Demand alert scan failed')
                # A missing/changed demand feed cannot stop independent collection.
                pass
            self.stop.wait(60)

    def opportunity_loop(self):
        while not self.stop.is_set():
            try:
                now = time.time()
                account, device = self.demand_identity()
                with self.optimizer.lock:
                    live = copy.deepcopy(self.optimizer.live) or {}
                    raw = copy.deepcopy(self.optimizer.raw) or {}
                    settings = copy.deepcopy(self.optimizer.state)
                    fresh = 0 <= now - self.optimizer.discovery_at < 600
                    tracking = self.optimizer.tracking(raw, now)
                if account and device and device_id(raw) == device:
                    available = (
                        [
                            m['id']
                            for m in self.optimizer.candidates({}, {}, live, settings)
                            if m['available']
                        ]
                        if fresh
                        else []
                    )
                    self.opportunity_lab.record(
                        account,
                        device,
                        now,
                        self.network.snapshot(),
                        raw.get('advertised_models', []),
                        tracking.get('counting'),
                        settings['mode'],
                        available,
                    )
                    try:
                        self.predictive_lab.record(account, device, now, available)
                    except Exception:
                        log.exception('Predictive lab record failed')
                        pass
                    try:
                        forecast_now = time.time()
                        signals = self.demand_alerts.snapshot(account, device, forecast_now)
                        self.earnings_forecast.record(
                            account,
                            device,
                            forecast_now,
                            {m['model']: m for m in signals['models']},
                        )
                    except Exception:
                        log.exception('Earnings forecast journal failed')
                        # This independent passive journal never affects controls or the original study.
                        pass
                    try:
                        # Phase 2 shadow estimator: logged and scored, never used to switch.
                        curve_now = time.time()
                        scan = self.demand_alerts.current(account, device, curve_now)
                        self.demand_curves.record(
                            account,
                            device,
                            curve_now,
                            {m['model']: m for m in scan['models']},
                            selection_key(raw.get('advertised_models')),
                            raw.get('started_at'),
                        )
                    except Exception:
                        log.exception('Shadow estimator journal failed')
                        pass
                    try:
                        # Pay summaries (anonymous usage data): weekly, only once agreed.
                        self.pay_sharing.tick()
                    except Exception:
                        log.exception('Pay summary sharing failed')
                        pass
                try:
                    # Daily reliability counts (anonymous usage data): yesterday's, once.
                    # Outside the optimizer's lock: its listener on the stats thread reads
                    # the Guardian's scope under that lock (reliability_mode).
                    self.reliability_counts.tick()
                except Exception:
                    log.exception('Reliability counts failed')
                    pass
            except Exception:
                log.exception('Opportunity loop failed')
                # Passive analysis must never interrupt collection or controls.
                pass
            self.stop.wait(60)

    def notification_loop(self):
        while not self.stop.is_set():
            try:
                now = time.time()
                account, device = self.demand_identity()
                with self.optimizer.lock:
                    raw = copy.deepcopy(self.optimizer.raw) or {}
                    busy = bool(
                        self.optimizer.state.get('pending')
                        or self.optimizer.state.get('requestedModel')
                    )
                    tracking = self.optimizer.tracking(raw, now)
                if account and device and device_id(raw) == device:
                    self.optimizer.switch_alerts.observe(account, device, raw, tracking, busy, now)
                    self.optimizer.switch_alerts.send_pending(
                        account, device, self.alerts.channel('modelSwitched'), now
                    )
                    self.optimizer.stall.send_pending(
                        account, device, self.alerts.channel('problems'), now
                    )
                    if self.sandbox_control is not None:  # a slot a repair did not free
                        self.sandbox_control.send_pending(
                            account, device, self.alerts.channel('problems'), now
                        )
                    pause = getattr(self.optimizer, 'pause_on_battery', None)
                    if pause is not None:  # a pause that could not be undone (guardian_pause)
                        pause.send_pending(account, device, self.alerts.channel('problems'), now)
                    self.alerts.tick(
                        account,
                        device,
                        now,
                        self.optimizer,
                        selection_key(raw.get('advertised_models')) if tracking.get('counting') else None,
                    )
                    try:
                        self.no_model.tick(
                            account, device, raw, now, self.optimizer, busy,
                            self.alerts.channel('problems'),
                        )
                    except Exception:
                        log.exception('No-model watch failed')  # never stops the other alerts
            except Exception:
                log.exception('Notification loop failed')
                # Independent of telemetry, the demand scanner and control loop.
                pass
            self.power_tick()
            self.update_notice()
            self.stop.wait(5)

    def update_notice(self):
        """Keep this Mac earning's one Mac notification after the update (guardian_modes), when
        the build has it."""
        notice = getattr(getattr(self.optimizer, 'guardian', None), 'update_notice', None)
        if notice is None:
            return
        try:
            notice(time.time(), self.alerts, getattr(self, 'whats_changed', None), self.account)
        except Exception:
            log.exception('Update notice failed')

    def power_tick(self):
        """Power and sleep readings and alerts (guardian_power.py), when the build has them.
        Runs without an account too: power, lid and sleep events are recorded regardless."""
        if self.power is None:
            return
        try:
            now = time.time()
            account, device = self.demand_identity()
            with self.optimizer.lock:
                raw = copy.deepcopy(self.optimizer.raw) or {}
            with self.lock:
                hardware = {k: self.hardware.get(k) for k in ('at', 'powerSource')}
            mine = account and device and device_id(raw) == device
            self.power.tick(now, hardware, raw, account if mine else '')
        except Exception:
            log.exception('Power check failed')

    def hardware_loop(self):
        # The helper can exit (crash, killed, sleep); without readings the optimizer
        # and stall recovery wait forever, so respawn it with a growing backoff.
        delay = 5
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                self.helper = subprocess.Popen(
                    [str(ROOT / 'telemetry')],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                for line in self.helper.stdout:
                    if self.stop.is_set():
                        break
                    try:
                        d = json.loads(line)
                        with self.lock:
                            self.hardware = d
                            self.hardware_at = time.time()
                        pause = getattr(self.optimizer, 'pause_on_battery', None)
                        if pause is not None and isinstance(d, dict):
                            pause.note_power(d.get('powerSource'))  # Pause on battery (private)
                        try:
                            account, device = self.demand_identity()
                            self.energy.observe(account, device, d, time.time())
                        except Exception:
                            # Reporting must not interrupt the hardware feed.
                            self.energy.previous = None
                    except (ValueError, TypeError):
                        pass
                try:
                    self.helper.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.helper.kill()
                code = self.helper.returncode
            except OSError as error:
                code = str(error)
            if self.stop.is_set():
                return
            # A helper that ran for a while earns a quick restart; one that keeps failing backs off to 5 minutes.
            delay = 5 if time.monotonic() - started > 300 else min(300, delay * 2)
            log.warning('Hardware telemetry helper exited (%s); restarting in %d s', code, delay)
            self.stop.wait(delay)

    def wait_for_login(self, delay, before):
        """Waits `delay` seconds, or less once the login file appears, goes or changes, so a
        `darkbloom login` is picked up within seconds whatever the backoff. Returns True
        when the collector is stopping."""
        path = self.home / '.darkbloom/auth_token'
        deadline = time.monotonic() + delay
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                return self.stop.is_set()
            if self.stop.wait(min(LOGIN_WATCH_SECONDS, left)):
                return True
            if login_signature(path) != before:
                return False

    def fetch_earnings(self, opener, login):
        """One account-earnings request with this Mac's Darkbloom login, taken into the ledger.
        Raises what earnings_loop handles (HTTPError, FileNotFoundError, ValueError, ...)."""
        token = login.read_text().strip()
        if not token or '\n' in token:
            raise ValueError('Invalid token format')
        request = urllib.request.Request(
            'https://api.darkbloom.dev/v1/provider/account-earnings?limit=1000',
            headers={
                'Authorization': 'Bearer ' + token,
                'Accept': 'application/json',
                'User-Agent': 'BloomDashboard/1.14',
            },
        )
        requested_at = time.time()
        with opener.open(request, timeout=15) as response:
            content = response.read(2 * 1024 * 1024 + 1)
            if len(content) > 2 * 1024 * 1024:
                raise ValueError('Response too large')
            raw = json.loads(content)
            self.accept_earnings(raw, time.time(), requested_at)

    def check_login(self):
        """For "Sign in to Darkbloom" (darkbloom_setup), before it signs an expired login out:
        one fresh earnings request now. 'rejected' (HTTP 401/403: Darkbloom refuses this
        login), 'ok' (it works: the earnings are taken and the notice clears), 'missing' (no
        login file) or None (couldn't tell: no network, another error). Never logs the token."""
        opener = urllib.request.build_opener(NoRedirect())
        try:
            self.fetch_earnings(opener, self.home / '.darkbloom/auth_token')
        except urllib.error.HTTPError as exc:
            return 'rejected' if exc.code in (401, 403) else None
        except FileNotFoundError:
            return 'missing'
        except Exception:
            return None
        return 'ok'

    def earnings_error_now(self):
        """The earnings notice's error now (None when earnings read fine)."""
        with self.lock:
            return (self.earnings or {}).get('error')

    def earnings_loop(self):
        opener = urllib.request.build_opener(NoRedirect())
        failures = 0
        login = self.home / '.darkbloom/auth_token'
        while not self.stop.is_set():
            delay = POLL_SECONDS
            # Taken before the read, so a sign-in during this attempt still ends the wait.
            before = login_signature(login)
            try:
                self.fetch_earnings(opener, login)
                failures = 0
            except urllib.error.HTTPError as exc:
                failures += 1
                delay = retry_delay(
                    failures,
                    exc.headers.get('Retry-After', '60' if exc.code == 429 else ''),
                    auth=exc.code in (401, 403),
                )
                self.earnings_error(
                    'Login expired. Sign in again using Darkbloom.'
                    if exc.code in (401, 403)
                    else f'Darkbloom returned HTTP {exc.code}; retrying automatically.',
                    'login'
                    if exc.code in (401, 403)
                    else 'darkbloom'
                    if 500 <= exc.code <= 599
                    else 'other',
                )
            except FileNotFoundError:
                failures += 1
                delay = min(MISSING_LOGIN_MAX_SECONDS, retry_delay(failures, auth=True))
                self.earnings_error(
                    'No Darkbloom login found. Sign in using Darkbloom on this Mac.', 'login'
                )
            except (ValueError, KeyError, TypeError):
                failures += 1
                delay = retry_delay(failures)
                self.earnings_error(
                    'The earnings response could not be read; retrying automatically.'
                )
            except Exception:
                log.exception('Earnings fetch failed')
                failures += 1
                delay = retry_delay(failures)
                self.earnings_error(
                    'Could not reach Darkbloom; retrying automatically.', 'no-reply'
                )
            if self.wait_for_login(delay, before):
                return

    def accept_earnings(self, raw, now, requested_at=None):
        if not isinstance(raw, dict):
            raise ValueError('Invalid earnings response')
        # Sandbox jobs and other pay that no model earned stay out of the credit ledgers
        # (earning_kinds): kept apart, and never able to fail the poll.
        ledger, extras = earning_kinds.split(raw.get('earnings'))
        rows = credit_rows(ledger)
        others = earning_kinds.extra_rows(extras, credit_epoch)
        d = earnings_snapshot(raw, now)
        account = raw.get('account_id', '')
        if not isinstance(account, str) or not account:
            raise ValueError('Missing earnings account')
        # The cache has no source timestamp; use a conservative TTL bound.
        requested_at = now if requested_at is None else requested_at
        as_of = min(
            now,
            max(
                requested_at - CACHE_SECONDS,
                max((r['at'] for r in rows if r['at'] <= now), default=0),
            ),
        )
        with self.lock:
            if account != self.account:
                self.optimizer.invalidate_reporting_identity()
                self.provider_reporting.reset()
                cached = self.history.cache('monitor:' + account)
                self.monitor = (
                    {**cached, 'status': 'stale'}
                    if cached
                    else {
                        'status': 'missing',
                        'updatedAt': None,
                        'coverageStartedAt': None,
                        'gaps': 0,
                        'hours': [],
                    }
                )
            # Read before the credits are saved: saving them moves the coverage and the lifetime total.
            before = (
                (self.earnings or {}).get('lifetime') if account == self.account else None,
                self.gap_lumps.coverage_end(account),
            )
            new_ids = self.history.save_credits(account, ledger, as_of)
            self.optimizer.store.credits(account, ledger, as_of)
            try:
                new_others = self.optimizer.store.other_credits(account, others)
            except Exception:
                log.exception('Other Darkbloom pay could not be saved')
                new_others = set()
            # The lifetime total counts every row, so the gap notice reads them all.
            self.gap_lumps.poll(
                account,
                rows + others,
                set(new_ids) | new_others,
                before[0],
                raw['total_micro_usd'],
                before[1],
                now,
            )
            self.pulse.ingest(account, rows, new_ids, now)
            self.history.cache('account', account)
            d.update(
                entries=d['entries'][:6],
                sourceAsOf=as_of,
                pollSeconds=POLL_SECONDS,
                revision=(self.earnings.get('revision', 0) + 1),
            )
            self.history.cache('earnings:' + account, d)
            self.account, self.earnings = account, d
            self.earnings_failure = None

    def earnings_error(self, message, kind='other'):
        """`kind`: 'darkbloom' (Darkbloom's API answered HTTP 5xx), 'no-reply' (no answer in
        time, or the connection failed), 'login' (none, or Darkbloom refused it) or 'other' (any
        other reply, or one BloomGauge couldn't read)."""
        with self.lock:
            failing, at = self.earnings_failure, time.time()
            self.earnings_failure = {
                'kind': kind,
                'since': failing['since'] if failing else at,
                # The latest failed attempt: Darkbloom's public API must have answered between
                # `since` and this, while earnings still failed (earnings_on_darkbloom).
                'last': at,
            }
            self.earnings = {
                **self.earnings,
                'status': 'stale' if self.earnings['updatedAt'] else 'missing',
                'error': message,
            }

    def traffic_models_history(self, start, end):
        """One /api/traffic-history answer (metric tokens, scope models) for the ceiling check; None
        before this Mac has a session."""
        with self.lock:
            session = ((self.snapshot or {}).get('traffic') or {}).get('sessionId')
            account = self.account
        if type(session) is not int or not account:
            return None
        return pulse_model_history(
            self.history,
            account,
            session,
            start,
            end,
            'traffic_intervals',
            lambda sid, step: self.traffic.rate_history(account, sid, start, end, 'tokens', bucket_seconds=step),
        )

    def expected_pay_inputs(self):
        """(Darkbloom's /v1/pricing, this Mac's network view) for expected_pay."""
        pricing = (self.network.snapshot('pricing') or {}).get('data')
        try:
            view = self.network_view.view()
        except Exception:
            view = None
        return pricing, view

    def group_estimate(self, raw, models, now):
        """Expected pay's estimate for models[0] (expected_source's shared snapshot, read at most
        once a minute), for End of day while this Mac has under 30 warm minutes on it."""
        device = device_id(raw)
        if not self.account or not device:
            return None
        rows = expected_source.gather(self.optimizer, self.account, device, models[:1], now)
        return (rows or {}).get(models[0])

    def shared_pay_hours(self, model):
        """What Macs of this type were paid per loaded hour on `model` (expected_pay.use_shared)."""
        return self.shared_pay.hours(shared_pay.cell_of(self.hardware), model)

    def shared_pay_spread(self, model):
        """The range around that figure the shared file measured for this Mac's chip: its (low,
        high) 3-hour range where it has one (Nov 2), else its x/÷, else None."""
        cell = shared_pay.cell_of(self.hardware)
        return self.shared_pay.range(cell, model) or self.shared_pay.spread(cell, model)

    def accuracy(self):
        """The accuracy card (/api/accuracy): BloomGauge's own scores for Macs like this one from
        the shared pay file (shared_pay.accuracy), with this Mac's type to name them by."""
        cell = shared_pay.cell_of(self.hardware)
        return {'cell': cell, 'score': self.shared_pay.accuracy(cell)}

    def network_counts(self, now=None):
        """What this Mac's shared data feeds (shared_pay.network) for the Privacy line, Overview,
        the estimate tags and the menu bar: plus whether this Mac shares (`sharing`) and whether an
        estimate here used the shared file in the counts' window (`selfUsed`, to leave this Mac out
        of "other Macs"). None without the counts."""
        cell = shared_pay.cell_of(self.hardware)
        counts = self.shared_pay.network(cell)
        if counts is None:
            return None
        now = time.time() if now is None else now
        used_at = expected_pay.shared_used_at
        chip, memory = cell.split('|')
        return {
            **counts,
            'chipName': chip,
            'memoryGb': int(memory),
            'sharing': self.activity_sharing.on(),
            'selfUsed': used_at is not None and now - used_at <= counts['hours'] * 3600,
        }

    def network_board_report(self, now):
        return network_board.report(self.network.snapshot('pricing') or None, self.history, now)

    def note_darkbloom_answer(self, key, data, at):
        """Network.listeners hook: one of Darkbloom's public endpoints answered."""
        self.darkbloom_answered_at = at

    def earnings_on_darkbloom(self, now=None):
        """True when the earnings feed fails on Darkbloom's side, not this Mac's or BloomGauge's
        (reports eafc8f… and four more, Oct 7 03:23 UTC: five Macs at once, Darkbloom down).
        Darkbloom's API answered with a server error; or the account request got no answer
        while Darkbloom's public API on the same host did after that began, so this Mac's
        internet works; or network_health sees a Darkbloom-wide problem. Never for a login
        (the person can fix it), nor a reply BloomGauge couldn't read on its own (a change in
        Darkbloom's answer is BloomGauge's to follow)."""
        failure = self.earnings_failure
        if not failure or failure['kind'] == 'login':
            return False
        if failure['kind'] == 'darkbloom':
            return True
        answered = self.darkbloom_answered_at
        # Only while an earnings attempt still failed: after this Mac's own outage ends, the
        # public API answers before the next (backed-off) earnings retry, and that's no proof.
        if (
            failure['kind'] == 'no-reply'
            and answered is not None
            and failure['since'] <= answered <= failure.get('last', failure['since'])
        ):
            return True
        try:
            # A Darkbloom-wide problem only: a model or cell incident says nothing about the
            # account's earnings request.
            outage = self.network_health.outage(now)
            return bool(outage and outage.get('scope') == 'network')
        except Exception:
            return False  # a notice must never stop collection

    def read_processes(self):
        try:
            result = subprocess.run(
                ['/bin/ps', '-axo', 'pid=,pcpu=,rss=,comm='],
                capture_output=True,
                text=True,
                timeout=3,
                check=True,
            )
            processes = []
            for line in result.stdout.splitlines():
                parts = line.strip().split(None, 3)
                if len(parts) != 4:
                    continue
                pid, cpu, rss, command = parts
                processes.append(
                    {
                        'pid': int(pid),
                        'name': os.path.basename(command),
                        'cpu': float(cpu),
                        'memoryGB': int(rss) * 1024 / GIB,
                    }
                )
            return processes
        except (OSError, ValueError, subprocess.SubprocessError):
            return []

    def activity_scope(self):
        """This collector's (account, device) for the hourly snapshots, or ('', '') while the
        provider roster has not named this Mac yet."""
        with self.optimizer.lock:
            live = self.optimizer.live or {}
            account, device = live.get('account', ''), live.get('device', '')
        return (account, device) if account and account == self.account else ('', '')

    def activity_context(self):
        """The Mac's chip family, memory, macOS major version and BloomGauge version for the hourly
        snapshot rows (the coarse, validated fields usage sharing already uses)."""
        try:
            meta = self.usage.metadata()
            with self.lock:
                memory = self.hardware.get('memoryTotalGB')
            return {
                'chip': meta['chipFamily'],
                'memory_gb': memory,
                'os_major': meta['osMajor'],
                'app_version': self.usage.version,
            }
        except Exception:
            return {}

    def sample_loop(self):
        count = 0
        while not self.stop.wait(next_sample_delay(time.time())):
            now = time.time()
            if count % PROCESS_READ_EVERY == 0:
                self.processes = self.read_processes()
            count += 1
            try:
                self.collect(now)
                self.discovery.observe()
                account, device = self.demand_identity()
                snapshot = self.reputation.snapshot(now)
                self.concurrency_history.observe(account, device, snapshot, now)
                self.ttft_history.observe_mac(snapshot, now)
            except Exception:
                log.exception('Reputation/concurrency snapshot failed')
                # Keep the last snapshot so its timestamp clearly becomes stale.
                pass

    def collect(self, now):
        # Account, base ledger, session and new-credit overlay must be published
        # together, even if an earnings response arrives during collection.
        with self.lock:
            self.collect_locked(now)

    def collect_locked(self, now):
        daemon = {}
        tracking = self.optimizer.tracking(daemon, now)
        provider = {
            'online': False,
            'starting': False,
            'active': False,
            'model': '',
            'version': '',
            'sessionTokens': None,
            'sessionJobs': None,
            'uptime': None,
            'tokensPerSecond': None,
            'memoryGB': None,
        }
        written = None
        try:
            d = read_json(self.home / '.darkbloom/daemon-state.json')
            daemon = d
            written = d.get('written_at', 0)
            # 0.9.10's startup preload refreshes the file every 30 s: starting, not stopped.
            online = state_fresh(d, now)
            stats = d.get('stats', {})
            tokens = stats.get('tokens_generated')
            tracking = self.optimizer.tracking(d, now)
            if len(observed_models(d.get('advertised_models'))) > 2:
                with self.optimizer.lock:
                    pending = bool(
                        self.optimizer.state.get('pending')
                        or self.optimizer.warmup.get('status') == 'warming'
                    )
                    roster_provider = self.optimizer.reporting_identity(d, now, self.account)
                    tracking = self.provider_reporting.observe(
                        self.account,
                        d,
                        now,
                        bool(roster_provider),
                        pending,
                        roster_provider,
                        self.optimizer.reporting_roster.routed if roster_provider else None,
                    )
            else:
                self.provider_reporting.reset()
                self.optimizer.invalidate_reporting_identity()
            provider.update(
                online=online,
                starting=online and preloading(d) and (d.get('trust') or {}).get('status') != 'online',
                active=online and bool(d.get('inference_active')),
                model=d.get('current_model', ''),
                version=d.get('version', ''),
                sessionTokens=tokens,
                sessionJobs=stats.get('requests_served'),
                uptime=max(0, now - d['started_at']) if online else None,
                memoryGB=d.get('capacity', {}).get('gpu_memory_active_gb'),
            )
            current = {
                'at': written,
                'tokens': tokens,
                'session': (
                    d.get('started_at'),
                    d.get('pid'),
                    tuple(sorted(d.get('advertised_models', []))),
                    tracking.get('verifiedAt'),
                ),
            }
            if online and (tracking['counting'] or tracking.get('serving')) and finite(tokens):
                if not self.previous or written != self.previous['at']:
                    provider['tokensPerSecond'] = counter_rate(self.previous, current, now)
                    self.previous = current
                elif self.snapshot and self.snapshot['provider']['online']:
                    provider['tokensPerSecond'] = self.snapshot['provider']['tokensPerSecond']
            else:
                self.previous = None
        except (OSError, ValueError, KeyError, TypeError):
            self.previous = None
            self.provider_reporting.reset()
            self.optimizer.invalidate_reporting_identity()
        session = self.sessions.observe(self.account, daemon, now, tracking)
        provider['session'] = session
        performance = (session or {}).get('performance') or {}
        provider['sessionJobs'] = performance.get('requests')
        provider['sessionTokens'] = performance.get('tokens')
        provider['uptime'] = performance.get('seconds')
        if not session or session['status'] != 'active':
            self.provider_reporting.reset()
            self.optimizer.invalidate_reporting_identity()
            tracking = {
                **tracking,
                'counting': False,
                'serving': False,
                'status': 'paused',
                'detail': 'Statistics paused · waiting for a verified active service.',
            }
            provider['tokensPerSecond'] = None
            self.previous = None
        provider['tracking'] = tracking
        # Darkbloom Autopilot: journals its changes; {enrolled, phase} for the reporting block.
        autopilot_reading = self.autopilot.observe(daemon, now)
        if len(observed_models(daemon.get('advertised_models'))) > 2:
            with self.optimizer.lock:
                local, listed_at = self.optimizer.local, self.optimizer.discovery_at
            provider['multiModelReporting'] = {
                'at': now,
                'sessionId': (session or {}).get('id'),
                'models': observed_models(daemon.get('advertised_models')),
                'managedBy': 'darkbloom',
                'counting': tracking['counting'],
                'detail': tracking['detail'],
                'automationSupported': False,
                # Removed with `darkbloom models remove`, still offered until Darkbloom restarts.
                'offeredNotDownloaded': offered_not_downloaded(
                    daemon.get('advertised_models'),
                    local,
                    listed_at,
                    (session or {}).get('startedAt'),
                ),
                # An enrolled Mac offers every downloaded model (Darkbloom Autopilot).
                'autopilot': autopilot_reading,
            }
        if session and session['status'] == 'ended':
            provider.update(online=False, active=False, tokensPerSecond=None)
            self.previous = None
        try:
            path = self.home / 'Library/Application Support/Darkbloom Monitor/activity-history.json'
            if self.monitor_reader is None or self.monitor_reader.path != path:
                self.monitor_reader = MonitorReader(path)
            monitor = self.monitor_reader.read(now)
            monitor_account = monitor.get('_account', '')
            if self.account and self.account != monitor_account:
                monitor = {
                    'status': 'missing',
                    'updatedAt': None,
                    'coverageStartedAt': None,
                    'gaps': 0,
                    'hours': [],
                }
            elif monitor['updatedAt'] != self.monitor['updatedAt'] or monitor.get(
                '_recentEarningIDs'
            ) != self.monitor.get('_recentEarningIDs'):
                monitor = self.history.save_monitor(monitor_account, monitor)
            else:
                monitor = {**self.monitor, 'status': monitor['status']}
            self.monitor = monitor
        except (OSError, ValueError, KeyError, TypeError):
            monitor = {
                **self.monitor,
                'status': 'stale' if self.monitor['updatedAt'] else 'missing',
            }
        with self.lock:
            hardware = copy.deepcopy(self.hardware)
            gpu = {r['pid']: r.get('gpu') for r in hardware.pop('gpuProcesses', [])}
            # Only a problem report reads the power-key survey; the pages poll this every second.
            hardware.pop('powerSurvey', None)
            procs = [{**p, 'gpu': gpu.get(p['pid'])} for p in self.processes]
            leaders = (
                sorted(procs, key=lambda p: p.get('gpu') or 0, reverse=True)[:20]
                + sorted(procs, key=lambda p: p['cpu'], reverse=True)[:20]
            )
            hardware['processes'] = list({p['pid']: p for p in leaders}.values())
            hw_fresh = now - self.hardware_at < 12
            if not hw_fresh:
                for key in [
                    'cpuPercent',
                    'gpuPercent',
                    'cpuTemp',
                    'gpuTemp',
                    'memoryUsedGB',
                    'memoryAvailableGB',
                    'cachedFilesGB',
                    'purgeableGB',
                    'compressedGB',
                    'swapGB',
                ]:
                    hardware[key] = None
                hardware['fanRPM'] = []
                hardware['thermal'] = 'Unavailable'
            serving = daemon if provider['online'] else {}
            provider['servingNow'] = serving_now.view(
                serving,
                self.observe_serving(serving, gpu if hw_fresh else None, now),
                now,
                hardware.get('systemWatts') if hw_fresh else None,
                auto=getattr(self.optimizer, 'auto_force', None),
            )
            earnings = copy.deepcopy(self.earnings)
            monitor = self.pulse.monitor_snapshot(monitor, self.account, earnings, now)
            hours = monitor.get('hours')
            if hours is not self.hours_list:
                if hours != self.hours_list:
                    self.hours_serial += 1
                self.hours_list = hours
            monitor['hoursRevision'] = f'{self.hours_epoch}.{self.hours_serial}'
            if (
                earnings['status'] != 'ok'
                and monitor.get('liveCredits', {}).get('status') == 'synced'
            ):
                monitor['liveCredits']['status'] = 'stale'
                monitor['status'] = 'stale'
            self.history.save_sample(now, provider, hardware)
            forecast_source = (
                monitor.get('revision', monitor.get('updatedAt')),
                monitor.get('status'),
                earnings.get('updatedAt'),
                earnings.get('status'),
                self.account,
                tuple(daemon.get('advertised_models', [])),
            )
            inputs_key = (*forecast_source, int(now // 15), hour_start(now))
            if inputs_key != self.forecast_inputs_key:
                self.forecast_minutes, self.forecast_recent = self.history.forecast_inputs(
                    self.account,
                    hour_start(now),
                    now,
                    monitor.get('observedAt') or monitor.get('updatedAt'),
                )
                self.forecast_inputs_key = inputs_key
            if (
                not self.forecast
                or forecast_source != self.forecast_source
                or now - self.forecast['at'] >= 1
                or self.forecast['hourStart'] != hour_start(now)
                or provider['online'] != (self.snapshot or {}).get('provider', {}).get('online')
            ):
                self.forecast = forecast(
                    now, monitor, provider, self.forecast_minutes, self.forecast_recent
                )
                self.forecast['modelProjection'] = self.model_projection.estimate(
                    self.account, daemon, provider, monitor, earnings, now,
                    group=lambda models: self.group_estimate(daemon, models, now),
                )
                self.forecast_source = forecast_source
            self.samples.append(
                {
                    'at': now,
                    'tokensPerSecond': provider['tokensPerSecond'],
                    'cpuPercent': hardware.get('cpuPercent'),
                    'gpuPercent': hardware.get('gpuPercent'),
                }
            )
            pulse = self.pulse.snapshot(
                self.account, daemon, session, earnings, self.reputation_identity(now, daemon), now
            )
            try:
                pulse['demand'] = self.pulse_demand.snapshot(pulse.get('models') or [], now)
            except Exception:
                pulse['demand'] = None  # An overlay must never stop collection.
            try:
                # "Macs like yours": public per-cell rates (network_evidence.py), cached 60 s.
                pulse['peers'] = self.network_evidence.benchmark(now)
            except Exception:
                pulse['peers'] = None
            try:
                # The meter's and hour graph's money ruler (beta 57): this Mac's own last 7 days,
                # every model, the same hours as Model demand's pay zones; refreshed off-thread.
                pulse['ruler'] = self.pulse_ruler(now)
            except Exception:
                pulse['ruler'] = None  # An overlay must never stop collection.
            if provider.get('multiModelReporting'):
                pulse['reporting'] = provider['multiModelReporting']
                pulse['detail'] = tracking['detail']
                pulse['baseline'] = {
                    **pulse['baseline'],
                    'detail': 'Model history for sets of three or more models isn’t kept yet. The meter still reads your Mac’s own scale; live income and traffic are measured for this Mac.',
                }
            self.pulse.record_rate(self.account, pulse)
            traffic = self.traffic.observe(self.account, daemon, session, tracking, now)
            try:
                network_health = self.network_health.view(now, mac_working(traffic))
            except Exception:
                log.exception('Network health view failed')
                network_health = None  # A notice must never stop collection.
            try:
                with self.optimizer.lock:
                    local_rows = list(self.optimizer.local or ())
                darkbloom_card_view = self.darkbloom_card.observe(
                    daemon, provider['online'], local_rows, now
                )
            except Exception:
                log.exception('Darkbloom setup view failed')
                darkbloom_card_view = None  # The card must never stop collection.
            self.snapshot = {
                'at': now,
                'deviceName': self.machines.name,
                'hardware': hardware,
                'provider': provider,
                # darkbloomSide: the feed fails on Darkbloom's side (earnings_on_darkbloom), so the
                # page says so and raises no BloomGauge problem report for it (app/page.tsx).
                'earnings': {**earnings, 'darkbloomSide': self.earnings_on_darkbloom(now)},
                'monitor': monitor,
                'forecast': self.forecast,
                'pulse': pulse,
                'traffic': traffic,
                'networkHealth': network_health,
                'darkbloomSetup': darkbloom_card_view,
                'samples': [s for s in self.samples if s['at'] >= now - 900],
                'sources': [
                    {
                        'name': 'Darkbloom earnings',
                        'status': earnings['status'],
                        'detail': 'Confirmed credits · 20s sync / upstream cache · 1s display',
                        'updatedAt': earnings['updatedAt'],
                    },
                    {
                        'name': monitor.get('source', 'Darkbloom Monitor'),
                        'status': monitor['status'],
                        'detail': 'Confirmed hourly credits and model breakdown',
                        'updatedAt': monitor['updatedAt'],
                    },
                    {
                        'name': 'Darkbloom provider',
                        'status': 'ok' if provider['online'] else 'stale',
                        'detail': 'Provider counters · source updates about every 3 seconds',
                        'updatedAt': written,
                    },
                    {
                        # Current without temperatures: some chips' sensor keys are unknown to
                        # the helper, and macOS's thermal state is the heat guard there.
                        'name': 'macOS hardware',
                        'status': 'ok' if hw_fresh and hardware_current(hardware) else 'missing',
                        'detail': (
                            'One-second samples · CPU, GPU, memory & temperature sensors'
                            if not hw_fresh or chip_temperatures(hardware)
                            else 'One-second samples · temperatures not available on this Mac; '
                            'macOS thermal pressure guards heat'
                        ),
                        'updatedAt': self.hardware_at or None,
                    },
                ],
            }
        self.optimizer.observe(self.account, daemon, self.snapshot)

    def keep_serving_spell(self, spell, now):
        """Save the request in flight (serving_now.export) in the optimizer's state so the next app
        start finds its clock: at most once a minute, only for one that has run 2 minutes (a busy
        Mac's short requests are not worth a write), and cleared when it ends."""
        if spell is None or spell.get('basis') != 'exact':
            if self.serving_kept is not None:
                self.serving_kept = None
                with self.optimizer.lock:
                    self.optimizer.state.pop('servingSpell', None)
                    self.optimizer.save()
            return
        if now - spell['since'] < 120 or now - self.serving_kept_at < 60:
            return
        kept = self.serving_now.export()
        if kept is None or kept == self.serving_kept:
            return
        self.serving_kept, self.serving_kept_at = kept, now
        with self.optimizer.lock:
            self.optimizer.state['servingSpell'] = kept
            self.optimizer.save()

    def observe_serving(self, raw, gpu, now):
        """The request Darkbloom is working on (serving_now.py), for the restart guards.
        BloomGauge's own requests (a warm-up, the stall ladder's test request) are no progress."""
        try:
            with self.optimizer.lock:
                own = (self.optimizer.warmup or {}).get('status') == 'warming'
            stall = getattr(self.optimizer, 'stall', None)
            own_request = getattr(stall, 'own_request', None)
            nudging, ended = own_request() if callable(own_request) else (False, None)
            own = own or nudging is True
            spell = self.serving_now.observe(raw, gpu, now, own=own, own_ended_at=ended)
            self.keep_serving_spell(spell, now)
            return spell
        except Exception:
            if not getattr(self, 'serving_now_failed', False):  # once: this runs every second
                self.serving_now_failed = True
                log.exception('Serving-now reading failed')
            return None

    def close(self):
        if getattr(self, 'outside_alarm', None) is not None:
            try:  # the last check-in says why this Mac goes quiet (bounded: FINAL_JOIN)
                self.outside_alarm.final()
            except Exception:  # never in the way of the rest of Quit and the final save
                log.exception('Outside alarm final check-in failed')
        self.stop.set()
        if getattr(self, 'setup_counts', None) is not None:
            self.setup_counts.close()
        if getattr(self, 'feature_counts', None) is not None:
            self.feature_counts.close()
        if getattr(self, 'reliability_counts', None) is not None:
            self.reliability_counts.close()
        if getattr(self, 'darkbloom_setup', None) is not None:
            self.darkbloom_setup.close()  # its login and download stop; they resume next launch
        if getattr(self, 'guardian_shadow', None) is not None:
            try:  # G11's batched log rows, as final() above: never in the way of the rest
                self.guardian_shadow.flush(final=True)
            except Exception:
                log.exception('Shadow loop final save failed')
        self.support_reports.close()
        if getattr(self, 'browser_view', None) is not None:
            self.browser_view.close()
        self.usage.close()
        self.discovery.close()
        self.machines.close()
        if self.helper and self.helper.poll() is None:
            self.helper.terminate()
            try:
                self.helper.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.helper.kill()


class ThreadingHTTPServer(http.server.ThreadingHTTPServer):
    """Both listeners: the Mac's dashboard (8765) and the phone's (8766).

    The phone page asks for a dozen or more readings at once, and Tailscale Serve opens a new
    connection to the phone listener for each (the answers are HTTP/1.0, so none is reused).
    Python's default queue holds only 5 connections waiting to be accepted, and macOS resets
    the rest at once: Serve answered those readings with a bare 502 and nothing reached
    bloom.log (Oct 1 20:10, 11 resets in one millisecond in Tailscale's log; "Demand history is
    unavailable (502)" on the phone). 128 is the most macOS allows (kern.ipc.somaxconn)."""

    request_queue_size = 128

    def handle_error(self, request, client_address):
        """A request that failed outside its route's own error handling closes unanswered (a
        502 on the phone): its traceback goes to bloom.log, at most once a minute, instead of
        to the stderr the app discards."""
        held = request_notes.allow('unanswered')
        if held is not None:
            log.error(
                'A request closed without an answer%s.',
                f' ({held} more since the last note)' if held else '',
                exc_info=True,
            )


# Dashboard routes that save a setting: a POST to one writes setting.change (bloom_events) with
# the route as its name and whether it was taken (a 2xx answer; a refused 401 or 403 writes
# nothing). Which setting only, never its value. Not routes the app calls on its own: the Swift
# shell polls /api/notifications/native every 15 s, and the page flushes /api/feature-counts and
# /api/setup-counts as counters (1.65 logged ~140 setting.change an hour per Mac from the poll).
SETTING_ROUTES = frozenset(
    (
        '/api/switch-rules',
        '/api/switch-rules/week',
        '/api/model-slots',
        '/api/notifications',
        '/api/demand-alerts/notifications',
        '/api/browser-view',
        '/api/remote',
        '/api/nudge-key',
        agent_access.PATH,
        '/api/energy/tariff',
        '/api/guardian/alarm',
        '/api/usage',
        '/api/pay-sharing',
        '/api/machines',
    )
)


class Handler(BaseHTTPRequestHandler):
    collector = None
    static_root = None
    dev = False
    remote = None
    # Per-launch secret the app window sends as an HttpOnly cookie (BLOOM_SESSION_TOKEN).
    # Empty (development, tests) means not enforced.
    session_token = ''
    # (what, model) of an agent change this POST carries (agent_access), logged with its answer
    agent_request = None
    # The hourly-limit entry that change was counted under, given back if it is refused (#9)
    agent_charge = None
    agent_answer = None  # the JSON a route answered with, for agent_access.refused

    def send_response(self, code, message=None):
        if self.command == 'POST':
            if self.agent_charge is not None:
                charge, self.agent_charge = self.agent_charge, None
                if agent_access.refused(code, getattr(self, 'agent_answer', None)):
                    self.collector.agent_access.refund(charge)
            self.agent_answer = None
            if self.agent_request is not None:
                what, model = self.agent_request
                self.agent_request = None
                agent_access.answered(what, model, code)
            try:
                path = urlsplit(self.path).path
                # 401 and 403 are refused access, not a setting someone tried to save
                if path in SETTING_ROUTES and code not in (401, 403):
                    bloom_events.emit(
                        'setting.change',
                        name=path[len('/api/') :].replace('/', '-'),
                        result='ok' if 200 <= code < 300 else 'failed',
                    )
            except Exception:
                pass  # log-only
        super().send_response(code, message)

    NATIVE_ROUTES = (
        '/api/reputation/native',
        '/api/update/native',
        '/api/notifications/native',
        app_restart.NATIVE_PATH,
    )

    def session_ok(self):
        """Changes on the Mac listener need the app window's cookie, so other local
        programs and accounts can read the dashboard but not change anything. The
        phone listener has its own Tailscale identity check; native routes use
        X-Bloom-Native."""
        if (
            self.remote_view
            or not self.session_token
            or urlsplit(self.path).path in self.NATIVE_ROUTES
        ):
            return True
        try:
            cookies = http.cookies.SimpleCookie(self.headers.get('Cookie', ''))
        except http.cookies.CookieError:
            return False
        supplied = cookies.get('bloom_session')
        return bool(supplied) and hmac.compare_digest(
            supplied.value.encode(), self.session_token.encode()
        )

    def session_refused(self):
        log.warning(
            'Refused a change without the app session cookie: %s %s',
            self.command,
            urlsplit(self.path).path,
        )
        self.respond_json(
            {'status': 'session', 'error': 'Open BloomGauge on this Mac to change settings.'}, 403
        )

    remote_view = False
    setup_preview = False

    def log_message(self, *args):
        pass

    def parse_request(self):
        if not super().parse_request():
            return False
        if self.remote_view:
            # Tailscale Serve adds the phone secret to every path; a local program that
            # connects to the phone listener directly doesn't know it.
            path = self.remote.phone_path(self.path) if self.remote else None
            if path is None:
                self.send_error(404)
                return False
            self.path = path
        return True

    def permitted(self):
        if self.remote_view:
            path = urlsplit(self.path).path
            if not self.remote or not self.remote.authorize(self.headers, path):
                return False
            origin = self.headers.get('Origin')
            if origin and origin != 'https://' + self.headers.get('Host', ''):
                return self.remote.refused(path, 'another site’s Origin')
        else:
            # Serve may only target the separate, identity-gated listener.
            if any(k.lower().startswith(('tailscale-', 'x-forwarded-')) for k in self.headers):
                return False
            allowed = {
                f'127.0.0.1:{self.server.server_port}',
                f'localhost:{self.server.server_port}',
            }
            if self.dev:
                allowed.update({'127.0.0.1:5173', 'localhost:5173'})
            if self.headers.get_all('Host', []) not in [[h] for h in allowed]:
                return False
            origin = self.headers.get('Origin')
            if origin and origin not in {'http://' + h for h in allowed}:
                return False
        if self.headers.get('Sec-Fetch-Site') == 'cross-site':
            # Opening the dashboard from a message/bookmark is safe; cross-site API reads are not.
            if not (
                self.command == 'GET'
                and urlsplit(self.path).path == '/'
                and self.headers.get('Sec-Fetch-Mode') == 'navigate'
            ):
                if self.remote_view:
                    return self.remote.refused(urlsplit(self.path).path, 'a cross-site request')
                return False
        return True

    def small_json(self, limit):
        """A JSON object body of at most `limit` bytes (one Content-Length, no chunking)."""
        lengths = self.headers.get_all('Content-Length', [])
        if len(lengths) != 1:
            raise ValueError('Invalid request.')
        size = int(lengths[0])
        if (
            not 0 < size <= limit
            or self.headers.get_all('Content-Type', []) != ['application/json']
            or self.headers.get_all('Transfer-Encoding', [])
        ):
            raise ValueError('Invalid request.')
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError('Invalid request.')
        return data

    def respond_refusal(self, error):
        """A refused model or optimizer command. One refused only because another change is
        running (manager.Busy) is 409 with code 'busy': the page shows what to wait for and
        doesn't report it as a problem. Darkbloom Autopilot's refusals (nothing sent) are 409
        with their code, so the page offers its choice (AUTOPILOT_CODES). Everything else
        stays a 400."""
        code = getattr(error, 'code', None)
        payload = autopilot_payload(error)  # S1a's user-path refusals: ValueErrors with payload()
        if payload is not None:
            self.respond_json(payload, 409)
        elif code == 'busy':
            self.respond_json({'error': str(error), 'code': 'busy'}, 409)
        elif code in AUTOPILOT_CODES:
            self.respond_json(autopilot_refusal(error), 409)
        else:
            self.respond_json({'error': str(error)}, 400)

    def respond_json(self, data, status=200):
        body = json.dumps(data, allow_nan=False).encode()
        self.agent_answer = data  # read by send_response for an agent change (#9)
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_body(body)

    def send_body(self, body):
        accepts = [part.strip() for part in self.headers.get('Accept-Encoding', '').split(',')]
        if len(body) > 1024 and 'gzip' in accepts:
            body = gzip.compress(body, compresslevel=3)
            self.send_header('Content-Encoding', 'gzip')
        self.send_header('Vary', 'Accept-Encoding')
        self.send_header('Content-Length', str(len(body)))
        try:
            self.end_headers()
            self.wfile.write(body)
        except CLIENT_GONE as error:
            # Not a failure of the request: a route's error handler must not log it as one.
            self.client_gone(error)

    def client_gone(self, error, answering=True):
        """The browser went away before the answer was sent (a phone locked or switched apps):
        one short line, no traceback, at most once a minute."""
        self.close_connection = True
        held = request_notes.allow('client gone')
        if held is None:
            return
        log.info(
            'The %s closed the connection%s (%s)%s.',
            'phone' if self.remote_view else 'browser',
            f' before {self.command} {urlsplit(self.path).path[:120]} was answered'
            if answering
            else '',
            type(error).__name__,
            f' ({held} more since the last note)' if held else '',
        )

    def handle(self):
        # Anywhere else (reading the request, send_error): not always mid-request, so no path.
        try:
            super().handle()
        except CLIENT_GONE as error:
            self.client_gone(error, answering=False)

    def request_failed(self, path, error):
        """A read failed on this Mac: logged with its traceback at most once a minute per
        endpoint, then answered with a 503 the page retries (not a dropped connection, which
        Tailscale Serve turns into a bare 502 on the phone)."""
        if isinstance(error, CLIENT_GONE):
            self.client_gone(error)
            return
        if request_notes.allow(path) is not None:
            log.error('Request failed: %s', path, exc_info=error)
        self.respond_json(
            {'error': 'This reading is unavailable on the Mac right now.', 'retry': True}, 503
        )

    def do_POST(self):
        # Guardian's outside alarm: its lifecycle and settings routes check their own access.
        if guardian_heartbeat is not None and guardian_heartbeat.handle_post(self):
            return
        if guardian_heartbeat is None and urlsplit(self.path).path == '/api/lifecycle/native':
            # The Swift app's sleep, wake and quit notices, for offline notices this build
            # doesn't have: nothing to do, and nothing to log (not a refused change).
            self.send_error(404)
            return
        self.agent_request = None
        self.agent_charge = None
        # The app's own Test my Mac (menu bar) carries its native token instead of the cookie.
        if not self.session_ok() and not nudge_key.native_ok(self):
            # Settings › Let your agent make changes: the owner's agent key stands in for the
            # cookie, for its few changes only (agent_access.ALLOWED), within its hourly limits.
            agent = agent_access.request(self)
            if agent is None:
                self.session_refused()
                return
            charge = self.collector.agent_access.admit(agent[0])
            if charge is None:
                minutes = self.collector.agent_access.resets_in(agent[0])
                self.agent_request = agent
                self.respond_json(
                    {
                        'error': 'Agents can switch models or restart Darkbloom at most '
                        f'{agent_access.CHANGES_PER_HOUR} times an hour, and change the Manager '
                        f'at most {agent_access.SETTINGS_PER_HOUR} times. Try again in about '
                        f'{minutes} min.',
                        'retryAfterMinutes': minutes,
                    },
                    429,
                )
                return
            self.agent_request = agent
            self.agent_charge = charge if isinstance(charge, tuple) else None
        if agent_access.handle_post(self):  # the window only; its cookie was checked above
            return
        if urlsplit(self.path).path == '/api/support/auto':
            origins = self.headers.get_all('Origin', [])
            if (
                not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['support']
                or len(origins) > 1
                or (self.remote_view and origins != ['https://' + self.headers.get('Host', '')])
            ):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 64 or self.headers.get_all('Content-Type', []) != [
                    'application/json'
                ]:
                    raise ValueError('Invalid support request.')
                data = support_loads(self.rfile.read(size))
                # Like the other consents, opting in happens on the Mac; the phone may only turn it off.
                if (
                    self.remote_view
                    and isinstance(data, dict)
                    and data.get('autoSend') is not False
                ):
                    self.respond_json(
                        {'status': 'mac_only', 'error': 'Turn this on in BloomGauge on your Mac.'},
                        403,
                    )
                    return
                self.respond_json(self.collector.support_reports.set_auto(data))
            except (ValueError, TypeError, UnicodeError):
                self.respond_json({'error': 'Choose whether to send reports automatically.'}, 400)
            return
        if urlsplit(self.path).path in ('/api/support/preview', '/api/support/send'):
            origins = self.headers.get_all('Origin', [])
            if (
                not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['support']
                or len(origins) > 1
                or (self.remote_view and origins != ['https://' + self.headers.get('Host', '')])
            ):
                self.send_error(403)
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if (
                    len(lengths) != 1
                    or len(lengths[0]) > 5
                    or not lengths[0].isascii()
                    or not lengths[0].isdigit()
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get_all('Transfer-Encoding', [])
                ):
                    raise ValueError('Invalid support request.')
                sending = urlsplit(self.path).path == '/api/support/send'
                size = int(lengths[0])
                if not 0 < size <= (256 if sending else SUPPORT_MAX_BYTES):
                    raise ValueError('Invalid support request.')
                data = support_loads(self.rfile.read(size))
                if sending:
                    result = self.collector.support_reports.send(
                        data, self.remote_view, preview_only=self.setup_preview
                    )
                else:
                    result = self.collector.support_reports.preview(data, self.remote_view)
                self.respond_json(result)
            except SupportError as error:
                self.respond_json(error.response, error.http_status)
            except (ValueError, TypeError, UnicodeError):
                self.respond_json({'error': 'Review the report fields and try again.'}, 400)
            except Exception:
                self.respond_json(
                    {'error': 'The report is unavailable. Try again or use the support links.'}, 503
                )
            return
        if urlsplit(self.path).path == '/api/update/native':
            token = self.collector.reputation.native_token
            supplied = self.headers.get_all('X-Bloom-Native', [])
            if (
                self.remote_view
                or not self.permitted()
                or not token
                or len(supplied) != 1
                or not hmac.compare_digest(supplied[0].encode(), token.encode())
                or self.headers.get_all('X-Bloom-Action', []) != ['update']
            ):
                self.send_error(403)
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if len(lengths) != 1:
                    raise ValueError('Invalid request.')
                size = int(lengths[0])
                if (
                    not 0 < size <= 256
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get_all('Transfer-Encoding', [])
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                if type(data) is dict and data.get('action') == 'state':
                    # The app's own update state, kept for problem reports; reserves nothing.
                    result = self.collector.update_state.receive(data)
                else:
                    result = self.collector.optimizer.update_guard.action(data)
                self.respond_json(result)
            except UpdateBlocked as error:
                self.respond_json(
                    {'ready': False, 'reason': error.reason, 'detail': str(error)}, 409
                )
            except (ValueError, TypeError):
                self.respond_json({'ready': False, 'error': 'Invalid update request.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {
                        'ready': False,
                        'error': 'Update readiness could not be verified. Try again shortly.',
                    },
                    503,
                )
            return
        if urlsplit(self.path).path == '/api/notifications/native':
            # The Swift app's notification relay: fetch queued Mac alerts, confirm posted ones.
            token = self.collector.reputation.native_token
            supplied = self.headers.get_all('X-Bloom-Native', [])
            if (
                self.remote_view
                or not self.permitted()
                or not token
                or len(supplied) != 1
                or not hmac.compare_digest(supplied[0].encode(), token.encode())
                or self.headers.get_all('X-Bloom-Action', []) != ['notifications']
            ):
                self.send_error(403)
                return
            try:
                data = self.small_json(4096)
                if data.get('action') == 'poll' and set(data) <= {'action', 'permission'}:
                    result = self.collector.alerts.poll(
                        self.collector.account, data.get('permission')
                    )
                    # The menu bar glance rides on this poll: no timer or request of its own.
                    result['glance'] = menubar_glance.for_collector(self.collector, time.time())
                elif (
                    data.get('action') == 'ack'
                    and set(data) == {'action', 'ids'}
                    and isinstance(data['ids'], list)
                    and len(data['ids']) <= 20
                    and all(
                        isinstance(i, str) and re.fullmatch(r'[a-f0-9]{32}', i) for i in data['ids']
                    )
                ):
                    result = self.collector.alerts.ack(data['ids'])
                else:
                    raise ValueError('Invalid request.')
                self.respond_json(result)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Invalid notification request.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Notifications are unavailable.'}, 503)
            return
        if self.setup_preview and urlsplit(self.path).path not in (
            '/api/setup',
            '/api/energy/tariff',
            '/api/diagnostics/preview',
            '/api/machines',
            '/api/usage',
        ):
            self.send_error(403)
            return
        if darkbloom_setup.handle_post(self):  # Mac-only; own action headers
            return
        if nudge_key.handle_post(self):  # Mac-only; own action header
            return
        if feature_counts.handle_post(self):  # Mac and phone; own action header
            return
        if browser_view.handle_post(self):  # Mac-only; own action header
            return
        if model_slots.handle_post(self):  # Mac or owner's phone; own action header
            return
        if sandbox_control.handle_post(self):  # Mac; the phone only pauses and resumes
            return
        if switch_rules.handle_post(self):  # Mac or owner's phone; own action header
            return
        if app_restart.handle_post(self):  # Mac, owner's phone or the app; own action header
            return
        if update_remote.handle_post(self):  # the owner's phone only; own action header
            return
        if urlsplit(self.path).path == '/api/network/news':
            # The "new model pays well" phone notice: on/off and a week's mute.
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'network-news'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if len(lengths) != 1:
                    raise ValueError('Invalid request.')
                size = int(lengths[0])
                if (
                    not 0 < size <= 128
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                self.respond_json(self.collector.catalog_watch.set_push(data))
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose a valid notification setting.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this setting. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/whats-changed':
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'whats-changed'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if len(lengths) != 1:
                    raise ValueError('Invalid request.')
                size = int(lengths[0])
                if (
                    not 0 < size <= 256
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                self.respond_json(self.collector.whats_changed.action(data, self.setup_preview))
            except PermissionError:
                self.send_error(403)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose a valid note.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Could not save this choice. It stays closed on this device.'},
                    503,
                )
            return
        if urlsplit(self.path).path == '/api/discovery':
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != ['discovery']:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if len(lengths) != 1:
                    raise ValueError('Invalid request.')
                size = int(lengths[0])
                if (
                    not 0 < size <= 256
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                configured = bool(self.remote and self.remote.config.get('enabled'))
                self.respond_json(
                    self.collector.discovery.action(
                        data, self.remote_view, configured, self.setup_preview
                    )
                )
            except PermissionError:
                self.send_error(403)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose a valid feature suggestion action.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Could not save this choice. Try again before closing BloomGauge.'},
                    503,
                )
            return
        if urlsplit(self.path).path == '/api/setup-counts':
            # Anonymous setup counts: the setup screen's line and buttons, and the switch in
            # More → Help. Like the other sharing choices, the phone may only turn it
            # off. (The setup preview never gets here: 403 above.)
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'setup-counts'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                data = self.small_json(256)
                self.respond_json(self.collector.setup_counts.action(data, self.remote_view))
            except PermissionError:
                self.respond_json(
                    {'status': 'mac_only', 'error': 'Turn this on in BloomGauge on your Mac.'}, 403
                )
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose a valid setup counts setting.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this setting. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/add-another-mac':
            # The "Have another Mac?" card: "Add another Mac" or "Not now" closes it for good, on
            # the Mac and the phone alike.
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'add-another-mac'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                data = self.small_json(64)
                self.respond_json(self.collector.add_another_mac.action(data, self.setup_preview))
            except PermissionError:
                self.send_error(403)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose a valid card action.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this choice. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/earn-more':
            # "Earn more on this Mac?": Turn on or Not now closes it for good; Turn on turns
            # the Manager and Keep my model loaded on. The Mac only (it changes settings).
            if (
                self.remote_view
                or not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['earn-more']
            ):
                self.send_error(403)
                return
            try:
                data = self.small_json(64)
                self.respond_json(self.collector.earn_more_card.action(data, self.setup_preview))
            except PermissionError:
                self.send_error(403)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose a valid earn-more card action.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this choice. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/star-prompt':
            # The GitHub star card: a click or a dismissal closes it for good, on the Mac and
            # the phone alike.
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'star-prompt'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                data = self.small_json(64)
                self.respond_json(self.collector.star_prompt.action(data, self.setup_preview))
            except PermissionError:
                self.send_error(403)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose a valid star card action.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this choice. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/usage':
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != ['usage']:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if len(lengths) != 1:
                    raise ValueError('Invalid request.')
                size = int(lengths[0])
                if (
                    not 0 < size <= 256
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                self.respond_json(self.collector.usage.action(data, self.remote_view))
            except PermissionError:
                self.send_error(403)
            except (ValueError, TypeError):
                self.respond_json(
                    {'error': 'Choose a valid usage-sharing action on this Mac.'}, 400
                )
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {
                        'error': 'Usage sharing is unavailable. Your BloomGauge features are unchanged.'
                    },
                    503,
                )
            return
        if urlsplit(self.path).path == activity_sharing.ACTION_PATH:
            # Detailed usage data: the switch in More → Settings → Privacy and the Overview notice.
            if (
                self.setup_preview
                or not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['activity-sharing']
                or (
                    self.remote_view
                    and self.headers.get_all('Origin', [])
                    != ['https://' + self.headers.get('Host', '')]
                )
            ):
                self.send_error(403)
                return
            try:
                self.respond_json(
                    self.collector.activity_sharing.action(self.small_json(64), self.remote_view)
                )
            except activity_sharing.SharingError as error:
                self.respond_json({'error': str(error), 'status': error.status}, error.http_status)
            except (ValueError, TypeError, UnicodeError):
                self.respond_json({'error': 'Choose on or off.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/pay-sharing':
            # The switch in More → Help (pay summaries, "anonymous usage data").
            if (
                self.setup_preview
                or not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['pay-sharing']
            ):
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                lengths = self.headers.get_all('Content-Length', [])
                if len(lengths) != 1:
                    raise ValueError('Invalid request.')
                size = int(lengths[0])
                if (
                    not 0 < size <= 64
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                self.respond_json(
                    self.collector.pay_sharing.action(
                        support_loads(self.rfile.read(size)), self.remote_view
                    )
                )
            except SharingError as error:
                self.respond_json({'error': str(error)}, error.http_status)
            except (ValueError, TypeError, UnicodeError):
                self.respond_json({'error': 'Choose on or off.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/machines':
            if (
                self.remote_view
                or not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['machines']
            ):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (
                    not 0 < size <= BULK_BODY_MAX
                    or self.headers.get('Content-Type') != 'application/json'
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid Mac request.')
                data = json.loads(self.rfile.read(size))
                if self.setup_preview and (
                    not isinstance(data, dict) or data.get('action') != 'rename'
                ):
                    self.send_error(403)
                    return
                if isinstance(data, dict) and data.get('action') in BULK_ACTIONS:
                    self.respond_json(self.collector.bulk_macs.run(data, self.remote))
                    return
                if size > 1024:
                    raise ValueError('Invalid Mac request.')
                self.respond_json(self.collector.machines.action(data))
            except BulkError as error:
                self.respond_json({'error': str(error)}, 400)
            except (ValueError, TypeError):
                self.respond_json(
                    {
                        'error': f'Could not save the Mac connection. Check the name and private address; both Macs need Phone access and the same Tailscale owner account. Up to {MACS_LIMIT} Macs including this one; each Mac can be added once.'
                    },
                    400,
                )
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Mac connections are temporarily unavailable.'}, 503)
            return
        if urlsplit(self.path).path == '/api/diagnostics/preview':
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'diagnostics'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                from diagnostics import build_report, MAX_BYTES

                size = int(self.headers.get('Content-Length', '0'))
                if (
                    not 0 < size <= 256
                    or self.headers.get('Content-Type') != 'application/json'
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                if (
                    type(data) is not dict
                    or set(data) != {'includeEarnings'}
                    or type(data['includeEarnings']) is not bool
                ):
                    raise ValueError('Choose whether to include earnings.')
                report = build_report(self.collector, data['includeEarnings'], self.remote_view)
                if len(json.dumps(report, allow_nan=False).encode()) > MAX_BYTES:
                    raise ValueError('Report is too large.')
                self.respond_json(report)
            except (ValueError, TypeError):
                self.respond_json(
                    {'error': 'Could not capture a valid report. Refresh and try again.'}, 400
                )
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {
                        'error': 'Diagnostics are temporarily unavailable. Your provider was not changed.'
                    },
                    503,
                )
            return
        if urlsplit(self.path).path == '/api/setup':
            if (
                self.remote_view
                or not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['setup']
            ):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (
                    not 0 < size <= 512
                    or self.headers.get('Content-Type') != 'application/json'
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                new_install = not (self.collector.history.cache('setup-v1') or {}).get(
                    'completed'
                )
                result = self.collector.setup.complete(data)
                if new_install and not self.setup_preview:
                    # The consent line by the button includes anonymous usage data (feature
                    # counts and pay summaries): Agree turns both on.
                    self.collector.feature_counts.agree()
                    try:
                        self.collector.pay_sharing.agree()
                    except Exception:
                        log.exception('Pay summaries could not record the agreement')
                    # ...and detailed usage data, on by default for new installs (Andrew, Oct 27).
                    try:
                        self.collector.activity_sharing.agree()
                    except Exception:
                        log.exception('Detailed usage data could not record the agreement')
                self.collector.usage.observe()
                self.collector.setup_manager_choice(
                    data.get('manager') is True, act=not self.setup_preview
                )
                self.respond_json(result)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Confirm setup before opening the dashboard.'}, 400)
            return
        if urlsplit(self.path).path == '/api/energy/tariff':
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'energy-tariff'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (
                    not 0 < size <= 1024
                    or self.headers.get('Content-Type') != 'application/json'
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                self.respond_json(
                    self.collector.energy.configure(json.loads(self.rfile.read(size)))
                )
            except (ValueError, TypeError, KeyError) as e:
                self.respond_json({'error': str(e)}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Could not save the electricity rate. Refresh before trying again.'},
                    503,
                )
            return
        if urlsplit(self.path).path == '/api/pay-levels':
            # The owner's Fair, Good and Great (pay_levels.py): {'levels': {fair, good, great}}
            # in $/h, or {'levels': None} to clear them.
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'pay-levels'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                data = self.small_json(1024)
                if set(data) != {'levels'}:
                    raise ValueError('Set Fair, Good and Great.')
                self.collector.pay_levels.save(data['levels'])
                self.respond_json(self.collector.pay_levels_view())
            except (ValueError, TypeError) as e:
                self.respond_json({'error': str(e)}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Could not save your levels. Refresh before trying again.'}, 503
                )
            return
        if urlsplit(self.path).path == '/api/notifications':
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'notifications'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                data = self.small_json(4096)
                account = self.collector.account
                if data.get('action') == 'save' and set(data) == {'action', 'settings'}:
                    # Opting in to amounts on the phone happens on the Mac; the phone may turn it off.
                    if (
                        self.remote_view
                        and isinstance(data['settings'], dict)
                        and data['settings'].get('phoneAmounts') is True
                    ):
                        raise ValueError('Turn this on from BloomGauge on the Mac.')
                    self.collector.notify_settings.save(data['settings'])
                elif data.get('action') == 'test' and data == {'action': 'test', 'channel': 'mac'}:
                    if self.remote_view:
                        raise ValueError('Send the Mac test from BloomGauge on the Mac.')
                    self.collector.alerts.test_mac(account)
                else:
                    raise ValueError('Unknown notification action.')
                self.respond_json({**self.collector.alerts.view(account), 'remote': self.remote_view})
            except (ValueError, TypeError) as error:
                self.respond_json({'error': str(error) or 'Invalid request.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Could not save this setting. Try again.'}, 503)
            return
        if urlsplit(self.path).path == '/api/demand-alerts/notifications':
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'demand-alerts'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (
                    not 0 < size <= 8192
                    or self.headers.get('Content-Type') != 'application/json'
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError('Invalid request.')
                account = self.collector.account
                if not account:
                    raise ValueError('Wait for the connected Darkbloom account.')
                if data.get('action') == 'subscribe' and set(data) == {'action', 'subscription'}:
                    result = self.collector.web_push.subscribe(account, data['subscription'])
                elif data.get('action') == 'unsubscribe' and set(data) == {'action', 'endpoint'}:
                    result = self.collector.web_push.unsubscribe(account, data['endpoint'])
                elif data.get('action') == 'test' and set(data) == {'action', 'subscriptionId'}:
                    try:
                        result = self.collector.web_push.test_notification(
                            account, data['subscriptionId']
                        )
                    except ValueError as error:
                        self.respond_json({'error': str(error)}, 400)
                        return
                elif data.get('action') == 'configure-contact' and set(data) == {
                    'action',
                    'contact',
                }:
                    # Sender settings stay on the Mac; the phone can only test
                    # its owner's registered devices under the existing guards.
                    if self.remote_view:
                        self.send_error(403)
                        return
                    try:
                        self.collector.web_push.configure_contact(data['contact'])
                    except ValueError as error:
                        self.respond_json({'error': str(error)}, 400)
                        return
                    result = self.collector.web_push.status(account)
                else:
                    raise ValueError('Unknown notification action.')
                self.respond_json(result)
            except (ValueError, TypeError, KeyError):
                self.respond_json(
                    {
                        'error': 'Could not save this notification subscription. Check permission and try again.'
                    },
                    400,
                )
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Notification setup is unavailable. Try again after reconnecting.'},
                    503,
                )
            return
        if urlsplit(self.path).path == '/api/model-control':
            # A narrow write route for the same authenticated phone owner. Other
            # remote mutation routes (connection settings, reputation) stay closed.
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != [
                'manual-model'
            ]:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (
                    len(self.headers.get_all('Content-Length', [])) != 1
                    or not 0 < size <= 2048
                    or self.headers.get_all('Content-Type', []) != ['application/json']
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError('Invalid request.')
                self.respond_json(
                    self.collector.optimizer.manual_action(
                        data, 'phone' if self.remote_view else 'mac'
                    )
                )
            except (ValueError, TypeError, KeyError) as e:
                self.respond_refusal(e)
            except Exception as e:
                if autopilot_payload(e) or getattr(e, 'code', None) in AUTOPILOT_CODES:
                    self.respond_refusal(e)
                    return
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {
                        'error': 'Could not confirm the switch request. Check its live status before retrying.'
                    },
                    503,
                )
            return
        if urlsplit(self.path).path == '/api/reputation/native':
            token = self.collector.reputation.native_token
            if (
                self.remote_view
                or not self.permitted()
                or not token
                or not hmac.compare_digest(
                    self.headers.get('X-Bloom-Native', '').encode(), token.encode()
                )
            ):
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (
                    not 0 < size <= 512 * 1024
                    or self.headers.get('Content-Type') != 'application/json'
                ):
                    raise ValueError()
                self.respond_json(
                    self.collector.reputation.ingest(json.loads(self.rfile.read(size)))
                )
            except (ValueError, TypeError, KeyError):
                self.respond_json({'error': 'The reputation response could not be read.'}, 400)
            return
        if urlsplit(self.path).path == '/api/autopilot':
            # "Join" or "Turn off" Darkbloom Autopilot: the person's confirmed command. The
            # owner's phone may turn it off (1.60) and join it (Oct 24; exactly one Origin, which
            # permitted() matched).
            if (
                not self.permitted()
                or self.headers.get_all('X-Bloom-Action', []) != ['autopilot']
                or (self.remote_view and len(self.headers.get_all('Origin', [])) != 1)
            ):
                self.send_error(403)
                return
            if self.setup_preview:
                self.respond_json(
                    {
                        'error': 'Join or turn off Autopilot in BloomGauge on the Mac.',
                        'code': 'mac-only',
                    },
                    403,
                )
                return
            try:
                data = self.small_json(512)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Invalid request.'}, 400)
                return
            try:
                self.respond_json(
                    self.collector.autopilot.action(
                        data, 'phone' if self.remote_view else 'mac', self.remote_view
                    )
                )
            except (ValueError, TypeError, KeyError) as e:
                self.respond_refusal(e)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {
                        'error': 'Could not confirm the Autopilot change. Look at the card before retrying.'
                    },
                    503,
                )
            return
        if urlsplit(self.path).path in ('/api/optimizer', '/api/optimizer/control'):
            if not self.permitted() or self.headers.get_all('X-Bloom-Action', []) != ['optimizer']:
                self.send_error(403)
                return
            if self.remote_view and self.headers.get_all('Origin', []) != [
                'https://' + self.headers.get('Host', '')
            ]:
                self.send_error(403)
                return
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if (
                    not 0 < size <= 4096
                    or self.headers.get('Content-Type') != 'application/json'
                    or self.headers.get('Transfer-Encoding')
                ):
                    raise ValueError('Invalid request.')
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError('Invalid request.')
                light = urlsplit(self.path).path == '/api/optimizer/control'
                result = (
                    self.collector.optimizer.automatic_control.action
                    if light
                    else self.collector.optimizer.control_action
                )(data, 'phone' if self.remote_view else 'mac')
                if not light:
                    self.collector.usage.observe()
                result['remote'] = self.remote_view
                self.respond_json(result)
            except (ValueError, TypeError, KeyError) as e:
                self.respond_refusal(e)
            except Exception as e:
                if autopilot_payload(e) or getattr(e, 'code', None) in AUTOPILOT_CODES:
                    self.respond_refusal(e)
                    return
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {
                        'error': 'Could not confirm the Manager change. Check its live status before retrying.'
                    },
                    503,
                )
            return
        if urlsplit(self.path).path != '/api/remote':
            self.send_error(501)
            return
        if (
            self.remote_view
            or not self.permitted()
            or self.headers.get('X-Bloom-Action') != 'remote-access'
        ):
            self.send_error(403)
            return
        if not self.remote:
            self.send_error(503)
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 512 or self.headers.get('Content-Type') != 'application/json':
                raise ValueError('Invalid request.')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict) or not set(data) <= {'action', 'login', 'port'}:
                raise ValueError('Invalid request.')
            action, login, port = data.get('action'), data.get('login'), data.get('port')
            if action not in ('enable', 'disable'):
                raise ValueError('Unknown action.')
            # Enable's options: a tagged Mac's allowed login (remote.allowed_login checks it
            # against Tailscale) and the Serve port (remote.allowed_port).
            if (login is not None or port is not None) and (
                action != 'enable'
                or not isinstance(login, (str, type(None)))
                or not (port is None or type(port) is int)
            ):
                raise ValueError('Invalid request.')
            was_configured = bool(self.remote.config.get('enabled'))
            result = self.remote.action(action, login=login, port=port)
            if was_configured or self.remote.config.get('enabled'):
                # Remember successful configuration even if the user turns it
                # off before returning to the overview. This never changes access.
                try:
                    self.collector.discovery.status(
                        phone_configured=True, preview=self.setup_preview
                    )
                except Exception:
                    pass
            self.respond_json(result)
        except (ValueError, TypeError, AttributeError) as e:
            self.respond_json({'error': str(e)}, 400)
        except OSError:
            self.respond_json(
                {'error': 'Could not save phone-access settings. Try again on your Mac.'}, 503
            )

    def do_GET(self):
        if not self.permitted():
            self.send_error(403)
            return
        path = urlsplit(self.path).path
        if guardian_heartbeat is not None and guardian_heartbeat.handle_get(self, path):
            return
        if darkbloom_setup.handle_get(self, path):
            return
        if nudge_key.handle_get(self, path):
            return
        if agent_access.handle_get(self, path):
            return
        if feature_counts.handle_get(self, path):
            return
        if browser_view.handle_get(self, path):  # the link only on the Mac, with the cookie
            return
        if model_slots.handle_get(self, path):
            return
        if sandbox_control.handle_get(self, path):
            return
        if switch_rules.handle_get(self, path):
            return
        if app_restart.handle_get(self, path):
            return
        if menubar_panel.handle_get(self, path):
            return
        if update_remote.handle_get(self, path):
            return
        if path == '/api/guardian/updates':
            guard = getattr(self.collector, 'guardian_release_guard', None)
            if guard is None:
                self.send_error(404)
                return
            try:
                self.respond_json(guard.view())
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Update checks are unavailable.'}, 503)
            return
        if path == '/api/support/auto':
            self.respond_json(self.collector.support_reports.auto_status())
            return
        if path == '/api/guardian/health':
            guardian = getattr(self.collector, 'guardian_verdict', None)
            if guardian is None:
                self.send_error(404)
                return
            try:
                self.respond_json(guardian.health())
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Guardian health is unavailable.'}, 503)
            return
        if path == '/api/autopilot/earnings':
            earnings = getattr(self.collector, 'autopilot_earnings', None)
            if earnings is None:
                self.send_error(404)
                return
            try:
                self.respond_json(earnings.view())
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Autopilot earnings are unavailable.'}, 503)
            return
        if path == '/api/guardian/shadow':
            shadow = getattr(self.collector, 'guardian_shadow', None)
            if shadow is None or self.remote_view:  # the Mac's own page only, never the phone
                self.send_error(404)
                return
            try:
                self.respond_json(shadow.view())
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'The shadow loop is unavailable.'}, 503)
            return
        if path == '/api/network/model-requests':
            # Requests per model across Darkbloom for the Network tab's demand card: hour or
            # local day buckets, saved from the public model-demand file (never this Mac's own).
            try:
                q = parse_qs(urlsplit(self.path).query)
                self.respond_json(
                    network_model_requests.view(self.collector.history, q.get('range', ['30d'])[0])
                )
            except ValueError:
                self.send_error(400)
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Network demand is unavailable.'}, 503)
            return
        if path == '/api/network/supply-demand':
            # The Network tab's demand card (1.64): tokens or requests per model across Darkbloom,
            # saved from its public models file, with each model's last day as Darkbloom labels it.
            try:
                q = parse_qs(urlsplit(self.path).query)
                data = network_supply_demand.view(
                    self.collector.history,
                    q.get('range', ['30d'])[0],
                    q.get('measure', ['tokens'])[0],
                )
                if isinstance(data, dict) and data.get('facts'):
                    # What Macs like this one are handed, beside the network's (wave_check).
                    data['facts'] = class_answer_sizes(
                        data['facts'],
                        self.collector.class_waves(self.collector.hardware_class(), time.time()),
                    )
                self.respond_json(data)
            except ValueError:
                self.send_error(400)
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Network demand is unavailable.'}, 503)
            return
        if path == '/api/network/volume':
            # Analysis > Network > Network volume (Andrew, Oct 26): requests, prompt and completion
            # tokens and list-price pay per Mac as an index of their usual level.
            try:
                q = parse_qs(urlsplit(self.path).query)
                if set(q) - {'from', 'to', 'offset'} or any(len(v) != 1 for v in q.values()):
                    raise ValueError()
                self.respond_json(
                    network_volume.view(
                        self.collector.history,
                        (self.collector.network.snapshot('pricing') or {}).get('data'),
                        float(q['from'][0]) if 'from' in q else None,
                        float(q['to'][0]) if 'to' in q else None,
                        float(q.get('offset', ['0'])[0]),
                    )
                )
            except ValueError:
                self.send_error(400)
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Network volume is unavailable.'}, 503)
            return
        if path == '/api/network/model-facts':
            # Each model's last day as Darkbloom published it (labels, turned away, machines busy),
            # for the readouts that put a label beside a model (1.64). Facts only.
            try:
                self.respond_json(network_supply_demand.readout(self.collector.history))
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Network facts are unavailable.'}, 503)
            return
        if path == '/api/network/contributions':
            try:
                self.respond_json(
                    self.collector.network_contributions.get(urlsplit(self.path).query)
                )
            except ValueError as error:
                self.respond_json({'error': str(error)}, 400)
            except ContributionsUnavailable as error:
                self.respond_json({'error': str(error)}, 503)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Network reporting is unavailable. Model controls remain available.'},
                    503,
                )
            return
        if path == '/api/optimizer/live':
            if urlsplit(self.path).query:
                self.respond_json({'error': 'Manager live accepts no query parameters.'}, 400)
                return
            try:
                self.respond_json(
                    self.collector.optimizer.live_projection.snapshot(self.collector.account)
                )
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Manager display is unavailable. Model controls remain available.'},
                    503,
                )
            return
        if path == '/api/model-insights':
            try:
                self.respond_json(self.collector.model_insights.get(urlsplit(self.path).query))
            except ValueError as error:
                self.respond_json({'error': str(error)}, 400)
            except InsightsUnavailable as error:
                self.respond_json({'error': str(error)}, 503)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json(
                    {'error': 'Model statistics are unavailable. Switching remains available.'}, 503
                )
            return
        if path == '/api/release-notes':
            from release_notes import snapshot as release_notes_snapshot

            notes = release_notes_snapshot()
            # A Mac set up on this version gets no "What's new" banner for it.
            notes['newInstall'] = self.collector.setup.new_install(notes['installedVersion'])
            self.respond_json(notes)
            return
        if path == '/api/optimizer/control':
            self.respond_json(self.collector.optimizer.automatic_control.snapshot())
            return
        if path == '/api/autopilot':
            # Darkbloom Autopilot's card: state and recent changes (read-only on the phone).
            try:
                self.respond_json(
                    self.collector.autopilot.view(self.remote_view, preview=self.setup_preview)
                )
            except Exception as error:
                self.request_failed(path, error)
            return
        if path == '/api/guardian/report':
            report = getattr(self.collector, 'guardian_report', None)
            if report is None:
                self.send_error(404)
                return
            try:
                self.respond_json(report.report())
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'The reliability report is unavailable.'}, 503)
            return
        if path == '/api/add-another-mac':
            self.respond_json(self.collector.add_another_mac.status(self.setup_preview))
            return
        if path == '/api/add-another-mac/qr.png':
            # The static download link's QR code, for the sheet in BloomGauge on the Mac (the
            # phone is what scans it). Drawn here by the bundled helper; nothing in the request
            # goes into it.
            if self.remote_view:
                self.send_error(404)
                return
            try:
                png = add_another_mac_qr(ROOT / 'qr')
                self.send_response(200)
                self.send_header('Content-Type', 'image/png')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Length', str(len(png)))
                self.end_headers()
                self.wfile.write(png)
            except (OSError, subprocess.SubprocessError):
                self.send_error(503)
            return
        if path == '/api/whats-changed':
            self.respond_json(self.collector.whats_changed.status(self.setup_preview))
            return
        if path == '/api/star-prompt':
            self.respond_json(self.collector.star_prompt.status(self.setup_preview))
            return
        if path == '/api/earn-more':
            # Mac only (Turn on changes this Mac's settings): the phone sees the quiet status.
            self.respond_json(
                self.collector.earn_more_card.status(self.setup_preview or self.remote_view)
            )
            return
        if path == '/api/discovery':
            configured = bool(self.remote and self.remote.config.get('enabled'))
            self.respond_json(
                self.collector.discovery.status(self.remote_view, configured, self.setup_preview)
            )
            return
        if path == '/api/usage':
            self.respond_json(self.collector.usage.status(self.remote_view))
            return
        if path == '/api/accuracy':
            # Read-only, the same on the phone; the preview fetches no shared file, so has no score.
            self.respond_json(self.collector.accuracy())
            return
        if path == activity_sharing.ACTION_PATH:
            sharing = self.collector.activity_sharing
            # The preview keeps and sends nothing, and has no switch or card.
            self.respond_json(
                {**sharing.status(True), 'available': False, 'on': False}
                if self.setup_preview
                else {**sharing.status(self.remote_view), 'network': self.collector.network_counts()}
            )
            return
        if path == '/api/pay-sharing':
            status = self.collector.pay_sharing.status()
            # The preview keeps and sends nothing, and has no switch.
            self.respond_json(
                {**status, 'available': False, 'on': False} if self.setup_preview else status
            )
            return
        if path in ('/api/machines', '/api/machines/summary', '/api/machines/rows'):
            try:
                q = parse_qs(urlsplit(self.path).query)
                allowed = {'hours'}
                if path == '/api/machines':
                    allowed |= {'view'}
                elif path.endswith('/rows'):
                    allowed |= {'offset', 'limit', 'sort', 'dir', 'state', 'q', 'chip', 'model'}
                if set(q) - allowed or any(len(v) != 1 for v in q.values()):
                    raise ValueError('Invalid range.')
                one = {k: v[0] for k, v in q.items()}
                hours = int(one.get('hours', '24'))
                if path.endswith('/summary'):
                    data = local_summary(self.collector, hours)
                elif path.endswith('/rows'):
                    data = self.collector.machines.rows(
                        hours,
                        self.remote_view,
                        offset=int(one.get('offset', '0')),
                        limit=int(one.get('limit', str(MACS_PAGE))),
                        sort=one.get('sort', 'attention'),
                        direction=one.get('dir'),
                        state=one.get('state'),
                        q=one.get('q'),
                        chip=one.get('chip'),
                        model=one.get('model'),
                    )
                elif one.get('view') == 'summary':
                    data = self.collector.machines.summary(hours, self.remote_view)
                elif 'view' in one:
                    raise ValueError('Invalid view.')
                else:
                    data = self.collector.machines.snapshot(hours, self.remote_view)
                self.respond_json(data)
            except (ValueError, TypeError):
                self.respond_json({'error': 'Choose 1 hour, 24 hours or 7 days.'}, 400)
            except Exception:
                log.exception('Request failed: %s', urlsplit(self.path).path)
                self.respond_json({'error': 'Mac summaries are temporarily unavailable.'}, 503)
            return
        if path == '/api/setup':
            status = self.collector.setup.status(self.collector, self.remote_view)
            if self.setup_preview and not status.get('localOnly'):
                # "Agree and set up" then shows what it would do and changes nothing.
                status = {**status, 'preview': True}
            elif not status.get('localOnly') and status.get('completed') is False:
                # The setup screen shows: a new install's first launch, queued (sent only after
                # a ticked press there).
                try:
                    self.collector.setup_counts.record('app_first_launch')
                except Exception:
                    log.exception('Setup counts failed')
            if getattr(self.collector, 'test_build', False) is True and not status.get('localOnly'):
                # A test build shares no usage data: its setup screen doesn't say so.
                status = {**status, 'testBuild': True}
            self.respond_json(status)
            return
        if path == '/api/setup-counts':
            if self.setup_preview:
                # The preview shows the line as a new install sees it; nothing is kept or sent.
                self.respond_json({'available': True, 'on': True})
            else:
                self.respond_json(self.collector.setup_counts.view())
            return
        if path in ('/api/energy', '/api/concurrency-history'):
            try:
                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                start = float(q.get('from', [str(now - 3600)])[0])
                end = float(q.get('to', [str(now)])[0])
                account, device = self.collector.demand_identity()
                if path == '/api/energy':
                    data = self.collector.energy.report(account, device, start, end, now)
                else:
                    data = self.collector.concurrency_history.report(
                        account,
                        device,
                        start,
                        end,
                        now,
                        int(q['session'][0]) if q.get('session') else None,
                        q.get('model', [None])[0],
                    )
                self.respond_json(data)
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
            return
        if path == '/api/disk-writes':
            self.respond_json(self.collector.disk_writes.report(time.time()))
            return
        if path in ('/api/activity/log', '/api/activity/hours', '/api/activity/export'):
            # Activity log (Help): this Mac's own event log and hourly snapshots; read-only.
            try:
                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                if path == '/api/activity/log':
                    before = q.get('before', [None])[0]
                    data = activity_log.feed(
                        now,
                        q.get('kind', [None])[0],
                        float(before) if before else None,
                        int(q.get('limit', [activity_log.PAGE])[0]),
                        q.get('detail', ['0'])[0] == '1',
                        int(q.get('skip', [0])[0]),
                    )
                elif path == '/api/activity/hours':
                    data = self.collector.activity_hours.report(now, int(q.get('hours', [24])[0]))
                elif q.get('what', ['log'])[0] == 'hours':
                    data = activity_log.hours_csv(
                        self.collector.activity_hours, now, q.get('timezone', ['UTC'])[0]
                    )
                else:
                    data = activity_log.log_csv(now, q.get('timezone', ['UTC'])[0])
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
                return
            except Exception as error:
                self.request_failed(path, error)
                return
            self.respond_json(data)
            return
        if path == '/api/first-token':
            q = parse_qs(urlsplit(self.path).query)
            self.respond_json(
                self.collector.ttft_history.report(q.get('model', [None])[0], time.time())
            )
            return
        if path == '/api/demand-alerts':
            account, device = self.collector.demand_identity()
            self.respond_json(self.collector.demand_alerts.snapshot(account, device, time.time()))
            return
        if path == '/api/demand-alerts/notifications':
            self.respond_json(self.collector.web_push.status(self.collector.account))
            return
        if path == '/api/notifications':
            self.respond_json(
                {**self.collector.alerts.view(self.collector.account), 'remote': self.remote_view}
            )
            return
        if path == '/api/traffic-history':
            try:
                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                start = float(q.get('from', [str(now - 3600)])[0])
                end = float(q.get('to', [str(now)])[0])
                metric = q.get('metric', ['tokens'])[0]
                if (
                    not finite(start)
                    or not finite(end)
                    or start < 0
                    or end <= start
                    or metric not in ('tokens', 'requests')
                ):
                    raise ValueError()
                # Read the session under the collector lock, then query without it:
                # the one-second sampler needs that lock.
                with self.collector.lock:
                    traffic = (self.collector.snapshot or {}).get('traffic') or {}
                    session = traffic.get('sessionId')
                    account = self.collector.account
                if q.get('session', [str(session)])[0] != str(session):
                    raise ValueError()
                scope = q.get('scope', ['session'])[0]
                if scope not in ('session', 'models'):
                    raise ValueError()
                if scope == 'models':
                    data = pulse_model_history(
                        self.collector.history,
                        account,
                        session,
                        start,
                        end,
                        'traffic_intervals',
                        lambda sid, step: self.collector.traffic.rate_history(
                            account, sid, start, end, metric, bucket_seconds=step
                        ),
                    )
                else:
                    data = self.collector.traffic.rate_history(account, session, start, end, metric)
                self.respond_json(data)
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
            return
        if path == '/api/pulse-history':
            try:
                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                start = float(q.get('from', [str(now - 300)])[0])
                end = float(q.get('to', [str(now)])[0])
                if not finite(start) or not finite(end) or start < 0 or end <= start:
                    raise ValueError()
                with self.collector.lock:
                    pulse = (self.collector.snapshot or {}).get('pulse') or {}
                    session = pulse.get('sessionId')
                    account = self.collector.account
                if q.get('session', [str(session)])[0] != str(session):
                    raise ValueError()
                scope = q.get('scope', ['session'])[0]
                if scope not in ('session', 'models'):
                    raise ValueError()
                if scope == 'models':
                    data = pulse_model_history(
                        self.collector.history,
                        account,
                        session,
                        start,
                        end,
                        'pulse_rates',
                        lambda sid, step: self.collector.pulse.rate_history(
                            account, sid, start, end, bucket_seconds=step
                        ),
                    )
                else:
                    data = self.collector.pulse.rate_history(account, session, start, end)
                self.respond_json(data)
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
            return
        if path == '/api/sessions':
            self.respond_json(self.collector.sessions.snapshot())
            return
        if path == '/api/autopilot/advice':
            try:
                self.respond_json(self.collector.autopilot_advice.view())
            except Exception as error:
                self.request_failed(path, error)
            return
        if path == '/api/guardian/fit':
            fit = getattr(self.collector, 'guardian_fit', None)
            if fit is None:
                self.send_error(404)
                return
            try:
                self.respond_json(fit.view())
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Fit advice is unavailable right now.'}, 503)
            return
        if path == '/api/model-control':
            self.respond_json(self.collector.optimizer.manual_snapshot(remote=self.remote_view))
            return
        if path == '/api/reputation':
            data = self.collector.reputation.snapshot()
            if self.remote_view:
                data['nativeAvailable'] = False
            self.respond_json(data)
            return
        if path == '/api/public-leaderboard':
            self.respond_json(self.collector.public_leaderboard.snapshot())
            return
        if path == '/api/expected-pay/history':
            # Expected pay by model over time (Overview): the per-minute log, for show only; the
            # Manager never reads it (Andrew, Oct 28).
            import expected_log

            q = parse_qs(urlsplit(self.path).query)
            now = time.time()
            try:
                start = float(q.get('from', [str(now - 86400)])[0])
                end = float(q.get('to', [str(now)])[0])
            except ValueError:
                self.respond_json({'error': 'from and to must be numbers'}, 400)
                return
            self.respond_json(expected_log.history(start, min(end, now), now))
            return
        if path in ('/api/opportunities', '/api/network/model-detail', '/api/predictive-lab'):
            try:
                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                start = float(q.get('from', [str(now - 3600)])[0])
                end = float(q.get('to', [str(now)])[0])
                account, device = self.collector.demand_identity()
                if path == '/api/opportunities':
                    # The chart's light read (1.63); no view is the whole report.
                    lab = self.collector.opportunity_lab
                    read = lab.scores if q.get('view') == ['scores'] else lab.report
                    data = read(account, device, start, end, now)
                elif path == '/api/predictive-lab':
                    # No earnings goal since beta 58 (it went with demand following).
                    data = self.collector.predictive_lab.report(
                        account, device, start, end, now, None
                    )
                else:
                    from demand_detail import detail

                    data = detail(
                        self.collector.optimizer.store,
                        account,
                        device,
                        q.get('model', [''])[0],
                        start,
                        end,
                        now,
                    )
                self.respond_json(data)
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
            return
        if path == '/api/network/weekly':
            try:
                from network_weekly import report

                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                start = float(q.get('from', [str(now - 2592000)])[0])
                end = float(q.get('to', [str(now)])[0])
                data = report(
                    self.collector.history, start, end, now, q.get('timezone', ['UTC'])[0]
                )
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
                return
            self.respond_json(data)
            return
        if path == '/api/network/news':
            try:
                self.respond_json(self.collector.catalog_watch.view())
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Network news is unavailable right now.'}, 503)
            return
        if path == '/api/spot-price':
            # The listed price per token for one model, now and over the last day (Jason
            # Gavris; Andrew, Oct 6): public prices, a few KB, so the phone may read it too.
            try:
                q = parse_qs(urlsplit(self.path).query)
                data = spot_price.report(
                    self.collector.network.snapshot('pricing') or None,
                    self.collector.history,
                    q.get('model', [''])[0],
                    time.time(),
                    float(q.get('hours', [str(spot_price.DEFAULT_HOURS)])[0]),
                )
            except (ValueError, TypeError, OverflowError) as error:
                self.respond_json({'error': str(error) or 'Choose a model.'}, 400)
                return
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'The price list is unavailable.'}, 503)
                return
            self.respond_json(data)
            return
        if path == '/api/ceiling-check':
            # The log-only Kept busy ceiling check (1.63): counts only, nothing in it decides.
            self.respond_json(self.collector.ceiling_check.view())
            return
        if path == '/api/network/board':
            # Analysis › Network (1.63): every listed model's price per token, now and a week
            # ago, and the network's requests and tokens over the last day. Public figures.
            try:
                data = network_board.report(
                    self.collector.network.snapshot('pricing') or None,
                    self.collector.history,
                    time.time(),
                )
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'The price list is unavailable.'}, 503)
                return
            self.respond_json(data)
            return
        if path == '/api/network/models':
            try:
                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                start = float(q.get('from', [str(now - 3600)])[0])
                end = float(q.get('to', [str(now)])[0])
                data = model_demand(self.collector.history, start, end, now)
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
                return
            self.respond_json(data)
            return
        if path == '/api/network/view':
            # "Macs like yours" (B44): this Mac's class only, from the public hourly file and B33.
            try:
                data = self.collector.network_view.view()
                # The Demand tab reads Macs like yours' $ by demand level (the Model demand card's
                # class rows, network_view.class_zones); display only. None: no rows.
                data['classZones'] = self.collector.class_zones(data.get('cell'), time.time())
                # Display only: the Network table's next hour for a model this Mac has no
                # outlook row for (starting curves, as the zones view carries them).
                data['startingCurves'] = self.collector.starting_curves()
                # Display only: Macs like yours, last 60 minutes (live_group.py), ahead of the file.
                if isinstance(data, dict):
                    data['liveGroup'] = self.collector.live_group()
                self.respond_json(data)
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'The network view is unavailable.'}, 503)
            return
        if path == '/api/network/cells10m':
            # Ten-minute public data per cell and model (B33), read-only, at most a week a
            # request: an export for analysis on this Mac, so not on the phone.
            if self.remote_view:
                self.send_error(404)
                return
            try:
                q = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
                if set(q) - {'since', 'until', 'cell', 'model'} or any(
                    len(v) != 1 for v in q.values()
                ):
                    raise ValueError('Use since, until, cell and model, each at most once.')
                until = float(q.get('until', [str(time.time())])[0])
                since = float(q.get('since', [str(until - 86400)])[0])
                if not finite(since) or not finite(until):
                    raise ValueError('Choose a valid time range.')
                data = network_cells10m.rows(
                    self.collector.history,
                    since,
                    until,
                    q.get('cell', [None])[0],
                    q.get('model', [None])[0],
                )
            except (ValueError, TypeError, OverflowError) as error:
                self.respond_json({'error': str(error) or 'Choose a valid time range.'}, 400)
                return
            except Exception:
                log.exception('Request failed: %s', path)
                self.respond_json({'error': 'Ten-minute network data is unavailable.'}, 503)
                return
            self.respond_json(data)
            return
        if path == '/api/export/earnings':
            # The user's own Mac's daily earnings by model as CSV text; the dashboard saves it.
            try:
                from export_data import earnings_csv

                q = parse_qs(urlsplit(self.path).query)
                with self.collector.optimizer.lock:
                    live = self.collector.optimizer.live or {}
                    account, device = live.get('account', ''), live.get('device', '')
                if account != self.collector.account:
                    account, device = '', ''
                data = earnings_csv(
                    self.collector.optimizer.store,
                    account,
                    device,
                    time.time(),
                    q.get('timezone', ['UTC'])[0],
                )
            except (ValueError, TypeError):
                self.send_error(400)
                return
            except Exception as error:
                self.request_failed(path, error)
                return
            self.respond_json(data)
            return
        if path == '/api/earnings/day':
            # One calendar day explained (the earning days' day detail); read-only, last 30 days.
            try:
                from day_detail import report as day_report

                q = parse_qs(urlsplit(self.path).query)
                with self.collector.optimizer.lock:
                    live = self.collector.optimizer.live or {}
                    account, device = live.get('account', ''), live.get('device', '')
                if account != self.collector.account:
                    account, device = '', ''
                data = day_report(
                    self.collector.optimizer.store,
                    account,
                    device,
                    q.get('date', [''])[0],
                    time.time(),
                    q.get('timezone', ['UTC'])[0],
                )
            except (ValueError, TypeError, OverflowError):
                self.send_error(400)
                return
            except Exception as error:
                self.request_failed(path, error)
                return
            self.respond_json(data)
            return
        if path in (
            '/api/optimizer',
            '/api/optimizer/history',
            '/api/optimizer/baselines',
            '/api/model-history',
            '/api/workload',
            '/api/earnings-daily',
            '/api/optimizer/earnings-outlook',
            '/api/optimizer/shadow-estimator',
        ):
            try:
                q = parse_qs(urlsplit(self.path).query)
                now = time.time()
                start = float(q.get('from', [str(now - 604800)])[0])
                end = float(q.get('to', [str(now)])[0])
                if not finite(start) or not finite(end) or start < 0 or end <= start:
                    raise ValueError()
                if path == '/api/earnings-daily':
                    from daily_earnings import report

                    with self.collector.optimizer.lock:
                        live = copy.deepcopy(self.collector.optimizer.live) or {}
                    account, device = live.get('account', ''), live.get('device', '')
                    if account != self.collector.account:
                        account, device = '', ''
                    data = report(
                        self.collector.optimizer.store,
                        account,
                        device,
                        start,
                        end,
                        now,
                        q.get('timezone', ['UTC'])[0],
                        q.get('model', [None])[0],
                    )
                elif path == '/api/optimizer/earnings-outlook':
                    from earnings_outlook import report

                    with self.collector.optimizer.lock:
                        live = copy.deepcopy(self.collector.optimizer.live) or {}
                    account, device = live.get('account', ''), live.get('device', '')
                    if account != self.collector.account:
                        account, device = '', ''
                    # Display reads take the scan's cheap current reading (as the optimizer does):
                    # the last scan's rows can be over 90 s old, and then no model matched
                    # current demand (Andrew, Oct 3).
                    signals = self.collector.optimizer.demand_auto.alerts.current(
                        account, device, now
                    )
                    data = report(
                        self.collector.optimizer.store,
                        account,
                        device,
                        start,
                        end,
                        now,
                        {r['model']: r for r in signals['models']},
                        # Display only: a starting range where nothing else has one, from this
                        # Mac's own class's curves, else the network's scale
                        # (Collector.display_curves).
                        self.collector.display_curves(),
                    )
                elif path == '/api/optimizer/shadow-estimator':
                    with self.collector.optimizer.lock:
                        live = copy.deepcopy(self.collector.optimizer.live) or {}
                    account, device = live.get('account', ''), live.get('device', '')
                    if account != self.collector.account:
                        account, device = '', ''
                    journal = self.collector.demand_curves
                    data = {
                        'latest': journal.latest(account, device, now),
                        'evaluation': journal.evaluation(account, device, now),
                        # R3: the factors in force now (factor, scored hours, ratio, rho).
                        'calibration': pay_calibration.view(
                            self.collector.pay_calibration(account, device, now)
                        ),
                    }
                elif path == '/api/optimizer/baselines' and q.get('view') == ['compare']:
                    # Analysis > Compare by load, "Your Mac": every solo model's half-hours and
                    # pay per load bin, in one call.
                    from demand_baselines import compare

                    account, device = self.collector.demand_identity()
                    pricing = (self.collector.network.snapshot('pricing') or {}).get('data')
                    data = compare(
                        self.collector.optimizer.store, account, device, start, end, now, pricing
                    )
                elif path == '/api/optimizer/baselines':
                    from demand_baselines import report

                    model = q.get('model', [None])[0]
                    if model is not None and (not model or len(model) > 512):
                        raise ValueError()
                    with self.collector.optimizer.lock:
                        live = copy.deepcopy(self.collector.optimizer.live) or {}
                    account, device = live.get('account', ''), live.get('device', '')
                    signals = self.collector.optimizer.demand_auto.alerts.current(
                        account, device, now
                    )
                    data = report(
                        self.collector.optimizer.store,
                        account,
                        device,
                        start,
                        end,
                        now,
                        {r['model']: r for r in signals['models']},
                        model,
                    )
                    # Display only: a starting estimate where this Mac's paid pace is unknown.
                    data['startingCurves'] = self.collector.starting_curves()
                elif path in ('/api/model-history', '/api/workload'):
                    from model_history import model_history

                    model = q.get('model', [None])[0]
                    if model is not None and (not model or len(model) > 512):
                        raise ValueError()
                    with self.collector.optimizer.lock:
                        live = copy.deepcopy(self.collector.optimizer.live) or {}
                        raw = copy.deepcopy(self.collector.optimizer.raw)
                        mode = self.collector.optimizer.state['mode']
                    from workload import workload

                    report = workload if path == '/api/workload' else model_history
                    options = {}
                    if path == '/api/model-history':
                        scan = self.collector.optimizer.demand_auto.alerts.current(
                            live.get('account', ''), live.get('device', ''), now
                        )
                        options['signals'] = {r['model']: r for r in scan['models']}
                    data = report(
                        self.collector.optimizer.store,
                        live.get('account', ''),
                        live.get('device', ''),
                        start,
                        end,
                        now,
                        model,
                        **options,
                    )
                    if path == '/api/workload':
                        from model_pricing import enrich_workload

                        enrich_workload(
                            data, self.collector.network.snapshot('pricing') or None, now
                        )
                    data['tracking'] = self.collector.optimizer.tracking(raw, now)
                    data['switchingMode'] = mode
                    if path == '/api/model-history':
                        # Display only: a starting estimate at similar demand (History tab).
                        data['startingCurves'] = self.collector.starting_curves()
                elif path.endswith('/history'):
                    model = q.get('model', [''])[0]
                    if not model or len(model) > 512:
                        raise ValueError()
                    with self.collector.optimizer.lock:
                        live = copy.deepcopy(self.collector.optimizer.live) or {}
                    data = self.collector.optimizer.store.chart(
                        live.get('account', ''), live.get('device', ''), model, start, end, now
                    )
                else:
                    data = self.collector.optimizer.snapshot(start, end, self.remote_view)
                    if q.get('view') == ['run']:
                        data = run_view(data)
                    elif q.get('view') == ['zones']:
                        account, device = self.collector.demand_identity()
                        data = zones_view(
                            data,
                            self.collector.pay_calibration(account, device, now),
                            self.collector.hardware_class(),
                            self.collector.gemma_reference(account, device, now),
                            self.collector.mac_reference(account, device, now),
                            self.collector.tiny_traffic(account, device, now),
                            self.collector.pay_levels_view(),
                        )
                        data['classZones'] = self.collector.class_zones(data.get('cell'), now)
                        data['payCurves']['waves'] = waves_view(
                            self.collector.class_waves(data.get('cell'), now), data.get('currentModel')
                        )
                        # Display only: the Model demand card's starting zones (lib/pay-zones.ts).
                        data['startingCurves'] = self.collector.starting_curves()
                        # Display only: what the middle Mac of this class earned lately by load,
                        # shown beside the file's figure (Andrew, Oct 26; replaced pooledCurves).
                        data['typicalNow'] = self.collector.typical_now(data.get('cell'), now)
                        # Display only: Macs like yours, last 60 minutes (live_group.py).
                        data['liveGroup'] = self.collector.live_group()
                self.respond_json(data)
            except (ValueError, TypeError) as error:
                # Mostly a bad range, but also a reading the JSON can't carry (NaN): one line,
                # below warning level so it stays out of support reports.
                if request_notes.allow('400 ' + path) is not None:
                    log.info('Request refused (400): %s: %s', path, type(error).__name__)
                self.send_error(400)
            except Exception as error:
                # Uncaught, it dropped the connection: the phone got a bare 502 from Tailscale
                # Serve and nothing reached bloom.log (Oct 1, "Daily earnings could not be
                # refreshed").
                self.request_failed(path, error)
            return
        if path == '/api/remote':
            self.respond_json(
                self.remote.snapshot(self.remote_view)
                if self.remote
                else {'status': 'unavailable', 'canManage': False}
            )
            return
        if path == '/api/remote/qr.png':
            url = self.remote.snapshot().get('url') if self.remote else None
            if not url:
                self.send_error(404)
                return
            try:
                png = subprocess.run(
                    [str(ROOT / 'qr'), url], capture_output=True, timeout=5, check=True
                ).stdout
                self.send_response(200)
                self.send_header('Content-Type', 'image/png')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(png)
            except (OSError, subprocess.SubprocessError):
                self.send_error(503)
            return
        if path in ('/api/history', '/api/credits', '/api/network'):
            try:
                q = parse_qs(urlsplit(self.path).query)
                start = float(q.get('from', ['0'])[0])
                end = float(q.get('to', [str(time.time())])[0])
                if not finite(start) or not finite(end) or start < 0 or end <= start:
                    raise ValueError()
                if path == '/api/history':
                    kind = q.get('kind', ['hardware'])[0]
                    data = (
                        self.collector.history.hourly_output(start, end)
                        if kind == 'output'
                        else self.collector.history.chart(start, end, kind == 'network')
                    )
                elif path == '/api/credits':
                    if set(q) - {'from', 'to', 'page', 'limit', 'sort', 'category', 'model'} or any(
                        len(v) != 1 for v in q.values()
                    ):
                        raise ValueError()
                    page = max(1, min(100000, int(q.get('page', ['1'])[0])))
                    limit = max(1, min(250, int(q.get('limit', ['100'])[0])))
                    data = self.collector.history.credits(
                        self.collector.account,
                        start,
                        end,
                        page,
                        limit,
                        q.get('sort', ['newest'])[0],
                        q.get('category', ['all'])[0],
                        q.get('model', [None])[0],
                    )
                else:
                    data = self.collector.network.snapshot()
            except (ValueError, TypeError):
                self.send_error(400)
                return
            self.respond_json(data)
            return
        if path in ('/api/snapshot', '/api/health'):
            with self.collector.lock:
                data = (
                    {'service': 'bloom-dashboard', 'ready': self.collector.snapshot is not None}
                    if path.endswith('health')
                    else self.collector.snapshot
                )
            known = parse_qs(urlsplit(self.path).query).get('hours', [None])[0]
            if (
                data
                and path == '/api/snapshot'
                and known
                and data['monitor'].get('hoursRevision') == known
            ):
                data = {
                    **data,
                    'monitor': {k: v for k, v in data['monitor'].items() if k != 'hours'},
                }
            self.respond_json(data, 200 if data else 503)
            return
        candidate = (self.static_root / unquote(path).lstrip('/')).resolve()
        if candidate == self.static_root:
            candidate = candidate / 'index.html'
        if not candidate.is_relative_to(self.static_root) or not candidate.is_file():
            self.send_error(404)
            return
        types = {
            '.html': 'text/html; charset=utf-8',
            '.js': 'text/javascript',
            '.css': 'text/css',
            '.svg': 'image/svg+xml',
            '.png': 'image/png',
            '.woff2': 'font/woff2',
            '.webmanifest': 'application/manifest+json',
        }
        self.send_response(200)
        self.send_header('Content-Type', types.get(candidate.suffix, 'application/octet-stream'))
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Cache-Control', 'no-cache')
        self.send_body(candidate.read_bytes())


def parse_args(argv=None):
    args = argparse.ArgumentParser()
    args.add_argument('--port', type=int, default=8765)
    args.add_argument('--remote-port', type=int, default=8766)
    args.add_argument('--static', type=pathlib.Path, default=ROOT.parent / 'dist/local')
    args.add_argument('--dev', action='store_true')
    args.add_argument(
        '--data',
        type=pathlib.Path,
        default=pathlib.Path.home() / 'Library/Application Support/Bloom Dashboard Beta/history.sqlite3',
    )
    args.add_argument(
        '--setup-preview',
        action='store_true',
        help='Isolated first-run preview: no account, provider, network or optimizer workers.',
    )
    return args.parse_args(argv)


def main():
    # The long-lived collector holds a large heap; the default thresholds make the cyclic
    # collector walk it constantly (about a fifth of the idle CPU).
    gc.set_threshold(50000, 20, 20)
    args = parse_args()
    bloom_log.setup(args.data)
    try:
        run(args)
    except Exception:
        # The app discards stderr: a collector that fails leaves its reason in bloom.log.
        log.exception('The collector stopped with an error.')
        raise


def another_copy(pid):
    """Another BloomGauge holds the data folder or answers on the dashboard port: say so on the
    first line, which the app reads, and stop before opening the history. The app shows it
    and does not restart this copy."""
    log.warning(
        'Another BloomGauge is already running%s; this copy stops.',
        ' (process %d)' % pid if pid else '',
    )
    print(json.dumps({'error': 'another-copy', 'pid': pid}), flush=True)
    sys.exit(single_instance.ANOTHER_COPY_EXIT)


def run(args):
    parent = os.getppid()  # the app; read first, before it could go away
    folder = args.data.parent

    def listen(port):
        return ThreadingHTTPServer(('127.0.0.1', port), Handler)

    def lock():
        return single_instance.take_lock(folder)

    def dashboard():
        return single_instance.dashboard_server(listen, args.port, folder, locked)

    try:
        # The lock is held until this process ends; first, so a second copy never touches the
        # history. A collector left running without its app is stopped instead (taking_over).
        locked = single_instance.taking_over(lock, args.data, ROOT) is not None
        server = single_instance.taking_over(dashboard, args.data, ROOT)
    except single_instance.AnotherCopy as other:
        another_copy(other.pid)
    server.daemon_threads = True
    collector = Collector(
        home=args.data.parent / 'empty-home' if args.setup_preview else None,
        data_path=args.data,
        native_token=os.environ.pop('BLOOM_NATIVE_TOKEN', ''),
        usage_network_enabled=not args.setup_preview,
        discovery_enabled=not args.setup_preview,
        support_network_enabled=not args.setup_preview,
        forecast_enabled=not args.setup_preview,
    )
    Handler.collector = collector
    Handler.static_root = args.static.resolve()
    Handler.dev = args.dev
    Handler.setup_preview = args.setup_preview
    Handler.session_token = os.environ.pop('BLOOM_SESSION_TOKEN', '')
    remote = Remote(args.data.parent / 'remote-access.json', args.remote_port)
    Handler.remote = remote

    class PhoneHandler(Handler):
        remote_view = True

    def other_user():
        # BloomGauge for another user on this Mac holds both of its ports; the dashboard's says so.
        return server.server_port != args.port and single_instance.other_user_copy(args.port)

    # A phone port another app holds leaves phone access off; the dashboard still runs.
    phone, notice = single_instance.phone_server(
        lambda port: ThreadingHTTPServer(('127.0.0.1', port), PhoneHandler),
        args.remote_port,
        other_user,
    )
    if phone is not None:
        phone.daemon_threads = True
        threading.Thread(target=phone.serve_forever, daemon=True).start()
    else:
        remote.block(notice)
    if not args.setup_preview:
        remote.start()

    def quit_handler(*_):
        # One Quit: a second SIGTERM (an orphan's next start) must not cut the final save short.
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, quit_handler)
    signal.signal(signal.SIGINT, quit_handler)
    if args.setup_preview:
        collector.collect(time.time())
    else:
        collector.start()
    print(json.dumps({'url': f'http://127.0.0.1:{server.server_port}'}), flush=True)
    # If the app goes away (crash, force quit), stop as on Quit.
    single_instance.watch_parent(parent, lambda: os.kill(os.getpid(), signal.SIGTERM))
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        remote.stop.set()
        if phone is not None:
            phone.shutdown()
            phone.server_close()
        collector.close()
        server.server_close()
        collector.history.flush()  # under the history lock: other threads still write
        # A switch worker may be blocked in a model warm-up for up to 3 minutes, and the
        # app gives up on Quit after 30 s. Darkbloom's own commands finish without us,
        # and the next launch pauses automation after an interrupted switch, so stop here.
        worker = getattr(collector.optimizer, 'worker', None)
        if worker is not None and worker.is_alive() is True:
            worker.join(20)
            if worker.is_alive() is True:
                log.warning(
                    'Quitting during a model switch; the next launch will pause automatic switching.'
                )
                collector.history.flush()
                logging.shutdown()
                os._exit(0)


if __name__ == '__main__':
    main()
