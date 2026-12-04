"""Darkbloom's verdict (Guardian G3) on a fake Mac, for the live replays (test only, private).

The fake has no earnings poll, so there are no credits rows for GuardianVerdict to read. This
module judges as GuardianVerdict.verdict() does, on the fake coordinator's own truths, and
attaches the result to the app the way the collector attaches the real one
(optimizer.guardian_verdict): a GuardianVerdict whose analysis is this fake verdict, so
stall_signal(), current() and health() are the real ones, freshness rules included (a result
can be up to 150 s old for the stall ladder). Ported from G11's shadow replay (FakeVerdict,
guardian/g11-shadow 1c341ab) without any guardian_shadow code.
"""

import collections
import copy

import guardian_verdict
import manager
import stall_recovery
from model_combinations import members, selection_key
from provider_reporting import state_fresh

EPOCH = guardian_verdict.EPOCH_SECONDS
SETTLE_LAG = guardian_verdict.SETTLE_LAG_SECONDS
VISIBLE_SECONDS = 60  # a base row lands 0-50 s after its settlement; the poll runs every 20 s
SAMPLE_SECONDS = 15  # the coordinator's eligibility is read every control tick


class FakeVerdict:
    """GuardianVerdict.verdict() on the fake: the fake coordinator's base-reward eligibility
    sampled every control tick (an epoch is paid when the Mac was eligible for 90% of it,
    settled at `offset` past each 5-minute boundary), this Mac's own verified-ready readings
    (manager.loaded, G3's opt_ready_minutes: a local load restarts the count, as each watchdog
    reload did on Sep 30), db.paid for this Mac's paid jobs,
    mac.sleeps for asleep, and guardian_verdict.chain_link for a missed-epochs verdict's link;
    B23's lost-base count is guardian_verdict.unpaid_ready_epochs on those readiness samples.
    Also as G3: Darkbloom not running is offline, unknown while BloomGauge's own command runs or
    after Darkbloom exited to update itself; a Darkbloom problem (network_health) makes missed
    epochs unknown; another Mac earning on the account turns off base_only. Approximations:
    base rows exist only while this harness samples (the Mac earned before it was attached:
    its last settlement counts as paid), peers only from a journey's `peers` (G3 reads them for
    base_only only, as here), demand read from opt_network as G3 reads it."""

    def __init__(self, mac, offset=guardian_verdict.DEFAULT_OFFSET_SECONDS):
        self.mac = mac
        self.offset = offset
        self.eligible = collections.deque(maxlen=4 * 60 * 4)  # (at, base eligible), 4 h at 15 s
        self.ready = collections.deque(maxlen=4 * 60 * 4)  # (at, verified ready locally)
        self.base = []  # paid settlement instants
        self.shared = (None, False)  # (checked at, another Mac earns on this account)
        self.peers = None  # a journey's G3 peer reading: now -> {busy, quietSeconds}
        now = mac.clock.now
        if mac.darkbloom.base_eligible(now):
            self.base.append(guardian_verdict.last_settlement(now - VISIBLE_SECONDS, offset))
        self.judged = guardian_verdict.last_settlement(now, offset)

    # -- readings ------------------------------------------------------------------------------

    def sample(self, now):
        """One reading of the coordinator's eligibility, and the base rows of the settlements
        it completes."""
        if self.eligible and now - self.eligible[-1][0] < SAMPLE_SECONDS:
            return
        self.eligible.append((now, bool(self.mac.darkbloom.base_eligible(now))))
        self.ready.append((now, bool(manager.loaded(self.mac.raw(), now)[0])))
        settle = guardian_verdict.last_settlement(now, self.offset)
        while self.judged + EPOCH <= settle:
            self.judged += EPOCH
            flags = [r for at, r in self.eligible if self.judged - EPOCH < at <= self.judged]
            if len(flags) >= 3 and sum(flags) >= 0.9 * len(flags) and flags[-1]:
                self.base.append(self.judged)
        self.base = self.base[-100:]

    def last_base(self, now):
        found = [t for t in self.base if t + VISIBLE_SECONDS <= now]
        return found[-1] if found else None

    def awake_seconds(self, since, now):
        gone = sum(max(0, min(e, now) - max(s, since)) for s, e in self.mac.sleeps)
        return max(0, now - since - gone)

    def query(self, sql, args=()):
        h = self.mac.history
        try:
            with h.lock:
                return h.db.execute(sql, args).fetchall()
        except Exception:
            return None

    def account_shared(self, now, device):
        at, shared = self.shared
        if at is None or not 0 <= now - at < 3600:
            shared = bool(guardian_verdict.account_shared(self.query, 'acct', device, now))
            self.shared = (now, shared)
        return shared

    def demand(self, model, quiet, now):
        """GuardianVerdict.demand on opt_network (the rows the app writes)."""
        names = members(model) or ([model] if model else [])
        if not names:
            return None
        rows = self.query(
            'SELECT at,active,queued,warm FROM opt_network WHERE at>=? AND model IN (%s)'
            % ','.join('?' for _ in names),
            (min(quiet, now) - stall_recovery.BASELINE_SECONDS, *names),
        )
        samples = [{'at': r[0], 'active': r[1], 'queued': r[2], 'warm': r[3]} for r in rows or ()]
        recent = stall_recovery.demand(samples, now - guardian_verdict.DEMAND_SECONDS, now)
        before = stall_recovery.demand(samples, quiet - stall_recovery.BASELINE_SECONDS, quiet)
        ratio = recent['load'] / before['load'] if recent and before and before['load'] else None
        floor = guardian_verdict.MIN_DEMAND_LOAD
        return {
            'present': None if recent is None else recent['load'] >= floor,
            'held': None if ratio is None else ratio >= stall_recovery.DEMAND_HELD,
        }

    def last_action(self, now):
        """BloomGauge's latest provider command (G3's BG_ACTIONS and 'switched' events)."""
        kinds = guardian_verdict.BG_ACTIONS + ('switched',)
        rows = self.query(
            'SELECT MAX(at) FROM opt_events WHERE at<=? AND kind IN (%s)'
            % ','.join('?' for _ in kinds),
            (now, *kinds),
        )
        value = rows[0][0] if rows else None
        return value if isinstance(value, (int, float)) else 0

    def ready_minutes(self, now):
        """(first minute, per-minute verified-ready flags up to the current minute): a minute is
        ready when at least half its readings were, as G3's READY_SECONDS (30 of 60 s)."""
        first = int(self.ready[0][0] // 60) if self.ready else int(now // 60)
        seen = collections.defaultdict(list)
        for at, ready in self.ready:
            seen[int(at // 60)].append(ready)
        count = max(0, int(now // 60) - first)
        flags = [bool(seen.get(first + i)) and 2 * sum(seen[first + i]) >= len(seen[first + i])
                 for i in range(count)]  # fmt: skip
        return first, flags

    def ready_since(self, now, want=True):
        """Start of the latest run of local readiness equal to `want` (G3's stretch), else now."""
        since = now
        for at, ready in reversed(self.ready):
            if ready != want:
                break
            since = at
        return since

    # -- the verdict -----------------------------------------------------------------------------

    def __call__(self, now):
        mac, db, o = self.mac, self.mac.darkbloom, self.mac.app
        self.sample(now)
        raw = mac.raw()
        with o.lock:
            settings = {k: copy.deepcopy(o.state.get(k)) for k in ('pending', 'requestedModel')}
            device = o.state.get('device') or ''
            scope = (getattr(getattr(o, 'guardian', None), 'current', None) or {}).get('scope')
        model = selection_key(raw.get('advertised_models')) or raw.get('current_model')
        paid = [t for t in db.paid[-2000:] if t <= now]
        last_job = paid[-1] if paid else None
        last_base = self.last_base(now)
        online = state_fresh(raw, now)
        out = {
            'at': now,
            'code': 'unknown',
            'since': None,
            'minutes': None,
            'reasons': [],
            'detail': '',
            'model': model or None,
            'confidence': 'medium',
            'providerOnline': bool(online),
            'onBattery': bool(db.battery),
            'lastJobAt': last_job,
            'lastBaseAt': last_base,
            'missedEpochs': 0,
            'baseMissedEpochs': None,
            'baseSince': None,
            'link': None,
            'linkDetail': None,
            'demand': None,
            'peers': None,
            'accountShared': False,
        }

        def done(code, reason, since=None):
            out.update(code=code, since=since)
            if reason:
                out['reasons'].append(reason)
            if since is not None:
                out['minutes'] = int(self.awake_seconds(since, now) // 60)
            return out

        def linked():
            out['link'], out['linkDetail'] = guardian_verdict.chain_link(
                raw, {'thermal': 'Nominal'}, now
            )
            return out['link']

        asleep = next((s for s, e in mac.sleeps if s <= now <= e), None)
        if asleep is not None:  # the app was suspended (a DarkWake included: no network)
            return done('asleep', 'no_samples', asleep)
        if scope == 'stopped':
            return done('paused', 'guardian_scope_stopped')
        busy = bool(settings['pending'] or settings['requestedModel'])
        if not online:
            if busy:
                return done('unknown', 'switching')
            exits = [at for at, why in db.exits if why.startswith('update') and at <= now]
            if exits and now - exits[-1] <= guardian_verdict.UPDATE_BEFORE_SECONDS:
                return done('unknown', 'darkbloom_updating', exits[-1])
            out['link'] = 'provider_offline'
            seen = raw.get('written_at')
            seen = seen if isinstance(seen, (int, float)) else None
            return done('offline', 'provider_offline', seen)
        started = raw.get('started_at') if isinstance(raw.get('started_at'), (int, float)) else None
        quiet = max(last_job or 0, started or 0)
        silence = self.awake_seconds(quiet, now) // 60
        if (
            last_job is not None
            and (started is None or last_job >= started)
            and now - last_job < 60 * guardian_verdict.BASE_ONLY_MINUTES
            and silence < guardian_verdict.BASE_ONLY_MINUTES
        ):
            return done('earning', None, last_job)
        if busy:
            return done('unknown', 'switching')
        outage = None
        health = getattr(o, 'network_health', None)
        if health is not None:
            outage = health.outage(now)
        if self.account_shared(now, device):
            out['accountShared'] = True
            out['reasons'].append('account_shared')
            down_since = self.ready_since(now, want=False)
            down = self.awake_seconds(down_since, now) // 60
            if linked() != 'unknown' and down >= guardian_verdict.MISSED_EPOCHS * EPOCH // 60:
                if outage:
                    return done('unknown', 'network_outage', down_since)
                return done('not_eligible', 'not_ready', down_since)
            out['link'] = out['linkDetail'] = None
            if silence >= guardian_verdict.BASE_ONLY_MINUTES:
                return done('unknown', 'no_paid_jobs', quiet)
            return done('unknown', 'waiting', quiet)
        sleeps = [e for s, e in mac.sleeps if e <= now]
        anchor = max(
            guardian_verdict.paid_epoch_end(last_base, self.offset) if last_base else 0,
            started or 0,
            sleeps[-1] if sleeps else 0,
            self.last_action(now),
        )
        if raw.get('warm_models'):
            loaded = self.ready_since(now, want=True)
            if loaded < now:
                anchor = max(anchor, loaded)
        missed, first = guardian_verdict.missed_epochs(anchor, now - SETTLE_LAG, self.offset)
        out['missedEpochs'] = missed
        if last_base is not None:  # B23's count, by G3's own rule on this Mac's readiness
            minute, flags = self.ready_minutes(now)
            out['baseMissedEpochs'], out['baseSince'] = guardian_verdict.unpaid_ready_epochs(
                guardian_verdict.paid_epoch_end(last_base, self.offset),
                flags,
                minute,
                len(flags),
                now - SETTLE_LAG,
                self.offset,
            )
        if missed >= guardian_verdict.MISSED_EPOCHS:
            linked()
            if outage:
                return done('unknown', 'network_outage', first)
            return done('not_eligible', 'epochs_missed', first)
        if not raw.get('warm_models'):
            out['reasons'].append('model_not_loaded')
        if (
            silence >= guardian_verdict.BASE_ONLY_MINUTES
            and last_base is not None
            and last_base >= quiet
            and now - last_base <= 2 * EPOCH + SETTLE_LAG
        ):
            demand = out['demand'] = self.demand(model, quiet, now)
            out['peers'] = (self.peers and self.peers(now)) or None
            if demand:
                if demand['present'] and demand['held'] is not False:
                    out['reasons'].append('demand_held')
                if demand['held'] is False:
                    out['reasons'].append('demand_fell')
            if out['peers'] and out['peers'].get('busy'):
                out['reasons'].append('peers_busy')
            return done('base_only', 'no_paid_jobs', quiet)
        return done('unknown', 'waiting', anchor)


class ReplayVerdict(guardian_verdict.GuardianVerdict):
    """The real GuardianVerdict (health, current, stall_signal and their freshness) over a
    FakeVerdict. hold(seconds) keeps serving the latest analysis, unchanged and dated when it
    was made, for that long: G3's loop running late, so readers see a verdict up to that old."""

    def __init__(self, mac, offset=guardian_verdict.DEFAULT_OFFSET_SECONDS):
        super().__init__(mac.history, clock=mac.clock.time)
        self.mac = mac
        self.fake = FakeVerdict(mac, offset)
        self.held_until = None
        self.log = []  # (at, code, missedEpochs, link): every analysis, for the timelines

    def fresh(self, now):
        if self.held_until is not None and now < self.held_until:
            return True  # G3's loop is late: the held analysis is served, dated when it was made
        return super().fresh(now)

    def analyze(self, now, ctx):
        self.held_until = None
        verdict = self.fake(now)
        self.log.append((now, verdict['code'], verdict['missedEpochs'], verdict['link']))
        return {
            'at': now,
            'verdict': verdict,
            'settlementOffsetSec': self.fake.offset,
            'ledger': {'accountShared': verdict['accountShared'], 'refreshMs': None},
        }

    def hold(self, seconds):
        """Analyze now, then serve that analysis for `seconds` (G3's reading goes stale)."""
        now = self.mac.clock.now
        self.result = None
        self.health(now)
        self.held_until = now + seconds
        return self.result['verdict']


def attach(mac, offset=guardian_verdict.DEFAULT_OFFSET_SECONDS):
    """A ReplayVerdict on mac.app.guardian_verdict, as the collector attaches the real one, kept
    fresh as the collector's loop keeps it (the coordinator sampled every 15 s, an analysis
    every REFRESH_SECONDS). Call again after mac.launch()."""
    verdict = ReplayVerdict(mac, offset)
    mac.app.guardian_verdict = verdict
    background = type(mac).background.__get__(mac)

    def keep_fresh():
        background()
        app = mac.app
        if app is None or app.stop.is_set() or app.guardian_verdict is not verdict:
            return
        now = mac.clock.now
        verdict.fake.sample(now)
        if not verdict.fresh(now):
            verdict.health(now)

    mac.background = keep_fresh
    verdict.health(mac.clock.now)
    return verdict
