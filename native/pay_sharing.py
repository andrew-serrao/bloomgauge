"""Pay summaries: share this Mac's per-model pay curves so BloomGauge's starting estimates
(shared-priors.json) improve for everyone. In the app they are part of "anonymous usage data",
with a link to the privacy notice for the details (Andrew, Oct 3 11:48: "on by default,
similar to how our usage/button pressing data is gathered ... all of this to be in one
agreement when you set up BloomGauge ... For existing users, same process we did for that
feature usage tracking").

A summary holds, per model with 2+ steady warm hours in the last 30 days, the fitted curve
(level, exponent, typical spread), warm hours and period count, and (from 1.63, Andrew Oct 22) its
steady pay by demand band (`bins`: warm hours and $ per warm hour in each of the public file's 8
demand bands, left out under half an hour), plus chip family, memory band, BloomGauge
version and (from 1.63, Andrew Oct 22) `basis` (whether Darkbloom's no-work minutes were left
out: 'verdict', or 'all' without its records) and `darkbloomVersion` (its pay rules change by
version). With the Darkbloom console sign-in (from 1.64, Andrew Oct 23) a model also carries
`ttft`: median and 90th percentile first-token time in ms and the hours behind it, from minutes
this Mac had only that model loaded (`ttft_by_model`). No account or device IDs, balances, times or individual payments. A
random ID and secret, separate from every other BloomGauge ID, let this Mac replace its summary
or delete it.

Only time the model was loaded and could serve counts (Andrew, Oct 3: "only count Mac's ... that
have the model loaded and can serve with no issues"): minutes the model was warm on this Mac for
the whole minute (opt_ready_minutes, recorded only with both daemon endpoints ready), less the
5-minute epochs Darkbloom's own records call dark (`dark_minutes`: no paid job from this Mac and
no base reward settled for the epoch, `paid_epochs`). Warm minutes without work still count,
at $0: low pay at low demand is real data.

Consent, as for anonymous feature counts (feature_counts.py), nothing sent before it:
- A new install: the setup screen's consent line says BloomGauge shares anonymous usage data
  to improve the app and its estimates; its Agree (/api/setup's complete, collector.py) is
  `agree`: on. No checkbox, no card.
- An install updated from an older build has no choice of its own (`choice` None): it follows
  anonymous usage data (`sharing`: feature_counts.FeatureCounts.on, i.e. usage sharing accepted
  or the usage data switch on). Andrew, Wed Oct 7: "On pay summaries, just turn it on for anyone
  who accepted to share anonymous data". On through it, the random ID and secret are made at the
  first send (an `AUTO` record, still no choice of its own); anonymous usage data turned off
  stops the summaries at once and the next `tick` deletes the website's copy, then forgets the
  ID. Without anonymous usage data it is off, and asked once, quietly (feature_counts.Ask,
  together with anonymous usage data when that has no answer either, else on its own): Sure is
  on, No thanks off (`answer`); ignored, it stays off and may show again. An own choice always
  wins: someone who shared before (the old "Improve starting estimates" opt-in) stays on;
  someone who said No thanks, turned it off, or said "Not now" to the old card
  (LEGACY_INVITATION_KEY) stays off and is never asked.
- The one "Share anonymous usage data" switch in More → Settings → Privacy (`action`; the page
  sends feature counts' switch with it, lib/usage-data.ts): the person's own choice either way.
  The phone may turn it off, never on.
- The setup preview (enabled=False) and a test build (installation.test_build) keep and send
  nothing, and have no switch or ask.

Sending: at most once a week, from the collector's opportunity loop (`tick`); failures wait six
hours and nothing is queued. Nothing is sent before this Mac has a model to summarize. Turned
off (the switch, a No thanks, or anonymous usage data off on a Mac without its own choice),
nothing more is sent from that moment, even offline. The website's copy, when one may exist, is
deleted then if the website answers, else from `tick` every six hours until it confirms (204,
or 404: already gone); only then are the ID and secret forgotten. A reply the website didn't
accept is kept as the record's `lastError` (method, status, time) and logged at most once a day
per kind of reply, never with the ID or secret.
"""

import json
import logging
import pathlib
import re
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request

import demand_curves as curves
from demand_baselines import read_view, network_minutes
from earnings_forecast import read_paid_evidence
import installation
import model_combinations
import shared_priors

