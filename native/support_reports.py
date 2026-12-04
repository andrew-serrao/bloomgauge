"""Explicit problem reports. No telemetry or persistent queue.

Automatic sending happens only after the user opts in (auto_send), and then uses
the same allowlisted preview and single bounded send as a manual report. Automatic
reports are limited here, not in each browser window, so every window, the phone
view and app restarts share one record of what was already sent.

Preview freezes a tiny allowlisted JSON document in memory. Only a confirmed Send
with that preview's secret starts one bounded transport attempt. Retrying uses the
same bytes and per-report credential; nothing here runs on a collection tick.
"""

import copy
from datetime import datetime, timezone
import hashlib
import hmac
import json
import math
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

import diagnostics
from update_guard import (
    BLOCKING_RULES,
    LOCATIONS,
    MAX_REFUSALS,
    MAX_WAITING_HOURS,
    REFUSALS,
    UPDATE_STATUSES,
)

ENDPOINT = 'https://bloomformac.com/api/support/v1'
MAX_BYTES = 12 * 1024
MAX_JSON_DEPTH = 8
MAX_ACK_BYTES = 1024
MAX_PREVIEWS = 12
PREVIEW_SECONDS = 10 * 60
MAX_NEW_PER_HOUR = 5
# Automatic reports: the same problem at most once a day, the same kind of problem
# at most every six hours, and at most three a day in total.
AUTO_SAME_PROBLEM_SECONDS = 86400
AUTO_SAME_CATEGORY_SECONDS = 6 * 3600
AUTO_MAX_PER_DAY = 3
AUTO_LIMITED = (
    'Automatic reports are limited to one per problem a day, one per kind of problem '
    'every six hours and three a day. You can still send this report yourself.'
)
# During a Darkbloom-wide outage (network_health.py) the problems a Mac sees are the
# network's, not the Mac's: automatic reports wait; the user can still send one.
AUTO_OUTAGE = (
    'Automatic reports pause during a Darkbloom network problem, since there is nothing to '
    'fix on this Mac. You can still send this report yourself.'
)
# The earnings feed failing on Darkbloom's side (collector.earnings_on_darkbloom): five Macs
# auto-sent "connection · earnings" in one second on Oct 7 for one Darkbloom outage.
AUTO_DARKBLOOM_EARNINGS = (
    'Automatic reports wait while Darkbloom’s earnings feed isn’t answering, since there is '
    'nothing to fix on this Mac. You can still send this report yourself.'
)
TIMEOUT = 15
# Keep in step with lib/support-issues.ts supportCategories and the website's list
# (bloom-storefront lib/support-protocol.ts), which rejects a report it doesn't know.
CATEGORIES = {'manual', 'ui', 'connection', 'setup', 'model', 'action', 'validation'}
CONTEXTS = {
    'overview',
    'setup',
    'models',
    'phone',
    'earnings',
    'hardware',
    'network',
    'help',
    'unknown',
}
ERRORS = {
    'certificate',
    'authentication',
    'rate_limit',
    'timeout',
    'permission',
    'connection',
    'memory',
    'other',
    'none',
}
MEMORY_BANDS = {'up-to-16', '17-32', '33-64', '65-128', 'over-128', 'unknown'}
# diagnostics.actionReason: why a model or optimizer request failed, only on an 'action'
# report (lib/support-issues.ts actionReasons, actionFailure). The site's list
# (bloom-storefront lib/support-protocol.ts ACTION_REASONS) rejects the whole report for any
# other value, or for the key on any other category.
ACTION_REASONS = {'timeout', 'offline', 'busy', 'refused', 'incomplete', 'server-error', 'unknown'}
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}')
CHIP = re.compile(r'M\d{1,2}(?: Pro| Max| Ultra)?')


class SupportError(Exception):
    """Only fixed public messages reach the API, never transport/source errors."""

    MESSAGES = {
        'expired': (410, 'This review expired. Create and review a new report before sending.'),
        'busy': (409, 'A report is still being sent. Wait a moment before retrying.'),
        'rate_limited': (
            429,
            'Five new reports have been submitted in the last hour. Try again later.',
        ),
        'preview_limit': (
            429,
            'There are too many open report previews. Wait a few minutes and try again.',
        ),
        'unavailable': (503, 'Sending is unavailable here. No report was uploaded.'),
        'unconfirmed': (
            503,
            'Delivery could not be confirmed. Retry this same reviewed report to avoid duplicates.',
        ),
    }

    def __init__(self, status, report_id=None, message=None):
        self.status = status
        self.http_status, default = self.MESSAGES[status]
        message = message or default
        self.response = {'status': status, 'error': message}
        if report_id:
            self.response['reportId'] = report_id
        super().__init__(message)


