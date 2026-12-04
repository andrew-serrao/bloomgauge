"""Alerts to this Mac and the owner's phones: detectors, fan-out and the Mac relay queue.

Detectors (collector.notification_loop, every 5 s): earnings running high (the live meter's
confirmed pace, pulse_rates), the manager considering a switch (the first passing arming
check, then the excursion start) and demand spikes (demand_alerts.py). Model switches,
"no work arriving" and network news keep their own sources and reach the channels through
Channel. notify_settings.py decides which kinds go where and when.

Mac notifications: the Swift app polls POST /api/notifications/native (token route) and
posts what is queued here with UNUserNotificationCenter; nothing is sent off the Mac.
"""

import copy
import hashlib
import json
import logging
import math
import re
import secrets
import time

import bloom_events
import expected_source
import menubar_glance
import network_volume
import tiny_jobs
from model_combinations import selection_label
from notify_settings import CHANNELS, DEFAULTS, KINDS, LIMITS, SCREENS, URGENT, quiet_now
from web_push import screen_for

log = logging.getLogger('bloom.alerts')

MAC_TTL = 900  # a queued Mac notification older than this is dropped (like phone pushes)
MAC_BATCH = 10
RELAY_FRESH = 120  # the Swift relay polls every 15 s; silent this long = not running
KEEP_SECONDS = 7 * 86400
RECENT = 10
EARNINGS_EVERY = 60
COVERAGE_MIN = 0.8  # share of the window's minutes with a live reading
REARM_SECONDS = 1800  # pace below the threshold this long before a new episode may alert
DAILY_CAP = 3
ARMING_FRESH = 3600  # only a first check made in the last hour is news
ARMING_COOLDOWN = 3 * 3600  # per model: an arming that resets and restarts is not news again
ARMING_NEAR = 2  # the one rule: news once its run is within 2 ten-minute checks of a move
EXCURSION_FRESH = 900
SPIKE_FRESH = 900
TINY_BLOCK_SECONDS = 12 * 3600  # one tiny-request alert per block
NETWORK_LOW_SECONDS = 600  # how often the low-demand check reads the saved series
NETWORK_LOW_QUIET_SECONDS = 12 * 3600  # no second low-demand alert this soon after one
TINY_RECENT_SECONDS = 900
TINY_RECENT_MIN_JOBS = 5
RECENT_SESSIONS = 8  # live-meter sessions searched for the pace window (restarts are rare)

# send() results. SENT and OFF are final (callers stop); the others are tried again while
# the alert is fresh: QUIET (quiet hours), RETRY (the phone push service queue was busy;
# the Mac copy is idempotent), NOBODY (only the phone is wanted and none can receive).
SENT, OFF, QUIET, RETRY, NOBODY = 'sent', 'off', 'quiet', 'retry', 'nobody'


def event_kind(kind):
    """An alert kind as an event code: earningsHigh -> earnings-high (bloom_events ALERT_KINDS)."""
    return re.sub(r'(?<=[a-z])(?=[A-Z])', '-', kind).lower()


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def event_key(account, kind, event_id):
    return hashlib.sha256(('%s:%s:%s' % (account, kind, event_id)).encode()).hexdigest()[:32]


def clock_label(at):
    return time.strftime('%I:%M %p', time.localtime(at)).lstrip('0')


def money(value):
    """The dashboard's one money format (menubar_glance.money, pinned to shared.tsx by
    money_text_cases.json): $0.31, $0.052, $0.0034."""
    return menubar_glance.money(value)


def step_words(estimate):
    """Which step of expected pay's fallback ladder priced `estimate` (expected_pay.estimate), in
    the words of the app's tag (lib/estimate-source.ts tagText; Andrew, Oct 29: every earnings
    estimate says where it comes from)."""
    tier = estimate.get('tier')
    basis = estimate.get('basis') if isinstance(estimate.get('basis'), dict) else {}
    if tier == 'own':
        weight = basis.get('ownWeight')
        mixed = isinstance(weight, (int, float)) and not isinstance(weight, bool) and weight < 0.9
        return 'Your pay + Macs like yours' if mixed else 'Your pay'
    if tier == 'class':
        return 'Macs like yours' if basis.get('source') == 'shared' else 'List price'
    return 'Rough'