try:  # Guardian G3 (private until released): Darkbloom's own per-epoch verdict, from its records
    import guardian_verdict
except Exception:  # the public build: the warm flag alone decides
    guardian_verdict = None

log = logging.getLogger('bloom.pay_sharing')

ENDPOINT = 'https://bloomformac.com/api/pay-summaries/v1'
CACHE_KEY = 'pay-sharing-v1'
# A record's `enabled` while it follows anonymous usage data, with no choice of its own (an
# older build reads it as off: a downgrade fails closed).
AUTO = 'auto'
# The old one-time "Improve starting estimates" card's answer (Oct 1 to beta 51): "Not now".
LEGACY_INVITATION_KEY = 'pay-invitation-v1'
TIMEOUT = 15
SEND_EVERY = 7 * 86400
RETRY_AFTER = 6 * 3600
MAX_MODELS = 32
# The website refuses a body over 12,288 bytes (lib/support-protocol.ts MAX_SUPPORT_BYTES). With the
# demand bands a Mac with many models could pass it, so the models with the fewest hours go first.
MAX_BODY = 11_500
VERSION = re.compile(r'\d{1,3}\.\d{1,3}\.\d{1,4}')
# The website's chipFamily rule: anything else goes as 'Other'.
CHIP = re.compile(r'M\d{1,2}(?: Pro| Max| Ultra)?')
# A reply the website didn't accept is logged at most this often (per method and status).
LOG_EVERY = 86400
# A base reward settles a few minutes after its epoch (G3 leaves the last 5-7 minutes pending):
# with a verdict, newer minutes wait for the next summary.
PENDING_SECONDS = 600
# A model's `ttft` needs this many hours of qualifying minutes (the same two hours as its curve).
TTFT_MIN_HOURS = 2
# The switch turned off waits this long for a send in progress (at most TIMEOUT) to finish.
OFF_WAIT = 20


class SharingError(Exception):
    MESSAGES = {
        'phone': (403, 'Turn this on in BloomGauge on your Mac.'),
        'unavailable': (503, 'This isn’t available in this copy of BloomGauge.'),
        'busy': (409, 'A change is still being sent. Wait a moment and try again.'),
    }

    def __init__(self, status):
        self.status = status
        self.http_status, message = self.MESSAGES[status]
        super().__init__(message)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _transport(method, url, body, headers, timeout):
    if url != ENDPOINT or method not in ('POST', 'DELETE'):
        raise ValueError('Unsupported pay summary request.')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    request = urllib.request.Request(
        url, data=body, headers={**headers, 'User-Agent': 'BloomPriors/1.0'}, method=method
    )
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status
    except urllib.error.HTTPError as error:
        code = error.code
        error.close()
        return code


def _identity(saved):
    """The record has the random ID and secret a summary goes with."""
    return (
        isinstance(saved.get('id'), str)
        and re.fullmatch(r'[0-9a-f]{32}', saved['id']) is not None
        and isinstance(saved.get('secret'), str)
        and re.fullmatch(r'[0-9a-f]{64}', saved['secret']) is not None
    )


def valid_on(saved):
    """A saved "on", the person's own: the random ID and secret this Mac's summary goes with."""
    return isinstance(saved, dict) and saved.get('enabled') is True and _identity(saved)


def following(saved):
    """A record kept while following anonymous usage data (no choice of its own): `AUTO`, with
    or without an ID and secret (none once forgotten)."""
    return isinstance(saved, dict) and saved.get('enabled') == AUTO


def valid_auto(saved):
    """A record following anonymous usage data that a summary may have gone with."""
    return following(saved) and _identity(saved)


def copy_may_exist(saved):
    """The website may hold a summary for this record: a send was tried."""
    return bool(saved.get('tried')) or saved.get('lastSentAt') is not None


def deleting(saved):
    """The person's own "off" whose website copy isn't confirmed deleted yet: it keeps the ID
    and secret until it is (`tick`)."""
    return (
        isinstance(saved, dict)
        and saved.get('enabled') is False
        and _identity(saved)
        and copy_may_exist(saved)
    )


def chip_family(value):
    """The chip family as the website accepts it (^M\\d{1,2}( Pro| Max| Ultra)?$ or "Other"):
    anything else is sent as "Other"."""
    return value if isinstance(value, str) and CHIP.fullmatch(value) else 'Other'