STALE_FAILURE_SECONDS = 86400
STRATEGIES = {'manager', 'legacy'}
# guardianShadow: the Guardian shadow loop's counts (G11, private builds; Andrew, Sep 29), codes
# and counts only. G11-REPORT-FIELD-FOR-BK-RELEASE.md has the site's exact schema; the site
# checks each code against its list, this re-projection its shape.
SHADOW_KEYS = {
    'v',
    'on',
    'days',
    'steps',
    'agree',
    'timing',
    'shadowOnly',
    'liveOnly',
    'different',
    'excluded',
    'top',
    'p99ms',
    'autoOff',
}
# cpuP99ms (beta 57): optional, so a report from a Mac without it keeps the old exact shape.
SHADOW_OPTIONAL = {'cpuP99ms'}
SHADOW_COUNTS = (
    'days', 'steps', 'agree', 'timing', 'shadowOnly', 'liveOnly', 'different', 'excluded',
)  # fmt: skip
SHADOW_VERSION = re.compile(r'g11\.\d{1,2}')
SHADOW_CODE = re.compile(r'[a-z][a-z_]{0,15}(?:\.[a-z][a-z0-9_]{0,23}){0,2}')
SHADOW_TOP = 5
SHADOW_MAX = 10**6
# updateState: the app's own update (update_guard.NativeUpdateState.report_field), so a report
# says why an update hasn't installed (beta 51). Codes, a switch and two bounded counts.
UPDATE_KEYS = {'status', 'automatic', 'waitingHours', 'lastRefusal', 'refusals', 'location'}
# updateTiming (beta 57; NativeUpdateState.timing_field): whole hours since Sparkle last checked
# and the app's rule holding a waiting update. Its own field, so updateState keeps the exact
# shape the site checks.
TIMING_KEYS = {'hoursSinceCheck', 'blockingRule'}
# Newer optional diagnostics, the one the site is least likely to know first. A site whose
# exact key check doesn't know the first one a report carries answers 400; the report is then
# sent once more without it. updateTiming (beta 57) goes first: the site doesn't list it yet,
# while the storefront's main lists powerSurvey (beta 53), updateState (beta 51),
# guardianShadow, actionReason (Oct 1) and optimizerStrategy (beta 43).
OPTIONAL = (
    'updateTiming',
    'powerSurvey',
    'updateState',
    'guardianShadow',
    'actionReason',
    'optimizerStrategy',
)


def loads(body):
    """Bound JSON before parsing; interpreter recursion limits are not a budget."""
    if not isinstance(body, bytes) or not 0 < len(body) <= MAX_BYTES:
        raise ValueError('Invalid support request.')

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate key.')
            result[key] = value
        return result

    def constant(_):
        raise ValueError('Invalid number.')

    try:
        text = body.decode('utf-8', errors='strict')
        depth, quoted, escaped = 0, False, False
        for char in text:
            if quoted:
                if escaped:
                    escaped = False
                elif char == '\\':
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char in '{[':
                depth += 1
                if depth > MAX_JSON_DEPTH:
                    raise ValueError('Support JSON is too deeply nested.')
            elif char in '}]':
                depth -= 1
                if depth < 0:
                    raise ValueError('Invalid support JSON.')
        return json.loads(text, object_pairs_hook=unique, parse_constant=constant)
    except (UnicodeError, RecursionError) as error:
        raise ValueError('Invalid support request.') from error


def _dict(value):
    return value if type(value) is dict else {}


def _enum(value, allowed, fallback='unknown'):
    return value if type(value) is str and value in allowed else fallback


def _version(value):
    return value if type(value) is str and VERSION.fullmatch(value) else 'unknown'


def _text(value, maximum, multiline=False):
    if type(value) is not str or len(value) > maximum:
        raise ValueError('Invalid support text.')
    if any((ord(c) < 32 and not (multiline and c in '\n\r\t')) or ord(c) == 127 for c in value):
        raise ValueError('Invalid support text.')
    value.encode('utf-8', errors='strict')
    return value


def _count(value, maximum=SHADOW_MAX):
    return type(value) is int and 0 <= value <= maximum