def expected_text(estimate):
    """"$0.049/h (Your pay)": an expected-pay figure with its source, or None without one."""
    if not isinstance(estimate, dict) or not finite(estimate.get('usdPerHour')):
        return None
    return '%s/h (%s)' % (money(estimate['usdPerHour']), step_words(estimate))


def without_amounts(body):
    """The phone text of a notice with dollar amounts: its sentences without them."""
    sentences = re.split(r'(?<=[.!?])\s+', body.strip())
    kept = [x for x in sentences if '$' not in x]
    if len(kept) == len(sentences):
        return body
    return ' '.join(kept + ['Open BloomGauge for the amounts.']) if kept else (
        'Open BloomGauge for the details.'
    )


class Channel:
    """A web_push-compatible sender for one alert kind, for the existing sources
    (switch_alerts.send_pending, stall_control.send_pending, the catalog watch)."""

    def __init__(self, alerts, kind):
        self.alerts, self.kind = alerts, kind

    def enqueue_switch(self, account, event_id, previous, model, reason='automatic'):
        from switch_alerts import REASONS

        settings = self.alerts.settings.get()
        # An excursion start is told by switchConsidered, with its evidence, where it is on.
        skip = {
            c
            for c in CHANNELS
            if reason == 'excursion' and settings['kinds']['switchConsidered'][c]
        }
        body = '%s → %s. %s' % (previous, model, REASONS.get(reason, REASONS['automatic']))
        return self.alerts.send(
            account,
            self.kind,
            event_id,
            'BloomGauge · model switched',
            body,
            phone=lambda: self.alerts.push.enqueue_switch(
                account, event_id, previous, model, reason
            ),
            skip=skip,
            settings=settings,
        ) in (SENT, OFF)

    def enqueue_notice(self, account, event_id, title, body, screen='now', urgent=None):
        """urgent=False: quiet hours hold this one even for an urgent kind (good news, such as
        a recovery that worked; stall_control.send_pending)."""
        return self.alerts.send(
            account, self.kind, event_id, title, body, screen=screen, urgent=urgent
        ) in (SENT, OFF)

    def has_event(self, account, event_id):
        return self.alerts.push.has_event(account, event_id) or self.alerts.handled(
            account, self.kind, event_id
        )