def dark_minutes(db, account, device, start, end):
    """The minutes in [start, end) Darkbloom's own records call dark on this Mac, decided per
    5-minute UTC epoch (Darkbloom settles base rewards per epoch), so an epoch counts or is
    left out whole:
    - an epoch with a paid job from this Mac is never dark. "No base row" isn't "couldn't
      serve": a settlement snapshot under memory pressure, under 90% connected after a restart,
      or settled late leaves paid epochs without one (5% of paid warm minutes on Andrew's Mac,
      BK Guardian's review of 299d3b1);
    - an epoch with a base reward row is ready (served, maybe without work: counts at $0);
    - any other epoch is dark.
    A base row is matched to the epoch it paid for with Guardian G3's exact rule (`paid_epochs`:
    Darkbloom settles [s - offset - 300, s - offset) at the instant s, and rows land 20-290 s
    after an epoch ends), with the settlement phase of the rows around it, since the phase moves
    whenever Darkbloom restarts its coordinator; with under 3 rows to find a phase, G3's minute
    rule (minute_states: a row at t marks (t-300, t]).
    A set of minute starts, or None when there is no verdict to go by: without G3 (the public
    build), with another Mac on the account anywhere in the range (its base rows can't be told
    apart: jobs from providers never verified as this Mac's, older than 15 minutes, or two base
    rows in one settlement), or with no base reward in the range. Read only."""
    if guardian_verdict is None or not account or not device or not end > start:
        return None

    def query(sql, args):
        try:
            return db.execute(sql, args).fetchall()
        except sqlite3.Error:
            return None

    # Another Mac on the account over the whole range, not only G3's last day (account_shared).
    others = query(
        """SELECT COUNT(*) FROM opt_credits c WHERE c.account=? AND c.at>=? AND c.at<?
        AND c.model!='base_reward' AND c.provider!='' AND NOT EXISTS(
        SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)""",
        (account, start, end - 900, device),
    )
    if not others or others[0][0] >= guardian_verdict.SHARED_MIN_JOBS:
        return None
    epoch = guardian_verdict.EPOCH_SECONDS
    base = query(
        "SELECT at FROM credits WHERE account=? AND at>=? AND at<? AND model='base_reward' "
        'ORDER BY at',
        (account, start, end + PENDING_SECONDS),
    )
    base = [r[0] for r in base or () if curves.finite(r[0])]
    # Two rows in one settlement: another Mac's base rewards, earlier in the range.
    if not base or any(b - a < 60 for a, b in zip(base, base[1:])):
        return None
    jobs = query(
        """SELECT DISTINCT CAST(c.at/60 AS INT) FROM opt_credits c
        WHERE c.account=? AND c.at>=? AND c.at<? AND c.model!='base_reward'
          AND EXISTS(SELECT 1 FROM opt_identity i WHERE i.device=? AND i.provider=c.provider)""",
        (account, start - epoch, end + epoch, device),
    )
    if jobs is None:
        return None
    job_minutes = [r[0] for r in jobs]
    paid = {m * 60 // epoch for m in job_minutes}
    first = int(start // 60)
    minutes = [(first + i) * 60 for i in range(int(end // 60) - first)]
    ready = paid_epochs(base)
    if ready is not None:
        dark = (m for m in minutes if m // epoch not in ready)
    else:
        states = guardian_verdict.minute_states(first, len(minutes), job_minutes, base)
        dark = (m for m, state in zip(minutes, states) if state == 'D')
    return {m for m in dark if m // epoch not in paid}


def paid_epochs(base):
    """The 5-minute UTC epochs (start // 300) that sorted base reward rows paid for, or None
    with under 3 rows to find the settlement phase.

    Darkbloom settles the epoch [s - offset - 300, s - offset) at the instant s
    (guardian_verdict.paid_epoch_end), but its phase (offset) moves whenever its coordinator
    restarts: 8 to 253 s a day on Andrew's Mac (BK Guardian's re-check of f171dee), so one phase
    for 30 days put 19% of rows in the wrong epoch. Each row uses the phase of its neighbours,
    with G3's own rule (guardian_verdict.row_phases): the rows up to it or the rows from it on,
    whichever phase is nearer its own, so the rows on either side of a phase change each keep
    their own; the phase of all rows when neither has 3."""
    phases = guardian_verdict.row_phases(base)
    if phases is None:
        return None
    epoch = guardian_verdict.EPOCH_SECONDS
    return {guardian_verdict.paid_epoch_end(at, p) // epoch - 1 for at, p in zip(base, phases)}


def serving(evidence, dark, now):
    """Each model's warm minutes that count: all of them without a verdict (dark None), else
    the settled ones Darkbloom didn't call dark."""
    if dark is None:
        return evidence
    settled = now - PENDING_SECONDS
    return {
        model: {
            **rows,
            'minutes': [
                m
                for m in rows.get('minutes', [])
                if m['at'] + 60 <= settled and int(m['at'] // 60) * 60 not in dark
            ],
        }
        for model, rows in evidence.items()
    }


def quantile(values, q):
    """The q-quantile (0 to 1) of a non-empty list, by linear interpolation between ranks."""
    ordered = sorted(values)
    at = (len(ordered) - 1) * q
    low = int(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def ttft_by_model(db, account, device, evidence, start, end):
    """Each model's first-token time as {model: {'p50', 'p90', 'hours'}} (ms), from this Mac's
    one smoothed figure (ttft_history, source 'mac', recorded only while BloomGauge is signed in
    to the Darkbloom console). That figure blends every model on the Mac, so a minute counts for a
    model only when it was the only model loaded in that minute and in the one before (the figure
    is a moving average), and it served a request in the minute (else the figure is stale). A
    model with under TTFT_MIN_HOURS of such minutes, or a Mac with no sign-in, gets nothing: the
    field is left out, never zeros. `evidence` is `serving`'s output. Read only."""
    try:
        samples = dict(
            db.execute(
                "SELECT at,ms FROM ttft_samples WHERE source='mac' AND model='' AND at>=? AND at<?",
                (int(start), int(end)),
            )
        )
        if not samples:
            return {}
        loaded = {}
        for at, models in db.execute(
            'SELECT at,COUNT(*) FROM opt_ready_minutes WHERE account=? AND device=? AND at>=? AND at<? '
            'GROUP BY at',
            (account, device, int(start) - 60, int(end)),
        ):
            loaded[at] = models
    except sqlite3.Error:
        return {}
    out = {}
    for model, rows in evidence.items():
        solo = {m['at'] for m in rows.get('minutes', []) if loaded.get(m['at']) == 1}
        values = [
            samples[at]
            for m in rows.get('minutes', [])
            if (at := m['at']) in solo
            and (m.get('requests') or 0) > 0
            and at - 60 in solo
            and curves.finite(samples.get(at))
            and samples[at] > 0
        ]
        if len(values) * 60 >= TTFT_MIN_HOURS * 3600:
            out[model] = {
                'p50': round(quantile(values, 0.5)),
                'p90': round(quantile(values, 0.9)),
                'hours': round(len(values) / 60, 1),
            }
    return out


class PaySharing:
    """One per collector. `enabled` False (the setup preview), or a test build
    (installation.test_build): nothing kept or sent, no switch or ask. `network_enabled` False:
    nothing sent. `sharing`: () -> True while anonymous usage data is on
    (feature_counts.FeatureCounts.on; anything else, or an error: off), which a Mac without its
    own choice follows. Tests inject `transport` (method, url, body, headers, timeout) -> status,
    `now`, `curves_source` (now) -> {model: curve} and `priors` (shared-priors.json)."""

    def __init__(
        self,
        collector,
        enabled=True,
        network_enabled=True,
        transport=None,
        now=None,
        curves_source=None,
        priors=shared_priors.PATH,
        sharing=None,
        darkbloom_version=None,
    ):
        self.collector = collector
        self.sharing = sharing
        self.enabled = enabled is True and not installation.test_build()
        self.network_enabled = network_enabled is True
        self.transport = transport or _transport
        self.now = now or time.time
        self.curves_source = curves_source or self._own_curves
        self.darkbloom_version = darkbloom_version or self._darkbloom_version
        self.basis = None  # 'verdict' or 'all', set by _own_curves: which minutes counted
        self.priors = priors
        # One change or send at a time (a send or a deletion may wait on the website).
        self.lock = threading.Lock()
        self.logged = None  # (method, status, at) of the last reply logged

    # -- consent ----------------------------------------------------------------------------

    def _record(self):
        return self.collector.history.cache(CACHE_KEY)

    def _saved(self):
        """The record a summary goes with: the person's own "on", or one kept while following
        anonymous usage data. None otherwise."""
        saved = self._record()
        return saved if valid_on(saved) or valid_auto(saved) else None

    def sharing_on(self):
        """Anonymous usage data is on (feature_counts.FeatureCounts.on). Fails closed."""
        try:
            return self.sharing is not None and self.sharing() is True
        except Exception:
            return False

    def choice(self):
        """The person's own: 'on', 'off', or None (no choice yet: anonymous usage data decides).
        Fails closed: a saved record that isn't a valid "on" or one following anonymous usage
        data is off, and so is any answer to the old card ("Not now", or sharing from it)."""
        saved = self._record()
        if saved is not None:
            if following(saved):
                return None
            return 'on' if valid_on(saved) else 'off'
        if self.collector.history.cache(LEGACY_INVITATION_KEY) is not None:
            return 'off'
        return None

    def on(self):
        """The effective state: the person's own choice, else anonymous usage data's."""
        if not self.enabled:
            return False
        choice = self.choice()
        return choice == 'on' or (choice is None and self.sharing_on())

    def undecided(self):
        """No choice yet and not on through anonymous usage data, on a copy that can share, with
        nothing left from following it (a website copy still to delete): the quiet ask may ask
        (feature_counts.Ask)."""
        return (
            self.enabled
            and self.choice() is None
            and not self.sharing_on()
            and not valid_auto(self._record())
        )

    def _fresh(self, enabled):
        return {
            'enabled': enabled,
            'id': secrets.token_hex(16),
            'secret': secrets.token_hex(32),
            'lastSentAt': None,
            'attemptAt': None,
            'models': 0,
            'since': self.now(),
        }

    def _turn_on(self):
        """Under the lock: on, the person's own choice, with a new random ID and secret, or the
        ones still kept (following anonymous usage data, or an off whose copy isn't deleted yet),
        so the website's copy is replaced, not doubled. Nothing is sent here: the first summary
        goes from `tick`, once this Mac has one."""
        saved = self._record()
        if valid_auto(saved) or deleting(saved):
            self.collector.history.cache(
                CACHE_KEY, {**saved, 'enabled': True, 'deleteAt': None}
            )
        else:
            self.collector.history.cache(CACHE_KEY, self._fresh(True))

    def _turn_off(self):
        """Under the lock: off, the person's own choice, at once (nothing more is sent, even
        offline). When the website may hold a copy, the ID and secret stay until it confirms
        deleting it: tried once now, then from `tick` every six hours."""
        record, now = self._record(), self.now()
        # An off whose copy is still to delete keeps its ID: tried again now.
        saved = self._saved() or (record if deleting(record) else None)
        if saved is None or not copy_may_exist(saved):
            self.collector.history.cache(CACHE_KEY, {'enabled': False, 'changedAt': now})
            return
        pending = {**saved, 'enabled': False, 'changedAt': now, 'deleteAt': now}
        self.collector.history.cache(CACHE_KEY, pending)
        if self._copy_gone(pending):
            self.collector.history.cache(CACHE_KEY, {'enabled': False, 'changedAt': now})

    def agree(self):
        """A new install's Agree on the setup screen (its consent line covers anonymous usage
        data, this included): on, unless the person already chose."""
        if self.enabled and self.choice() is None:
            with self.lock:
                if self.choice() is None:
                    self._turn_on()
        return self.status()

    def answer(self, on):
        """The quiet ask's Sure (on) or No thanks (off), only while there is no choice yet: an
        answer never changes an earlier one. Nothing is sent here. The ask isn't shown while a
        record from following anonymous usage data is kept (`undecided`); should a stale page's
        No thanks meet one anyway, it is off at once and the website's copy is deleted as for
        the switch (`_turn_off`)."""
        if type(on) is not bool:
            raise ValueError('Choose on or off.')
        if self.enabled and self.choice() is None:
            with self.lock:
                if self.choice() is None:
                    if on:
                        self._turn_on()
                    else:
                        self._turn_off()
        return self.status()

    def set_on(self, on):
        """The switch in More → Settings → Privacy, the person's own choice either way. Off is off
        at once, even offline (`_turn_off`: the website's copy is deleted when it answers); it
        waits up to OFF_WAIT for a send in progress."""
        if type(on) is not bool:
            raise ValueError('Choose on or off.')
        if not self.enabled:
            raise SharingError('unavailable')
        held = self.lock.acquire(blocking=False) if on else self.lock.acquire(timeout=OFF_WAIT)
        if not held:
            raise SharingError('busy')
        try:
            if on:
                if not valid_on(self._saved()):
                    self._turn_on()
            else:
                self._turn_off()
            return self.status()
        finally:
            self.lock.release()

    def action(self, data, remote=False):
        """POST /api/pay-sharing {"enabled": bool}: the switch. The phone may turn it off, never
        on."""
        if (
            not isinstance(data, dict)
            or set(data) != {'enabled'}
            or type(data['enabled']) is not bool
        ):
            raise ValueError('Choose on or off.')
        if remote and data['enabled']:
            raise SharingError('phone')
        return self.set_on(data['enabled'])

    def macs(self):
        """About how many Macs of this Mac's hardware class had a model loaded at a time behind
        the bundled starting estimates (0: none, or not recorded), for the Models screen's line."""
        try:
            return shared_priors.macs(self.collector.hardware_class(), self.priors)
        except Exception:
            return 0

    def days(self):
        """Days of data behind this Mac's class's starting estimates (0: unknown)."""
        try:
            return shared_priors.days(self.collector.hardware_class(), self.priors)
        except Exception:
            return 0

    def status(self):
        """GET /api/pay-sharing, on the Mac and the phone: the switch (`available`: it exists in
        this copy; `on`) and macsLikeThis / daysLikeThis for the Models screen's line."""
        macs = self.macs()
        return {
            'schema': 2,
            'available': self.enabled,
            'on': self.on(),
            'macsLikeThis': macs,
            'daysLikeThis': self.days() if macs else 0,
        }

    # -- sending ----------------------------------------------------------------------------

    def _own_curves(self, now):
        account, device = self.collector.demand_identity()
        if not account or not device:
            return {}
        store = self.collector.optimizer.store
        start = now - curves.LOOKBACK_SECONDS
        with read_view(store) as view:
            # Warm minutes only: the model loaded on this Mac for the whole minute.
            evidence = read_paid_evidence(view, account, device, start, now, now)
            models = sorted(m for m in evidence if len(curves.members(m)) == 1)[:256]
            # ...and not dark by Darkbloom's own records.
            dark = dark_minutes(view.h.db, account, device, start, now)
            network = network_minutes(view, models, start, now - 120)
            counted = serving(evidence, dark, now)
            first = ttft_by_model(view.h.db, account, device, counted, start, now)
        self.basis = 'all' if dark is None else 'verdict'
        out = curves.summary(counted, network, now)
        for model, ttft in first.items():
            if model in out:
                out[model]['ttft'] = ttft
        return out

    def payload(self, ident, now):
        own = self.curves_source(now)
        models = {
            m: c
            for m, c in sorted(own.items(), key=lambda kv: -kv[1]['hours'])[:MAX_MODELS]
            if isinstance(m, str) and 0 < len(m) <= 200
        }
        meta = {}
        try:
            meta = self.collector.usage.metadata()
        except Exception:
            pass
        version = getattr(getattr(self.collector, 'usage', None), 'version', 'unknown')
        body = {
            'schema': 1,
            'id': ident['id'],
            'appVersion': version
            if isinstance(version, str) and VERSION.fullmatch(version)
            else 'unknown',
            'chipFamily': chip_family(meta.get('chipFamily')),
            'memoryBand': meta.get('memoryBand')
            if isinstance(meta.get('memoryBand'), str)
            else 'unknown',
            'models': models,
        }
        if self.basis:
            body['basis'] = self.basis
        darkbloom = self.darkbloom_version()
        if darkbloom:
            body['darkbloomVersion'] = darkbloom
        while len(models) > 1 and len(self._encode(body)) > MAX_BODY:
            models.popitem()  # the fewest warm hours: the dict is in order of hours, most first
        return body

    @staticmethod
    def _darkbloom_version():
        """The Darkbloom provider version that last wrote its daemon state, 'x.y.z', else None."""
        try:
            found = model_combinations.provider_version(pathlib.Path.home())
        except Exception:
            return None
        return '.'.join(str(v) for v in found) if found else None

    @staticmethod
    def _encode(payload):
        return json.dumps(
            payload, ensure_ascii=False, allow_nan=False, separators=(',', ':')
        ).encode('utf-8')

    def _send(self, method, payload, secret):
        body = self._encode(payload)
        try:
            return self.transport(
                method,
                ENDPOINT,
                body,
                {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + secret},
                TIMEOUT,
            )
        except Exception:
            return None

    def _failed(self, saved, method, status, now):
        """A reply the website didn't accept (or none): the record with it as `lastError`, for
        diagnostics, and one log line at most once a day per method and status. Never the ID or
        secret."""
        status = status if type(status) is int else None
        last = self.logged
        if last is None or last[:2] != (method, status) or not 0 <= now - last[2] < LOG_EVERY:
            log.warning(
                'Pay summary %s not accepted (%s)',
                'deletion' if method == 'DELETE' else 'upload',
                status if status is not None else 'no answer',
            )
            self.logged = (method, status, now)
        return {**saved, 'lastError': {'method': method, 'status': status, 'at': now}}

    def _copy_gone(self, saved):
        """Under the lock: no website copy may exist for `saved`, or the website confirmed
        deleting it (204, or 404: already gone)."""
        if saved is None or not copy_may_exist(saved):
            return True
        if not self.network_enabled:
            return False
        status = self._send('DELETE', {'schema': 1, 'id': saved['id']}, saved['secret'])
        if status in (204, 404):
            return True
        self.collector.history.cache(
            CACHE_KEY, self._failed(saved, 'DELETE', status, self.now())
        )
        return False

    def _forget(self, saved, now):
        """Under the lock, while off: the website's copy is deleted (tried again after six
        hours), then the ID and secret are forgotten. An own "off" stays the person's choice
        (`deleting`); one that followed anonymous usage data, turned off, still has none."""
        if copy_may_exist(saved):
            if 0 <= now - (saved.get('deleteAt') or 0) < RETRY_AFTER:
                return
            saved = {**saved, 'deleteAt': now}
            self.collector.history.cache(CACHE_KEY, saved)
            if not self._copy_gone(saved):
                return
        if saved.get('enabled') is False:
            done = {'enabled': False, 'changedAt': saved.get('changedAt', now)}
        else:
            done = {'enabled': AUTO, 'changedAt': now}
        self.collector.history.cache(CACHE_KEY, done)

    def tick(self):
        """The weekly summary while on, from the collector's opportunity loop. Failures wait six
        hours; nothing is queued. Nothing goes out before this Mac has a model to summarize
        (the website then has no copy to replace). A Mac on through anonymous usage data gets its
        ID and secret here, at the first send. Turned off, a copy the website hasn't confirmed
        deleting is deleted here."""
        if not self.enabled or not self.network_enabled or not self.lock.acquire(blocking=False):
            return
        try:
            now = self.now()
            record = self._record()
            if following(record) and not self.sharing_on():
                if valid_auto(record):
                    self._forget(record, now)
                return
            if deleting(record):
                self._forget(record, now)
                return
            saved = self._saved()
            if saved is None and self.choice() is None and self.sharing_on():
                saved = self._fresh(AUTO)  # on through anonymous usage data: its first send
            if (
                not saved
                or now - (saved.get('lastSentAt') or 0) < SEND_EVERY
                or now - (saved.get('attemptAt') or 0) < RETRY_AFTER
            ):
                return
            saved = {**saved, 'attemptAt': now}
            self.collector.history.cache(CACHE_KEY, saved)
            payload = self.payload(saved, now)
            if not payload['models'] and not saved.get('tried') and saved.get('lastSentAt') is None:
                return  # nothing to share yet: looked at again in six hours
            # From the first try on, turning it off asks the website to delete its copy.
            saved = {**saved, 'tried': True}
            self.collector.history.cache(CACHE_KEY, saved)
            status = self._send('POST', payload, saved['secret'])
            if status == 200:
                self.collector.history.cache(
                    CACHE_KEY,
                    {
                        **saved,
                        'lastSentAt': now,
                        'models': len(payload['models']),
                        'lastError': None,
                    },
                )
            else:
                self.collector.history.cache(CACHE_KEY, self._failed(saved, 'POST', status, now))
        finally:
            self.lock.release()