def shadow_field(value):
    """The shadow loop's counts, re-projected with their exact shape (SHADOW_KEYS: codes,
    booleans and bounded counts), or None: absent, or anything else."""
    if type(value) is not dict or not SHADOW_KEYS <= set(value) <= SHADOW_KEYS | SHADOW_OPTIONAL:
        return None
    if 'cpuP99ms' in value and not _count(value['cpuP99ms'], 60000):
        return None
    if type(value['v']) is not str or not SHADOW_VERSION.fullmatch(value['v']):
        return None
    if type(value['on']) is not bool or type(value['autoOff']) is not bool:
        return None
    if not all(_count(value[k]) for k in SHADOW_COUNTS) or value['days'] > 30:
        return None
    if not _count(value['p99ms'], 60000) or type(value['top']) is not list:
        return None
    top = []
    for pair in value['top'][: SHADOW_TOP + 1]:
        if (
            type(pair) is not list
            or len(pair) != 2
            or type(pair[0]) is not str
            or not SHADOW_CODE.fullmatch(pair[0])
            or not _count(pair[1])
            or pair[1] < 1
            or pair[0] in (t[0] for t in top)
        ):
            return None
        top.append([pair[0], pair[1]])
    if len(top) > SHADOW_TOP:
        return None
    keys = sorted(set(value) - {'top'})
    return {**{k: value[k] for k in keys}, 'top': top}


def update_field(value):
    """The app's update state, re-projected with its exact shape (UPDATE_KEYS: codes, a switch
    and bounded counts), or None: absent, or anything else."""
    if type(value) is not dict or set(value) != UPDATE_KEYS:
        return None
    hours, refusals = value['waitingHours'], value['refusals']
    if (
        value['status'] not in UPDATE_STATUSES
        or type(value['automatic']) is not bool
        or not (hours is None or _count(hours, MAX_WAITING_HOURS))
        or not (value['lastRefusal'] == 'none' or value['lastRefusal'] in REFUSALS)
        or not _count(refusals, MAX_REFUSALS)
        or value['location'] not in LOCATIONS
    ):
        return None
    order = ('status', 'automatic', 'waitingHours', 'lastRefusal', 'refusals', 'location')
    return {k: value[k] for k in order}


# Readiness codes (B57, Oct 8): which gate keeps a session from counting. The site (BK Release,
# live Oct 8) rejects the whole report for any other value, so each maps onto its exact set.
WARMUP_STATUSES = ('ready', 'waiting', 'warming', 'cold', 'failed')
AUTOPILOT_PHASES = (
    'off', 'shadow', 'waiting', 'paused', 'active', 'transitioning', 'recovering', 'unknown',
)  # fmt: skip
READINESS_KEYS = (
    'warmupStatus',
    'pendingModel',
    'requestedModel',
    'identityVerified',
    'autopilotPhase',
    'advertisedCount',
)


def readiness(optimizer, provider, available=True):
    """The six readiness codes, never a model name. warmupStatus: BloomGauge's warm-up result
    for this provider session (null: none for it, or unknown). identityVerified: verified for
    this session (null: unknown). autopilotPhase: null below Darkbloom 0.9.15 or unread, any
    other word 'unknown'. advertisedCount: the models Darkbloom advertises ("0" when unknown)."""
    optimizer, provider = _dict(optimizer), _dict(provider)
    status = optimizer.get('warmupStatus')
    current = optimizer.get('warmupCurrentSession')
    identity = optimizer.get('identityVerified')
    session = optimizer.get('identityCurrentSession')
    phase = optimizer.get('autopilotPhase')
    count = provider.get('selectedModelCount')
    count = count if type(count) is int and count >= 0 else 0
    return {
        'warmupStatus': status
        if available and current is True and type(status) is str and status in WARMUP_STATUSES
        else None,
        'pendingModel': bool(available and optimizer.get('pendingCommand') is True),
        'requestedModel': bool(available and optimizer.get('requestedModel')),
        'identityVerified': (identity is True and session is True)
        if available and type(identity) is bool and type(session) is bool
        else None,
        'autopilotPhase': (phase if phase in AUTOPILOT_PHASES else 'unknown')
        if available and type(phase) is str
        else None,
        'advertisedCount': str(count) if count < 3 else '3+',
    }