class Alerts:
    def __init__(self, history, settings, push, clock=time.time):
        self.h, self.settings, self.push, self.clock = history, settings, push, clock
        self.relay = {'polledAt': None, 'permission': 'unknown', 'deliveredAt': None}
        self.earnings_at = None
        self.network_low_at = 0
        self.test_at = 0
        # Power readings and setup hints for the view, when the build has the optional
        # power module; the collector sets it.
        self.power = None
        with self.h.lock:
            self.h.db.executescript("""
                CREATE TABLE IF NOT EXISTS native_notifications(
                    id TEXT PRIMARY KEY,account TEXT,at REAL,kind TEXT,title TEXT,body TEXT,
                    screen TEXT,acked REAL);
                CREATE TABLE IF NOT EXISTS alert_events(
                    id TEXT PRIMARY KEY,account TEXT,at REAL,kind TEXT,title TEXT,channels TEXT);
                CREATE INDEX IF NOT EXISTS alert_events_recent ON alert_events(account,at);
            """)
            self.h.db.commit()

    def channel(self, kind):
        return Channel(self, kind)

    # --- fan-out ------------------------------------------------------------------

    def handled(self, account, kind, event_id):
        with self.h.lock:
            return bool(
                self.h.db.execute(
                    'SELECT 1 FROM alert_events WHERE id=?', (event_key(account, kind, event_id),)
                ).fetchone()
            )

    def send(
        self,
        account,
        kind,
        event_id,
        title,
        body,
        screen='now',
        phone_body=None,
        phone=None,
        skip=(),
        settings=None,
        now=None,
        urgent=None,
    ):
        """One of SENT, OFF, QUIET, RETRY, NOBODY (see above). Only SENT is recorded, so an
        alert held by quiet hours, a busy push queue or a missing phone goes once it can.

        phone_body: the phone text without amounts (used unless phoneAmounts is on); other
        notices lose their sentences with amounts on the phone, except network news (public
        network estimates, as before); phone: a callable replacing the default phone notice;
        skip: channels this alert leaves out; urgent: False holds an alert of an urgent kind
        for quiet hours too (None: the kind decides)."""
        now = self.clock() if now is None else now
        if not account or kind not in KINDS or not isinstance(event_id, (str, int)):
            return NOBODY
        key = event_key(account, kind, event_id)
        if self.handled(account, kind, event_id):
            return SENT
        settings = settings or self.settings.get()
        wanted = [c for c in CHANNELS if settings['kinds'][kind][c] and c not in skip]
        if not wanted:
            return OFF
        if not (kind in URGENT if urgent is None else urgent) and quiet_now(settings, now):
            # held for quiet hours; asked again each tick, so written at most once an hour
            bloom_events.emit_throttled(
                'alert-held-' + kind, 3600, 'alert.sent', kind=event_kind(kind), result='held'
            )
            return QUIET
        used, waiting = [], False
        if 'mac' in wanted and self.queue_mac(key, account, kind, title, body, screen, now):
            used.append('mac')
        if 'phone' in wanted and self.phone_ready(account):
            if settings['phoneAmounts']:
                text = body
            elif phone_body is not None:
                text = phone_body
            else:
                text = body if kind == 'networkNews' else without_amounts(body)
            try:
                sent = (
                    phone()
                    if phone
                    else self.push.enqueue_notice(account, event_id, title, text, screen=screen)
                )
            except Exception:
                log.exception('Phone alert failed')
                sent = False
            if sent or self.push.has_event(account, event_id):
                used.append('phone')
            else:
                waiting = True
        if waiting:
            return RETRY
        if not used:
            return NOBODY
        self.mark(key, account, kind, title, used, now)
        for channel in used:
            bloom_events.emit('alert.sent', kind=event_kind(kind), where=channel, result='sent')
        return SENT

    def phone_ready(self, account):
        """A subscribed phone can receive; never creates push keys (web_push.ready)."""
        try:
            return bool(self.push.ready(account))
        except Exception:
            return False

    def mark(self, key, account, kind, title, channels, now):
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR IGNORE INTO alert_events VALUES(?,?,?,?,?,?)',
                (key, account, now, kind, title[:80], ','.join(channels)),
            )
            self.h.db.execute('DELETE FROM alert_events WHERE at<?', (now - KEEP_SECONDS,))
            self.h.db.commit()

    def recent(self, account):
        with self.h.lock:
            rows = self.h.db.execute(
                """SELECT kind,at,title,channels FROM alert_events
                WHERE account=? AND channels!='' ORDER BY at DESC LIMIT ?""",
                (account, RECENT),
            ).fetchall()
        return [
            {'kind': r[0], 'at': r[1], 'title': r[2], 'channels': r[3].split(',')} for r in rows
        ]

    # --- Mac relay ----------------------------------------------------------------

    def queue_mac(self, key, account, kind, title, body, screen, now):
        # Control → Now by default; a caller still naming the old Models overview lands there.
        screen = screen_for(screen)
        screen = screen if screen in SCREENS else 'now'
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR IGNORE INTO native_notifications VALUES(?,?,?,?,?,?,?,NULL)',
                (key, account, now, kind, title.strip()[:80], body.strip()[:300], screen),
            )
            self.h.db.execute(
                'DELETE FROM native_notifications WHERE at<?', (now - KEEP_SECONDS,)
            )
            self.h.db.commit()
        return True

    def poll(self, account, permission, now=None):
        now = self.clock() if now is None else now
        self.relay['polledAt'] = now
        if permission in ('granted', 'denied', 'notDetermined'):
            self.relay['permission'] = permission
        with self.h.lock:
            rows = self.h.db.execute(
                """SELECT id,kind,title,body,screen,at FROM native_notifications
                WHERE account=? AND acked IS NULL AND at>=? ORDER BY at LIMIT ?""",
                (account or '', now - MAC_TTL, MAC_BATCH),
            ).fetchall()
        return {
            'items': [
                dict(zip(('id', 'kind', 'title', 'body', 'screen', 'at'), row)) for row in rows
            ],
            'pollSeconds': 15,
        }

    def ack(self, ids, now=None):
        now = self.clock() if now is None else now
        with self.h.lock:
            done = self.h.db.executemany(
                'UPDATE native_notifications SET acked=? WHERE id=? AND acked IS NULL',
                [(now, i) for i in ids],
            ).rowcount
            self.h.db.commit()
        if done and self.relay['permission'] == 'granted':  # denied: acked items are dropped
            self.relay['deliveredAt'] = now
        return {'ok': True}

    def test_mac(self, account, now=None):
        now = self.clock() if now is None else now
        if 0 <= now - self.test_at < 10:
            raise ValueError('Wait a few seconds before sending another test.')
        self.test_at = now
        self.queue_mac(
            secrets.token_hex(16),
            account or '',
            'test',
            'BloomGauge · test',
            'Mac notifications work. Click to open BloomGauge.',
            'now',
            now,
        )

    def mac_status(self, account, now):
        polled = self.relay['polledAt']
        with self.h.lock:
            pending = self.h.db.execute(
                'SELECT COUNT(*) FROM native_notifications WHERE account=? AND acked IS NULL AND at>=?',
                (account or '', now - MAC_TTL),
            ).fetchone()[0]
        return {
            'available': polled is not None and 0 <= now - polled <= RELAY_FRESH,
            'permission': self.relay['permission'],
            'lastPolledAt': polled,
            'lastDeliveredAt': self.relay['deliveredAt'],
            'pending': pending,
        }

    def view(self, account, now=None):
        now = self.clock() if now is None else now
        settings = self.settings.get()
        try:
            phone = self.push.status(account)
        except Exception:
            log.exception('Phone notification status failed')
            phone = None
        out = {
            'settings': settings,
            'defaults': copy.deepcopy(DEFAULTS),
            'limits': copy.deepcopy(LIMITS),
            'mac': self.mac_status(account, now),
            'phone': phone,
            'earningsNow': self.earnings_pace(account, now, settings['earnings']['minutes']),
            'recent': self.recent(account),
        }
        if self.power is not None:
            try:
                out['power'] = self.power.view(now)
            except Exception:
                log.exception('Power view failed')
        return out

    # --- detectors ----------------------------------------------------------------

    def tick(self, account, device, now, optimizer=None, model=None):
        if not account:
            return
        for check in (
            lambda: self.check_earnings(account, now, model),
            lambda: optimizer is not None and self.check_manager(account, now, optimizer),
            lambda: device and self.check_spikes(account, device, now),
            lambda: optimizer is not None and device and self.check_tiny(account, device, now, optimizer),
            lambda: self.check_network_low(account, now),
        ):
            try:
                check()
            except Exception:
                log.exception('Alert check failed')  # one detector never stops the others

    def earnings_pace(self, account, now, minutes):
        """The live meter's mean $/h over the last `minutes` (pulse_rates, one reading a
        second): per-minute means averaged over the minutes that have readings."""
        start = now - minutes * 60
        with self.h.lock:
            # The primary key (account, session, at) serves both queries; filtering on `at`
            # alone would read every row the account has.
            rows = self.h.db.execute(
                """SELECT CAST((at-?)/60 AS INTEGER) AS b,AVG(rate60) FROM pulse_rates
                WHERE account=? AND session IN (SELECT DISTINCT session FROM pulse_rates
                    WHERE account=? ORDER BY session DESC LIMIT ?)
                AND at>? AND at<=? AND rate60 IS NOT NULL GROUP BY b""",
                (start, account or '', account or '', RECENT_SESSIONS, start, now),
            ).fetchall()
        values = {r[0]: r[1] for r in rows if finite(r[1]) and 0 <= r[0] < minutes}

        def mean(part):
            return sum(part) / len(part) if part else None

        half = minutes / 2
        return {
            'usdPerHour': mean(list(values.values())),
            'minutes': minutes,
            'coverage': min(1.0, len(values) / minutes),
            # Sustained, not one big job: each half of the window on its own.
            'halves': [
                mean([v for b, v in values.items() if (b < half) == first]) for first in (True, False)
            ],
        }

    def check_earnings(self, account, now, model=None):
        if self.earnings_at is not None and 0 <= now - self.earnings_at < EARNINGS_EVERY:
            return
        self.earnings_at = now
        settings = self.settings.get()
        threshold, minutes = settings['earnings']['usdPerHour'], settings['earnings']['minutes']
        pace = self.earnings_pace(account, now, minutes)
        rate = pace['usdPerHour']
        key = 'alerts-earnings:' + hashlib.sha256(account.encode()).hexdigest()
        with self.h.lock:
            saved = self.h.cache(key)
        state = saved if isinstance(saved, dict) else {}
        state = {
            'active': state.get('active') is True,
            'belowSince': state.get('belowSince') if finite(state.get('belowSince')) else None,
            'day': state.get('day') if isinstance(state.get('day'), str) else None,
            'count': state.get('count') if type(state.get('count')) is int else 0,
            # An alert that could not go yet (turned off, quiet hours, no phone): same id later.
            'episode': state.get('episode') if finite(state.get('episode')) else None,
        }
        day = time.strftime('%Y-%m-%d', time.localtime(now))
        if state['day'] != day:
            state.update(day=day, count=0)
        high = rate is not None and all(h is not None and h >= threshold for h in pace['halves'])
        if state['active']:
            # An episode ends once the pace has stayed below the threshold for 30 min.
            if high:
                state['belowSince'] = None
            else:
                state['belowSince'] = state['belowSince'] or now
                if now - state['belowSince'] >= REARM_SECONDS:
                    state.update(active=False, belowSince=None)
        elif high and pace['coverage'] >= COVERAGE_MIN and state['count'] < DAILY_CAP:
            serving = (', serving ' + selection_label(model)) if model else ''
            episode = state['episode'] or now
            status = self.send(
                account,
                'earningsHigh',
                'earnings-high-%d' % episode,
                'BloomGauge · earnings running high',
                '%s/h over the last %d min (your alert: %s/h)%s.'
                % (money(rate), minutes, money(threshold), serving),
                screen='overview',
                phone_body='Earnings have been above your alert level for the last %d min%s.'
                % (minutes, serving),
                settings=settings,
                now=now,
            )
            if status == SENT:
                state.update(active=True, belowSince=None, count=state['count'] + 1, episode=None)
            else:
                state['episode'] = episode
        elif not high:
            state['episode'] = None
        if state != saved:
            with self.h.lock:
                self.h.cache(key, state)

    def check_manager(self, account, now, optimizer):
        with optimizer.lock:
            saved = (optimizer.state or {}).get('manager') or {}
            m = copy.deepcopy({k: saved.get(k) for k in ('arming', 'excursion', 'home')})
            view = (getattr(optimizer, 'last_demand_decision', None) or {}).get('manager') or {}
            view = copy.deepcopy({k: view.get(k) for k in ('arming', 'home')})
        home = (view.get('home') or m.get('home') or {}).get('model')
        home_label = selection_label(home) if home else 'the model it runs'
        arming = m.get('arming') or {}
        since = arming.get('since')
        told_key = 'alerts-arming:' + hashlib.sha256(account.encode()).hexdigest()
        with self.h.lock:
            told = self.h.cache(told_key)
        told = told if isinstance(told, dict) else {}
        last_told = told.get(arming.get('model')) if isinstance(arming.get('model'), str) else None
        shown = view.get('arming') or {}
        same = isinstance(arming.get('model'), str) and shown.get('model') == arming['model']
        # The Manager's one rule (Oct 6): every ten-minute check of the window ahead of home. News
        # only within ARMING_NEAR checks of the move (one check alone is often noise), and a run
        # that took that long to build still counts as fresh.
        needed = shown.get('needed') if same and finite(shown.get('needed')) else None
        enough = max(1, int(needed) - ARMING_NEAR) if needed else 1
        if (
            isinstance(arming.get('model'), str)
            and (arming.get('checks') or 0) >= enough
            and finite(since)
            and 0 <= now - since <= ARMING_FRESH + (enough - 1) * 600
            and not (
                finite(last_told) and last_told != since and 0 <= since - last_told < ARMING_COOLDOWN
            )
        ):
            last = arming.get('lastCheckAt') if finite(arming.get('lastCheckAt')) else since
            left = max(1, needed - (arming.get('checks') or 0)) if needed else 1
            # No figure: the lane's ratio has no expected-pay source to name (Andrew, Oct 29).
            pays = 'paying more than %s' % home_label
            if (
                self.send(
                    account,
                    'switchConsidered',
                    'manager-arming-%s-%d' % (arming['model'], since),
                    'BloomGauge · considering a switch',
                    'Public data shows %s %s on Macs like this one. If it keeps paying more '
                    'than %s at every check until about %s, BloomGauge switches to it for a '
                    'while.'
                    % (
                        selection_label(arming['model']),
                        pays,
                        home_label,
                        clock_label(last + left * 600),
                    ),
                    now=now,
                )
                == SENT
                and last_told != since
            ):
                told = {
                    k: v for k, v in told.items() if finite(v) and 0 <= now - v < ARMING_COOLDOWN
                }
                told[arming['model']] = since
                with self.h.lock:
                    self.h.cache(told_key, told)
        excursion = m.get('excursion') or {}
        started = excursion.get('startedAt')
        if (
            isinstance(excursion.get('target'), str)
            and finite(started)
            and not excursion.get('endReason')
            and 0 <= now - started <= EXCURSION_FRESH
        ):
            target = selection_label(excursion['target'])
            was = (' (was %s)' % selection_label(excursion['from'])) if excursion.get('from') else ''
            back = 'BloomGauge returns to %s afterwards.' % home_label
            # Figures are the Manager's expected pay with their source (expected_source), never a
            # lane's own math (the rule's pay calibration, the evidence lane's prediction).
            pay = self.expected_pay(optimizer, account, (excursion['target'], excursion.get('from')), now)
            there = expected_text(pay.get(excursion['target']))
            left = expected_text(pay.get(excursion.get('from')))
            kind = excursion.get('kind')
            title = 'BloomGauge · switched models'
            if kind == 'rule' and excursion.get('test') == 'pay':
                # Standard (an older Mac's saved trip): pay now was the decision.
                why = (
                    'expected pay is about %s there against %s on the model it left' % (there, left)
                    if there and left
                    else 'pay now is ahead of the model it left'
                )
                body = 'Now serving %s%s: %s. %s' % (target, was, why, back)
                phone_body = 'Now serving %s%s: pay now is ahead of the model it left. %s' % (
                    target,
                    was,
                    back,
                )
            elif kind == 'rule':
                body = 'Now serving %s%s: your switch rule is met. %s' % (target, was, back)
                phone_body = body
            elif kind is None:
                # The Manager's pay proof: Macs like this one earn clearly more on it.
                body = 'Now serving %s%s: Macs like yours earn more on it%s. %s' % (
                    target,
                    was,
                    '; expected about %s' % there if there else '',
                    back,
                )
                phone_body = 'Now serving %s%s: Macs like yours earn more on it. %s' % (target, was, back)
            else:
                title = 'BloomGauge · switched to catch demand'
                body = 'Now serving %s%s to catch high demand%s. %s' % (
                    target,
                    was,
                    '; expected about %s' % there if there else '',
                    back,
                )
                phone_body = 'Now serving %s%s to catch high demand. %s' % (target, was, back)
            self.send(
                account,
                'switchConsidered',
                'manager-excursion-%s-%d' % (excursion['target'], started),
                title,
                body,
                phone_body=phone_body,
                now=now,
            )

    def expected_pay(self, optimizer, account, models, now):
        """{model: estimate} from the Manager's expected pay (expected_source.gather) for this
        Mac, {} without it: an alert then shows no figure rather than one without its source."""
        with optimizer.lock:
            device = (optimizer.state or {}).get('device') or ''
        try:
            got = expected_source.gather(optimizer, account, device, [m for m in models if m], now)
        except Exception:
            log.exception('Expected pay unavailable for the switch alert; it goes without figures')
            return {}
        return got if isinstance(got, dict) else {}

    def check_tiny(self, account, device, now, optimizer):
        """A wave of tiny jobs (tiny_jobs.py): at least 20 jobs and 30% tiny in the last hour, and
        still going in the last 15 minutes (a wave that stopped is not news). One alert per
        TINY_BLOCK_SECONDS block, so at most twice a day however the share moves."""
        store = optimizer.store
        hour = store.tiny_jobs(account, device, now)
        if not hour or not hour['on']:
            return
        recent = store.tiny_jobs(account, device, now, TINY_RECENT_SECONDS)
        if not recent or recent['jobs'] < TINY_RECENT_MIN_JOBS or recent['share'] < tiny_jobs.MIN_SHARE:
            return
        text = '%d%% of this Mac\'s jobs in the last hour paid almost nothing. Pay per job is lower while that lasts.' % round(
            100 * hour['tiny'] / hour['jobs']
        )
        self.send(
            account,
            'tinyRequests',
            'tiny-wave-%d' % (now // TINY_BLOCK_SECONDS),
            'BloomGauge · near-zero pay jobs',
            text,
            screen='overview',
            now=now,
        )

    def check_network_low(self, account, now):
        """Paid work across Darkbloom unusually low (network_volume.low_demand: output tokens under
        their 10th percentile for the hour of day, 6 whole hours running). Read every
        NETWORK_LOW_SECONDS, only with the alert on; one alert per run of low hours, named by its
        first hour, and none for NETWORK_LOW_QUIET_SECONDS after one was sent (a drop of days
        breaks into several runs)."""
        if not account or now - self.network_low_at < NETWORK_LOW_SECONDS:
            return
        self.network_low_at = now
        if not any(self.settings.get()['kinds']['networkLow'].values()):
            return
        with self.h.lock:
            recent = self.h.db.execute(
                "SELECT 1 FROM alert_events WHERE account=? AND kind='networkLow' AND at>?",
                (account, now - NETWORK_LOW_QUIET_SECONDS),
            ).fetchone()
        if recent:
            return
        low = network_volume.low_demand(self.h, now)
        if not low:
            return
        text = (
            'Paid work across Darkbloom has been unusually low for %d hours: output tokens at '
            '%d%% of usual for this time of day. Pay is likely lower until it recovers.'
            % (low['hours'], round(100 * low['share']))
        )
        self.send(
            account,
            'networkLow',
            'network-low-%d' % low['start'],
            'BloomGauge · network demand low',
            text,
            screen='demand',
            now=now,
        )

    def check_spikes(self, account, device, now):
        with self.h.lock:
            rows = self.h.db.execute(
                """SELECT id,model,payload FROM demand_alert_events
                WHERE account=? AND device=? AND at>=? ORDER BY id LIMIT 50""",
                (account, device, now - SPIKE_FRESH),
            ).fetchall()
        for row_id, model, payload in rows:
            try:
                ratio = json.loads(payload).get('pressureRatio')
            except (ValueError, TypeError, AttributeError):
                ratio = None
            self.send(
                account,
                'demandSpike',
                'demand-spike-%d' % row_id,
                'BloomGauge · demand spike',
                '%s: load is %s usual on Darkbloom right now.'
                % (
                    selection_label(model),
                    '%.1f×' % ratio if finite(ratio) else 'well above',
                ),
                screen='demand',
                now=now,
            )