def timing_field(value):
    """The app's update timing, re-projected with its exact shape (TIMING_KEYS: a bounded
    count of hours or None, and a rule code), or None: absent, or anything else."""
    if type(value) is not dict or set(value) != TIMING_KEYS:
        return None
    hours = value['hoursSinceCheck']
    if not (hours is None or _count(hours, MAX_WAITING_HOURS)) or not (
        type(value['blockingRule']) is str and value['blockingRule'] in BLOCKING_RULES
    ):
        return None
    return {'hoursSinceCheck': hours, 'blockingRule': value['blockingRule']}


def update_timing_report(collector):
    """The app's update timing for a problem report (timing_field), or None."""
    state = getattr(collector, 'update_state', None)
    if state is None:
        return None
    try:
        return timing_field(state.timing_field())
    except Exception:
        return None


def update_report(collector):
    """The app's update state for a problem report (update_field), or None: an app without
    updates, one that hasn't told this collector yet, or anything unreadable."""
    state = getattr(collector, 'update_state', None)
    if state is None:
        return None
    try:
        return update_field(state.report_field())
    except Exception:
        return None


def summary(value, available=True):
    """Re-project every nested field; never forward the full diagnostic export."""
    data = _dict(value)
    app, hardware = _dict(data.get('app')), _dict(data.get('hardware'))
    provider, optimizer = _dict(data.get('provider')), _dict(data.get('optimizer'))
    failure, sources = _dict(optimizer.get('lastSwitchFailure')), _dict(data.get('sources'))
    age = failure.get('ageSeconds')
    if type(age) in (int, float) and age > STALE_FAILURE_SECONDS:
        # A day-old switch failure isn't what this report is about; old ones
        # otherwise ride along on every report, update after update.
        failure = {}
    os_version = app.get('macOS')
    os_major = (
        int(os_version.split('.')[0])
        if type(os_version) is str and re.fullmatch(r'\d{1,2}(?:\.\d{1,3}){0,2}', os_version)
        else 0
    )
    chip = hardware.get('chip')
    chip = chip.removeprefix('Apple ') if type(chip) is str else ''
    memory = hardware.get('memoryTotalGB')
    band = 'unknown'
    if type(memory) in (int, float) and math.isfinite(memory) and 0 < memory <= 4096:
        band = next(
            (
                label
                for ceiling, label in (
                    (16, 'up-to-16'),
                    (32, '17-32'),
                    (64, '33-64'),
                    (128, '65-128'),
                )
                if memory <= ceiling
            ),
            'over-128',
        )
    survey = diagnostics.power_survey(hardware.get('powerSurvey'))
    report = {
        'available': bool(available),
        'osMajor': os_major,
        'chipFamily': chip if CHIP.fullmatch(chip) else 'Other',
        'memoryBand': band,
        'providerOnline': provider.get('online') if type(provider.get('online')) is bool else None,
        'providerVersion': _version(provider.get('version')),
        'optimizerMode': _enum(optimizer.get('mode'), diagnostics.MODES),
        'optimizerStrategy': _enum(optimizer.get('strategy'), STRATEGIES),
        'optimizerStatus': _enum(optimizer.get('status'), diagnostics.STATUSES),
        'failureCode': _enum(failure.get('code'), diagnostics.SWITCH_FAILURE_CODES)
        if failure
        else ('none' if available else 'unknown'),
        'recoveryCode': _enum(failure.get('recoveryCode'), diagnostics.RECOVERY_CODES)
        if failure
        else ('none' if available else 'unknown'),
        'sources': [
            {
                'name': name,
                'status': _enum(_dict(sources.get(name)).get('status'), diagnostics.STATUSES),
                'error': _enum(_dict(sources.get(name)).get('errorCategory'), ERRORS, 'none'),
            }
            for name in ('earnings', 'monitor', 'network')
        ],
        **readiness(optimizer, provider, available),
    }
    # Only a Mac whose helper found no power key has one: the candidate keys it does have.
    if survey is not None:
        report['powerSurvey'] = survey
    return report


def shadow_report(collector):
    """G11's counts for a problem report (guardian_shadow.report_field, re-projected by
    shadow_field), or None: a build without the shadow loop, or it couldn't say."""
    shadow = getattr(collector, 'guardian_shadow', None)
    if shadow is None:
        return None
    try:
        return shadow_field(shadow.report_field())
    except Exception:
        return None


class _MemoryStore:
    """history.cache's interface, for a reporter without a collector (tests)."""

    def __init__(self):
        self.data = {}

    def __call__(self, key, data=None):
        if data is None:
            return self.data.get(key)
        self.data[key] = data
        return data


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _transport(url, body, headers, timeout):
    # A fixed destination, normal system TLS validation, no proxy credentials and
    # no redirects. Do not log response bodies, headers or raw exceptions.
    if url != ENDPOINT or len(body) > MAX_BYTES:
        raise ValueError('Invalid report destination.')
    request = urllib.request.Request(
        ENDPOINT, data=body, headers={**headers, 'User-Agent': 'BloomSupport/1.0'}, method='POST'
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            if response.status != 200:
                return response.status, None
            payload = response.read(MAX_ACK_BYTES + 1)
            if len(payload) > MAX_ACK_BYTES:
                return 200, None
            return 200, loads(payload)
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        return code, None


class SupportReports:
    def __init__(
        self,
        collector,
        network_enabled=True,
        transport=None,
        now=None,
        monotonic=None,
        capture=None,
        store=None,
        shadow=None,
        updates=None,
        update_timing=None,
    ):
        self.collector = collector
        # Small persistent records: the opt-in and what was sent automatically.
        self.store = store or (collector.history.cache if collector is not None else _MemoryStore())
        self.network_enabled = network_enabled
        self.transport = transport or _transport
        self.now = now or time.time
        self.clock = monotonic or time.monotonic
        self.capture = capture or (
            lambda remote: diagnostics.build_report(
                collector, include_earnings=False, remote=remote
            )
        )
        # G11's counts (guardianShadow): only ever built here, for a problem report, never
        # in the Diagnostics export that capture() also makes (review S5).
        self.shadow = shadow or (lambda: shadow_report(collector))
        # The app's update state (updateState): why an update hasn't installed (beta 51).
        self.updates = updates or (lambda: update_report(collector))
        # When Sparkle last checked and what holds a waiting update (updateTiming, beta 57).
        self.update_timing = update_timing or (lambda: update_timing_report(collector))
        self.lock = threading.RLock()
        self.previews = {}
        self.submissions = []
        self.inflight = None
        self.closed = False

    AUTO_KEY = 'support-auto-send-v1'
    AUTO_SENT_KEY = 'support-auto-sent-v1'

    def auto_status(self):
        saved = self.store(self.AUTO_KEY)
        enabled = isinstance(saved, dict) and saved.get('enabled') is True
        return {'autoSend': enabled and self.network_enabled}

    def set_auto(self, data):
        """Opt in or out of sending future problem reports without a tap."""
        if (
            type(data) is not dict
            or set(data) != {'autoSend'}
            or type(data['autoSend']) is not bool
        ):
            raise ValueError('Choose whether to send reports automatically.')
        self.store(self.AUTO_KEY, {'enabled': data['autoSend'], 'changedAt': self.now()})
        return self.auto_status()

    @staticmethod
    def _problem(category, safe, version):
        # The page the user happened to be on and moment-to-moment status are left
        # out, so the same underlying problem counts once.
        key = [
            category,
            version,
            safe['providerOnline'],
            safe['failureCode'],
            safe['recoveryCode'],
            [(s['name'], s['error']) for s in safe['sources']],
        ]
        return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:16]

    def _auto_sent(self):
        saved = self.store(self.AUTO_SENT_KEY)
        now = self.now()
        return [
            item
            for item in (saved if isinstance(saved, list) else [])[-50:]
            if isinstance(item, dict)
            and type(item.get('at')) in (int, float)
            and 0 <= now - item['at'] < AUTO_SAME_PROBLEM_SECONDS
            and type(item.get('category')) is str
            and type(item.get('problem')) is str
        ]

    def _network_outage(self):
        health = getattr(self.collector, 'network_health', None)
        try:
            return bool(health and health.outage())
        except Exception:
            return False

    def _darkbloom_earnings(self, category, context):
        if (category, context) != ('connection', 'earnings'):
            return False
        check = getattr(self.collector, 'earnings_on_darkbloom', None)
        try:
            return bool(check and check())
        except Exception:
            return False

    def _auto_allowed(self, category, problem):
        sent, now = self._auto_sent(), self.now()
        return self.auto_status()['autoSend'] and not (
            len(sent) >= AUTO_MAX_PER_DAY
            or any(item['problem'] == problem for item in sent)
            or any(
                item['category'] == category and now - item['at'] < AUTO_SAME_CATEGORY_SECONDS
                for item in sent
            )
        )

    def _release_auto(self, report_id):
        kept = [item for item in self._auto_sent() if item.get('report') != report_id]
        self.store(self.AUTO_SENT_KEY, kept)

    def _prune(self):
        now = self.clock()
        self.previews = {
            key: value
            for key, value in self.previews.items()
            if now < value['expires'] or key == self.inflight
        }
        self.submissions = [at for at in self.submissions if now - at < 3600]

    def preview(self, data, remote=False):
        fields = {'category', 'context', 'description', 'contact'}
        if (
            type(data) is not dict
            or not fields <= set(data)
            or set(data) - fields - {'automatic', 'actionReason'}
        ):
            raise ValueError('Invalid support preview.')
        automatic = data.get('automatic', False)
        if type(automatic) is not bool or (automatic and (data['description'] or data['contact'])):
            raise ValueError('Invalid support preview.')
        category, context = data['category'], data['context']
        if (
            _enum(category, CATEGORIES, '') != category
            or _enum(context, CONTEXTS, '') != context
            or not category
            or not context
        ):
            raise ValueError('Invalid support context.')
        # Why the request failed: an action report's own field, never on another category.
        reason = data.get('actionReason')
        if 'actionReason' in data and (
            category != 'action' or type(reason) is not str or reason not in ACTION_REASONS
        ):
            raise ValueError('Invalid support preview.')
        description = _text(data['description'], 2000, multiline=True)
        contact = _text(data['contact'], 254)
        if automatic and self._network_outage():
            raise SupportError('rate_limited', message=AUTO_OUTAGE)
        if automatic and self._darkbloom_earnings(category, context):
            raise SupportError('rate_limited', message=AUTO_DARKBLOOM_EARNINGS)
        with self.lock:
            self._prune()
            if self.closed:
                raise SupportError('unavailable')
            if len(self.previews) >= MAX_PREVIEWS:
                raise SupportError('preview_limit')
            try:
                captured = self.capture(bool(remote))
                safe = summary(captured)
                version = _version(_dict(_dict(captured).get('app')).get('version'))
            except Exception:
                safe, version = summary({}, available=False), _version(diagnostics.app_version())
            if reason is not None:
                safe['actionReason'] = reason
            # G11's counts ride only in a problem report reviewed on this Mac while reports can
            # be sent: never in the Diagnostics export, never on the phone (review S5).
            if self.network_enabled and not remote:
                try:
                    shadow = shadow_field(self.shadow())
                except Exception:
                    shadow = None
                if shadow is not None:
                    safe['guardianShadow'] = shadow
            try:
                update = update_field(self.updates())
            except Exception:
                update = None
            if update is not None:
                safe['updateState'] = update
            try:
                timing = timing_field(self.update_timing())
            except Exception:
                timing = None
            if timing is not None:
                safe['updateTiming'] = timing
            problem = self._problem(category, safe, version) if automatic else None
            if automatic and not self._auto_allowed(category, problem):
                raise SupportError('rate_limited', message=AUTO_LIMITED)
            report_id, review_token = secrets.token_hex(16), secrets.token_hex(32)
            report = {
                'schema': 1,
                'id': report_id,
                'generatedAt': datetime.fromtimestamp(self.now(), timezone.utc)
                .isoformat(timespec='seconds')
                .replace('+00:00', 'Z'),
                'appVersion': version,
                'surface': 'phone' if remote else 'mac',
                'category': category,
                'context': context,
                'description': description,
                'contact': contact,
                'diagnostics': safe,
            }
            body = json.dumps(
                report, ensure_ascii=False, allow_nan=False, separators=(',', ':')
            ).encode('utf-8')
            if len(body) > MAX_BYTES:
                raise ValueError('Support report is too large.')
            # The same report without its first optional field (OPTIONAL: updateTiming when it
            # has one, else powerSurvey, updateState, ...), for a site that
            # doesn't accept that field yet (its schema check is exact): sent only after a 400
            # for the full body.
            legacy = copy.deepcopy(report)
            newest = next((k for k in OPTIONAL if k in legacy['diagnostics']), None)
            legacy['diagnostics'].pop(newest, None)
            legacy_body = json.dumps(
                legacy, ensure_ascii=False, allow_nan=False, separators=(',', ':')
            ).encode('utf-8')
            self.previews[report_id] = {
                'token': review_token,
                'secret': secrets.token_hex(32),
                'body': body,
                'legacyBody': legacy_body,
                'remote': bool(remote),
                'expires': self.clock() + PREVIEW_SECONDS,
                'attempted': False,
                'sent': False,
                'automatic': automatic,
                'category': category,
                'problem': problem,
            }
            return {'report': copy.deepcopy(report), 'reviewToken': review_token}

    def send(self, data, remote=False, preview_only=False):
        if (
            type(data) is not dict
            or set(data) != {'reportId', 'reviewToken', 'confirmed'}
            or data['confirmed'] is not True
        ):
            raise ValueError('Review and confirm the support report first.')
        report_id, token = data['reportId'], data['reviewToken']
        if (
            type(report_id) is not str
            or not re.fullmatch(r'[0-9a-f]{32}', report_id)
            or type(token) is not str
            or not re.fullmatch(r'[0-9a-f]{64}', token)
        ):
            raise ValueError('Invalid support review.')
        with self.lock:
            self._prune()
            if preview_only or not self.network_enabled or self.closed:
                raise SupportError('unavailable', report_id)
            entry = self.previews.get(report_id)
            if (
                not entry
                or self.clock() >= entry['expires']
                or entry['remote'] != bool(remote)
                or not hmac.compare_digest(entry['token'], token)
            ):
                raise SupportError('expired', report_id)
            if entry['sent']:
                return {'status': 'sent', 'reportId': report_id}
            if self.inflight is not None:
                raise SupportError('busy', report_id)
            # Automatic reports have their own limit and never use up the manual one.
            if (
                not entry['attempted']
                and not entry['automatic']
                and len(self.submissions) >= MAX_NEW_PER_HOUR
            ):
                raise SupportError('rate_limited', report_id)
            if not entry['attempted'] and entry['automatic']:
                # Checked again here: two windows can preview the same problem at once.
                # Reserved before sending so they can't both send; released below
                # if delivery isn't confirmed, so a failed send doesn't use up the limit.
                if not self._auto_allowed(entry['category'], entry['problem']):
                    raise SupportError('rate_limited', report_id, AUTO_LIMITED)
                sent = {
                    'at': self.now(),
                    'category': entry['category'],
                    'problem': entry['problem'],
                    'report': report_id,
                }
                self.store(self.AUTO_SENT_KEY, self._auto_sent() + [sent])
            elif not entry['attempted']:
                self.submissions.append(self.clock())
            entry['attempted'] = True
            self.inflight = report_id
            finished = threading.Event()

            def attempt():
                accepted = False
                try:
                    headers = {
                        'Authorization': 'Bearer ' + entry['secret'],
                        'Content-Type': 'application/json',
                    }
                    status, ack = self.transport(ENDPOINT, entry['body'], headers, TIMEOUT)
                    if status == 400 and entry.get('legacyBody'):
                        # The site's schema predates the newest field: send what it knows.
                        # From now on this report is that body, so a retry after a lost
                        # acknowledgement resends exactly what the site may have stored.
                        entry['body'], entry['legacyBody'] = entry['legacyBody'], None
                        status, ack = self.transport(ENDPOINT, entry['body'], headers, TIMEOUT)
                    accepted = (
                        type(status) is int
                        and status == 200
                        and type(ack) is dict
                        and set(ack) == {'status', 'reportId'}
                        and ack['status'] == 'sent'
                        and ack['reportId'] == report_id
                    )
                except Exception:
                    pass
                finally:
                    with self.lock:
                        entry['sent'] = accepted
                        self.inflight = None
                        if entry['automatic'] and not accepted:
                            # A retry is checked against the limit and reserved again.
                            self._release_auto(report_id)
                            entry['attempted'] = False
                    finished.set()

            # At most one worker exists, only after explicit confirmation. The
            # wait cap includes DNS/connect/body stalls. An unresolved attempt is
            # not replaced or queued; a late matching acknowledgement is retained.
            worker = threading.Thread(target=attempt, name='BloomGauge support send', daemon=True)
            try:
                worker.start()
            except Exception:
                self.inflight = None
                raise SupportError('unavailable', report_id) from None
        # Up to two sends (the older-site fallback), each with its own timeout.
        if not finished.wait(2 * TIMEOUT + 1):
            raise SupportError('unconfirmed', report_id)
        with self.lock:
            if entry['sent']:
                return {'status': 'sent', 'reportId': report_id}
        raise SupportError('unconfirmed', report_id)

    def close(self):
        with self.lock:
            self.closed = True
            self.previews.clear()
