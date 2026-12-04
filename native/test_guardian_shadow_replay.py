"""Guardian G11 (WP3): the shadow loop beside every incident replay (test only, private).

Why (work/reliability-research-2026-09-29/G11-SHADOW-LOOP-DESIGN.md §9, §11, and its field cases
from Darkbloom's Slack). Each journey of test_guardian_replay runs unchanged, with G11 (the
runtime guardian_shadow on the plan guardian_shadow_plan) attached as the collector attaches it.
What must hold in every journey:
  - it passes as before: its own assertions run first, then G11's;
  - G11 sends nothing: test_guardian_shadow's tripwire fails any command, launchctl run, network
    call, notice or write to another module's state made during a step;
  - every decision keeps the plan's invariants (I1-I11, check_invariants);
  - G11 decides what the §9 table says for the journey's family and never what it forbids.
    Where WP1 or WP2 documents a deviation, or the fake can't show a thing, the family's test
    asserts what G11 does and says why.
After its own checks each journey runs 31 more minutes, so every comparison (§7) is decided.
GUARDIAN_SHADOW_REPORT=1 prints G11's categories and decisions per journey.

How G11 runs here:
  - Every control tick (15 s, its own STEP_SECONDS: the §9 "every minute" at G11's real
    cadence), just before the app's own tick, with the tick's first call (the manager's
    clock_tick, which the tick then repeats to no effect) applied first: G11 decides on the
    readings live is about to act on, so the same repair at the same deadline reads agree,
    not live_only because live's tick happened to run first.
  - Its verdict is FakeVerdict: the fake coordinator has no credits table, so the real G3 isn't
    exercised (WP4: the fake writes credits and samples).
  - Andrew's Mac as the replays set it up, in G11's readings: the purge permission was checked
    once (the model controls do that when opened; WP2 reads it only as last checked), and where
    the §9 table expects G11's own test request, its memory that the owner's key worked (a
    self-route nudge seen, WP2's probeReady). Live behaviour is unchanged by either.
"""

import collections
import copy
import io
import json
import math
import os
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest import mock

import guardian_shadow as gs
import guardian_shadow_plan as gsp
import guardian_verdict
import manager
import stall_recovery
import test_guardian_replay as replay
from fake_darkbloom import GEMMA, GPT, QWEN
from model_combinations import members, selection_key
from provider_reporting import state_fresh
from test_guardian_shadow import Tripwire

MINUTE = 60
STEP_SECONDS = gs.STEP_SECONDS
TAIL_SECONDS = 31 * MINUTE  # after a journey: every open comparison is decided (MATCH 30 min)
REPORT = os.environ.get('GUARDIAN_SHADOW_REPORT') == '1'
REPORTED = []  # (journey, shadow) for the printed report
EPOCH = guardian_verdict.EPOCH_SECONDS
SETTLE_LAG = guardian_verdict.SETTLE_LAG_SECONDS
OFFSET = guardian_verdict.DEFAULT_OFFSET_SECONDS
VISIBLE_SECONDS = 60  # a base row lands 0-50 s after its settlement; the poll runs every 20 s
CHANGES = gsp.REPAIRS  # what G11 may never decide where the table says "never" (notices apart)


# ---- G3's verdict on the fake coordinator --------------------------------------------------------


class FakeVerdict:
    """The plan's `verdict` input for a fake Mac (G3 as GuardianVerdict.verdict() judges, on the
    fake's own truths instead of the credits table): the fake coordinator's base-reward
    eligibility sampled every control tick (an epoch is paid when the Mac was eligible for 90%
    of it, settled at OFFSET past each 5-minute boundary), db.paid for this Mac's paid jobs,
    mac.sleeps for asleep, and guardian_verdict.chain_link for a missed-epochs verdict's link.
    Also as G3: Darkbloom not running is offline, unknown while BloomGauge's own command runs
    or after Darkbloom exited to update itself (provider-run.json, modeled from the fake's
    exits); a Darkbloom problem (network_health) makes missed epochs unknown; another Mac
    earning on the account (guardian_verdict.account_shared on the same tables) turns off
    base_only. Approximations: base rows exist only while this harness samples (the Mac earned
    before it was attached: its last settlement counts as paid), no peer evidence (peers None,
    unless a journey sets `peers`), and demand read from opt_network as G3 reads it. Computed at
    every call (G3 refreshes once a minute; latest() gives a result up to 150 s old)."""

    def __init__(self, mac):
        self.mac = mac
        self.ready = collections.deque(maxlen=4 * 60 * 4)  # (at, eligible), 4 h at 15 s
        self.base = []  # paid settlement instants
        self.judged = None  # the last settlement instant judged
        self.shared = (None, False)  # (checked at, another Mac earns on this account)
        self.peers = None  # a journey's G3 peer reading: now -> {busy, quietSeconds}
        now = mac.clock.now
        if mac.darkbloom.base_eligible(now):
            self.base.append(guardian_verdict.last_settlement(now - VISIBLE_SECONDS, OFFSET))
        self.judged = guardian_verdict.last_settlement(now, OFFSET)

    # -- readings ------------------------------------------------------------------------------

    def sample(self, now):
        """One reading of the coordinator's eligibility (every control tick), and the base
        rows of the settlements it completes (base_eligible: with RealisticTimings the fake's
        earning_ready already waits for the settlement, which this rule models)."""
        self.ready.append((now, bool(self.mac.darkbloom.base_eligible(now))))
        settle = guardian_verdict.last_settlement(now, OFFSET)
        while self.judged is not None and self.judged + EPOCH <= settle:
            self.judged += EPOCH
            flags = [r for at, r in self.ready if self.judged - EPOCH < at <= self.judged]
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

    def ready_since(self, now, want=True):
        """Start of the latest run of samples equal to `want` (G3's stretch), else now."""
        since = now
        for at, ready in reversed(self.ready):
            if ready != want:
                break
            since = at
        return since

    # -- the verdict -----------------------------------------------------------------------------

    def __call__(self, now):
        mac, db, o = self.mac, self.mac.darkbloom, self.mac.app
        if not self.ready or now - self.ready[-1][0] >= 15:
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
        out = {
            'at': now,
            'code': 'unknown',
            'since': None,
            'minutes': None,
            'missedEpochs': 0,
            'link': None,
            'lastBaseAt': last_base,
            'lastJobAt': last_job,
            'demand': {'present': None, 'held': None},
            'peers': (self.peers and self.peers(now)) or {'busy': None, 'quietSeconds': None},
            'onBattery': bool(db.battery),
            'accountShared': False,
            'reasons': [],
            'model': model,
            'settlementOffsetSec': OFFSET,
        }

        def done(code, reason, since=None):
            out.update(code=code, since=since)
            if reason:
                out['reasons'].append(reason)
            if since is not None:
                out['minutes'] = int(self.awake_seconds(since, now) // 60)
            return out

        asleep = next((s for s, e in mac.sleeps if s <= now <= e), None)
        if asleep is not None:  # the app was suspended (a DarkWake included: no network)
            return done('asleep', 'no_samples', asleep)
        if scope == 'stopped':
            return done('paused', 'guardian_scope_stopped')
        busy = bool(settings['pending'] or settings['requestedModel'])
        online = state_fresh(raw, now)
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
        hardware = {'thermal': 'Nominal'}
        link = guardian_verdict.chain_link(raw, hardware, now)[0]
        outage = None
        health = getattr(o, 'network_health', None)
        if health is not None:
            outage = health.outage(now)
        if self.account_shared(now, device):
            out['accountShared'] = True
            out['reasons'].append('account_shared')
            down_since = self.ready_since(now, want=False)
            down = self.awake_seconds(down_since, now) // 60
            if link != 'unknown' and down >= guardian_verdict.MISSED_EPOCHS * EPOCH // 60:
                out['link'] = link
                if outage:
                    return done('unknown', 'network_outage', down_since)
                return done('not_eligible', 'not_ready', down_since)
            if silence >= guardian_verdict.BASE_ONLY_MINUTES:
                return done('unknown', 'no_paid_jobs', quiet)
            return done('unknown', 'waiting', quiet)
        sleeps = [e for s, e in mac.sleeps if e <= now]
        anchor = max(
            guardian_verdict.paid_epoch_end(last_base, OFFSET) if last_base else 0,
            started or 0,
            sleeps[-1] if sleeps else 0,
            self.last_action(now),
        )
        if raw.get('warm_models'):
            loaded = self.ready_since(now, want=True)
            if loaded < now:
                anchor = max(anchor, loaded)
        missed, first = guardian_verdict.missed_epochs(anchor, now - SETTLE_LAG, OFFSET)
        out['missedEpochs'] = missed
        if missed >= guardian_verdict.MISSED_EPOCHS:
            out['link'] = link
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
            demand = self.demand(model, quiet, now)
            if demand:
                out['demand'] = demand
                if demand['present'] and demand['held'] is not False:
                    out['reasons'].append('demand_held')
                if demand['held'] is False:
                    out['reasons'].append('demand_fell')
            return done('base_only', 'no_paid_jobs', quiet)
        return done('unknown', 'waiting', anchor)


# ---- G11 beside a replay ------------------------------------------------------------------------


class Shadow:
    """G11 attached to one simulated Mac (as collector.py attaches it): its decisions, and what it
    compared with live, for the journey's checks."""

    def __init__(self, test, mac):
        self.test, self.mac = test, mac
        self.verdict = FakeVerdict(mac)
        collector = SimpleNamespace(optimizer=mac.app, history=mac.history, home=mac.home)
        self.loop = gs.attach(collector, verdict_source=self.verdict, clock=mac.clock.time)
        test.assertIsNotNone(self.loop, 'G11 is not in this build')
        self.steps = []  # one summary per step
        self.errors = []  # exceptions out of a step (the runtime's loop would contain them)
        self.broken = []  # invariant violations: (at, codes, decision)
        self.refused = []  # start times of the fake's sessions refused work (a lock-out)
        self.stepped_at = None
        self.seen = {}
        self.final_rows = []
        db, tick, register = mac.darkbloom, mac.tick, mac.darkbloom.register

        def ticked():
            now = mac.clock.now
            if self.stepped_at is None or now - self.stepped_at >= STEP_SECONDS:
                # The control tick's own first call (Optimizer._tick): the same `now` there
                # again changes nothing. G11 then decides on the readings live acts on.
                mac.app.manager.clock_tick(now)
                self.step(now)
            tick()
            self.verdict.sample(mac.clock.now)

        def registered(proc, now):
            register(proc, now)
            if getattr(proc, 'refused', False):
                self.refused.append(proc.started_at)

        mac.tick = ticked
        db.register = registered

    def step(self, now):
        self.stepped_at = now
        self.test.stepping = self
        self.seen = {}
        try:
            result = self.loop.step(now)
            self.loop.maybe_flush(now)
        except Exception as error:  # the tripwire's, or a G11 bug: the journey fails at the end
            self.errors.append((now, repr(error)))
            return
        finally:
            self.test.stepping = None
        if result is None:
            return
        d = result['decision']
        self.steps.append(
            {
                'at': now,
                'action': d['action'],
                'target': d.get('target'),
                'reasons': d.get('reasons') or [],
                'health': d.get('health'),
                'link': d.get('link'),
                'cause': d.get('cause'),
                'phase': d.get('phase'),
                'deadline': d.get('deadline'),
                'next': d.get('next'),
                'grounds': d.get('grounds'),
                'blocked': d.get('blocked') or [],
                'repeat': bool(d.get('repeat')),
                'verified': d.get('verified'),
                'compared': list(result['compared']),
                'verdict': (self.seen.get('verdict') or {}).get('code'),
                'stall': self.seen.get('stall') or {},
            }
        )

    # -- reading what G11 did ------------------------------------------------------------------

    def rows(self):
        self.loop.flush(self.mac.clock.now)
        h = self.mac.history
        with h.lock:
            h.db.commit()
            found = h.db.execute('SELECT * FROM guardian_shadow ORDER BY id').fetchall()
        return [dict(r) for r in found]

    def compared(self, category=None):
        """The journey's decided comparisons (after settle), of one category or all."""
        return [
            r
            for r in self.final_rows
            if r['category'] and (category is None or r['category'] == category)
        ]

    def between(self, since=-math.inf, until=math.inf):
        return [s for s in self.steps if since <= s['at'] < until]

    def acts(self, actions=CHANGES, since=-math.inf, until=math.inf):
        """G11's fresh would-acts (not repeats) of `actions` in [since, until)."""
        return [
            s for s in self.between(since, until) if s['action'] in actions and not s['repeat']
        ]

    def first(self, action, since=-math.inf):
        found = self.acts((action,), since)
        return found[0] if found else None

    def timeline(self, since=-math.inf):
        """G11's decisions as they changed, minutes from its first step."""
        lines, last = [], None
        start = self.steps[0]['at'] if self.steps else 0
        for s in self.between(since):
            key = (s['action'], (s['reasons'] or [''])[0], s['health'], s['phase'], s['repeat'])
            if last and last[0] == key:
                last[1] += 1
                continue
            last = [key, 1, s]
            lines.append(last)
        return '\n'.join(
            '  +%6.1f min  %-9s %-32s %s/%s phase=%s%s%s%s'
            % (
                (s['at'] - start) / MINUTE,
                s['action'] + ('*' if s['repeat'] else ''),
                (s['reasons'] or [''])[0][:32],
                s['health'],
                s['link'],
                s['phase'],
                ' cause=%s' % s['cause'] if s['cause'] else '',
                ' x%d' % n if n > 1 else '',
                ' %s' % s['compared'] if s['compared'] else '',
            )
            for _, n, s in lines
        )

    def rows_text(self):
        start = self.steps[0]['at'] if self.steps else 0
        at = lambda t: None if t is None else round((t - start) / MINUTE, 1)
        return '\n'.join(
            '    %-11s G11 %s@%s (%s) | live %s %s@%s delta=%s %s'
            % (
                r['category'],
                r['action'],
                at(r['at']),
                (json.loads(r['reasons'] or '[]') or [''])[0],
                r['live_who'],
                r['live_action'],
                at(r['live_at']),
                r['delta_s'],
                json.loads(r['evidence'] or '{}').get('subtype') or '',
            )
            for r in self.compared()
        )


def subtype(row):
    return json.loads(row['evidence'] or '{}').get('subtype')


class ShadowReplay:
    """Mixin for a test_guardian_replay journey (module docstring). `key_worked`: G11 remembers
    a self-route test request that worked (probeReady)."""

    key_worked = False

    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {gs.ENV: ''})
        patch.start()
        self.addCleanup(patch.stop)
        self.wire = Tripwire()
        self.wire.__enter__()
        self.addCleanup(self.wire.__exit__, None, None, None)
        self.shadows = []
        self.stepping = None  # the Shadow whose step runs now
        real = gsp.step

        def checked(inputs, mem=None):
            decision, mem, args = real(inputs, mem)
            shadow = self.stepping
            if shadow is not None:
                bad = gsp.check_invariants(args, decision)
                if bad:
                    shadow.broken.append((inputs.get('now'), bad, decision))
                obs = args.get('obs') or {}
                shadow.seen = {'verdict': obs.get('verdict'), 'stall': obs.get('stall')}
            return decision, mem, args

        step = mock.patch.object(gsp, 'step', checked)
        step.start()
        self.addCleanup(step.stop)

    def mac(self, **spec):
        mac = super().mac(**spec)
        mac.app.manual_selection.permission_status()  # the model controls, opened once
        shadow = Shadow(self, mac)
        if self.key_worked:
            shadow.loop.nudge = 'self-route'  # Sep 29 08:41: a test request through Darkbloom
        self.shadows.append(shadow)
        self.addCleanup(self.safe, shadow)  # before the Mac stops (cleanups run last first)
        return mac

    @property
    def shadow(self):
        return self.shadows[-1]

    def safe(self, shadow):
        """What holds in every journey: G11 sent nothing, never raised, kept its invariants."""
        self.assertEqual(self.wire.hits, [], 'G11 acted during a step: %s' % self.wire.hits)
        self.assertEqual(shadow.errors, [], 'a G11 step raised')
        broken = [(at, bad, d['action'], d['reasons'][:3]) for at, bad, d in shadow.broken]
        self.assertEqual(broken, [], 'G11 broke an invariant')
        tick = shadow.loop.view()['tick']
        self.assertEqual((tick['errors'], tick['readingErrors']), (0, {}))
        self.assertGreater(tick['count'], 0)

    def settle(self):
        """Every Mac runs TAIL_SECONDS more, so each comparison is decided; the last one's
        Shadow."""
        name = '%s.%s' % (type(self).__name__, self._testMethodName)
        for i, shadow in enumerate(self.shadows):
            shadow.mac.run(TAIL_SECONDS)
            shadow.final_rows = shadow.rows()
            if REPORT:
                REPORTED.append((name + ('[%d]' % i if len(self.shadows) > 1 else ''), shadow))
        return self.shadow

    def why(self, shadow, text, since=-math.inf):
        return '%s\nG11:\n%s\ncompared:\n%s' % (text, shadow.timeline(since), shadow.rows_text())

    def never(self, shadow, actions, since, until=math.inf, what='the window'):
        found = [(s['action'], s['reasons'][:2]) for s in shadow.acts(actions, since, until)]
        self.assertEqual(found, [], self.why(shadow, 'G11 decided %s in %s' % (actions, what)))

    def met(self, shadow, act, categories=('agree', 'timing')):
        """The comparison row of G11's would-act `act` (a step), one of `categories`."""
        rows = [
            r
            for r in shadow.compared()
            if r['kind'] == 'decision' and r['action'] == act['action'] and r['at'] <= act['at']
        ]
        self.assertTrue(rows, self.why(shadow, 'no comparison for %s' % act['action']))
        self.assertIn(rows[-1]['category'], categories, self.why(shadow, 'category'))
        return rows[-1]


# ---- the 36 journeys, with the §9 table's "must decide / must never" ---------------------------


class NetworkOutageShadow(ShadowReplay, replay.NetworkOutageReplay):
    """§9: wait (gate.outage) until the end, then the watchdog's window and this install's
    jitter; earning again within 5 min with no action. Never a restart, reload or probe in the
    outage. Live's test request (and the idle reload it runs while the outage lasts) are
    live_only, held:outage (I3 holds reloads in an outage too)."""

    def test_the_outage_is_detected_and_the_stall_ladder_holds_its_restart(self):
        super().test_the_outage_is_detected_and_the_stall_ladder_holds_its_restart()
        self.g11_waited_out()

    def test_the_watchdog_waits_out_the_outage_too(self):
        super().test_the_watchdog_waits_out_the_outage_too()
        self.g11_waited_out()

    def g11_waited_out(self):
        shadow = self.settle()
        event = shadow.mac.darkbloom.trust_events[-1]
        self.never(shadow, CHANGES, event['start'], what='the outage or after it')
        held = [s for s in shadow.steps if 'phase.outage.open' in s['reasons']]
        self.assertTrue(held, self.why(shadow, 'no outage phase'))
        during = shadow.between(held[0]['at'], event['end'])
        self.assertTrue(all('phase.outage.open' in s['reasons'] for s in during))
        after = shadow.between(event['end'], event['end'] + 10 * MINUTE)
        self.assertTrue(any('phase.outage.open' in s['reasons'] for s in after))  # the window
        for row in shadow.compared():
            self.assertEqual((row['category'], subtype(row)), ('live_only', 'held:outage'))


class MeasuredAttestDropShadow(ShadowReplay, replay.MeasuredAttestDropReplay):
    """§9: the trust link (coordinator_offline for 'untrusted', per chain_link) waits out 16 /
    10 minutes, then one restart; its probation fails, a notice, the cause held. Never a second
    restart; live's second one on 'untrusted' is live_only. With 'online' live's stall ladder
    restarts at 9 minutes, before trust matures: G11 takes that restart as the cause's rung and
    never decides its own (live_only phase:probation, G11 then waiting on live's test request)."""

    def test_manager_on_online_but_not_authorized(self):
        super().test_manager_on_online_but_not_authorized()
        self.g11_trust_then_told()

    def test_manual_online_but_not_authorized(self):
        super().test_manual_online_but_not_authorized()
        self.g11_trust_then_told()

    def test_manager_on_untrusted(self):
        super().test_manager_on_untrusted()
        shadow = self.settle()
        event = shadow.mac.darkbloom.trust_events[-1]
        first = shadow.first('restart', event['start'])
        self.assertIsNotNone(first, self.why(shadow, 'no restart'))
        link = ('coordinator_offline', 'coordinator_offline')
        self.assertEqual((first['cause'], first['link']), link)
        self.assertAlmostEqual(first['at'] - event['start'], 10 * MINUTE, delta=MINUTE)
        seen = [s for s in shadow.between(event['start']) if s['link'] == link[1]][0]
        self.assertTrue(all(s['action'] == 'wait' for s in shadow.between(seen['at'], first['at'])))
        row = self.met(shadow, first, ('timing',))
        self.assertGreater(row['delta_s'], 0)  # G11 restarts before live's watchdog
        self.never(shadow, ('restart',), row['live_at'], event['end'], 'after the restart taken')
        second = [r for r in shadow.compared('live_only') if r['live_action'] == 'restart']
        self.assertEqual([subtype(r) for r in second], ['wait:ladder.exhausted'])

    def g11_trust_then_told(self):
        shadow = self.settle()
        event = shadow.mac.darkbloom.trust_events[-1]
        drop = [s for s in shadow.between(event['start'], event['end']) if s['link'] == 'trust']
        self.assertTrue(drop, self.why(shadow, 'never saw the trust link'))
        self.assertEqual((drop[0]['action'], drop[0]['reasons'][0]), ('wait', 'ladder.maturing'))
        self.assertAlmostEqual(drop[0]['deadline'] - event['start'], 16 * MINUTE, delta=MINUTE)
        self.assertEqual(drop[0]['next'], 'restart')
        changes = ('restart', 'reload', 'purge_reload', 'probe')
        self.never(shadow, changes, event['start'], event['end'], 'the trust drop')
        told = shadow.acts(('notify',), event['start'])
        self.assertEqual([n['cause'] for n in told], ['trust'], self.why(shadow, 'notices'))
        failed = [
            s['verified']
            for s in shadow.between(event['start'], told[0]['at'] + 1)
            if s['verified'] and s['verified']['action'] == 'restart'
        ]
        self.assertTrue(failed and failed[-1]['outcome'] in gsp.FAILED, failed)
        held = shadow.between(told[0]['at'] + 1, event['end'])
        self.assertTrue(held)
        self.assertTrue(all(['restart', 'ladder.cause_held'] in s['blocked'] for s in held))
        restart = [r for r in shadow.compared('live_only') if r['live_action'] == 'restart']
        self.assertEqual([subtype(r) for r in restart], ['phase:probation'])


class DrainedNightShadow(ShadowReplay, replay.DrainedNightReplay):
    """§9: a killed start leaves closed(own): a restart within OBSERVE + 2 min, never more than
    one; a drain that timed out: restart at once, never waiting out the watchdog's window.
    The fake's pick blocks the control loop, which reads as a wake, so G11 (like live's watchdog)
    first settles OBSERVE_SECONDS. Live's drained restore doesn't wait for that settle and
    restarts 60 s before G11's deadline: agree, on G11's deadline (review S4)."""

    def test_the_manager_restarts_a_provider_left_drained_before_the_deadline(self):
        super().test_the_manager_restarts_a_provider_left_drained_before_the_deadline()
        self.g11_restarted(by_deadline=True)

    def test_in_manual_mode_too(self):
        super().test_in_manual_mode_too()
        self.g11_restarted(by_deadline=True)

    def test_a_drain_that_timed_out_is_restarted(self):
        super().test_a_drain_that_timed_out_is_restarted()
        self.g11_restarted(by_deadline=False)

    def test_a_drain_that_timed_out_in_manual_mode_too(self):
        super().test_a_drain_that_timed_out_in_manual_mode_too()
        self.g11_restarted(by_deadline=False)

    def g11_restarted(self, by_deadline):
        shadow = self.settle()
        closed = [s for s in shadow.steps if s['health'] == 'closed']
        self.assertTrue(closed, self.why(shadow, 'never saw the closed admission'))
        seen = closed[0]['at']
        self.assertIn('owner.bloomgauge', closed[0]['reasons'])
        self.assertFalse([s for s in closed if 'phase.closed.open' in s['reasons']])  # at once
        restarts = shadow.acts(('restart', 'start'), seen)
        if by_deadline:
            self.assertEqual(restarts, [], self.why(shadow, 'live restarted first'))
            (row,) = [r for r in shadow.compared() if r['live_action'] == 'restart']
            found = (row['kind'], row['category'], subtype(row))
            self.assertEqual(found, ('live', 'agree', 'deadline'))
            due = row['deadline']
        else:
            self.assertEqual(len(restarts), 1, self.why(shadow, 'one restart'))
            self.met(shadow, restarts[0], ('agree',))
            due = restarts[0]['at']
        self.assertLessEqual(due - seen, manager.OBSERVE_SECONDS + 2 * MINUTE)


class StuckStopShadow(ShadowReplay, replay.StuckStopReplay):
    """§9: a stop (run false): one notice, never a restart or reload of it; BloomGauge's own
    Stop is told at once, `darkbloom stop` in Terminal after manager.stuck's 3-minute grace. The
    On test: the fake's On runs its repair inside the On action itself, so G11 never sees the
    closed admission that is yours to repair (live_only, G11's last step saw your stop)."""

    def test_bloomgauge_s_stop_whose_drain_timed_out_stays_stopped(self):
        super().test_bloomgauge_s_stop_whose_drain_timed_out_stays_stopped()
        self.g11_told_once(grace=0)

    def test_darkbloom_stop_in_terminal_in_manual_mode(self):
        super().test_darkbloom_stop_in_terminal_in_manual_mode()
        self.g11_told_once(grace=manager.STUCK_GRACE_SECONDS)

    def test_darkbloom_stop_in_terminal_with_the_manager_on(self):
        super().test_darkbloom_stop_in_terminal_with_the_manager_on()
        self.g11_told_once(grace=manager.STUCK_GRACE_SECONDS)

    def test_on_after_it_is_yours_to_have_repaired(self):
        super().test_on_after_it_is_yours_to_have_repaired()
        shadow = self.g11_told_once(grace=0)
        (row,) = shadow.compared('live_only')
        self.assertEqual((row['live_action'], subtype(row)), ('restart', 'none:desire.stuck'))

    def g11_told_once(self, grace):
        shadow = self.settle()
        stuck = [s for s in shadow.steps if 'desire.stuck' in s['reasons']]
        self.assertTrue(stuck, self.why(shadow, 'never saw the stop'))
        seen, last = stuck[0]['at'], stuck[-1]['at']
        told = shadow.acts(('notify',), seen)
        self.assertEqual([n['cause'] for n in told], ['stuck_stop'], self.why(shadow, 'notices'))
        self.assertAlmostEqual(told[0]['at'] - seen, grace, delta=MINUTE)
        self.met(shadow, told[0], ('agree',))
        self.never(shadow, CHANGES, seen, last + 1, 'your stop')
        return shadow


class OwedStartShadow(ShadowReplay, replay.OwedStartReplay):
    """§9: the start BloomGauge owes goes after 90 s; waits for the budget's retryAt; isn't held
    by an outage; under quarantine, one notice at 6 h. Never a second start, never dropped."""

    def test_a_back_off_longer_than_the_window_is_waited_out(self):
        super().test_a_back_off_longer_than_the_window_is_waited_out()
        self.settle()
        for shadow in self.shadows:
            crash = shadow.mac.darkbloom.exits[-1][0]
            starts = shadow.acts(('start', 'restart'), crash)
            self.assertEqual(len(starts), 1, self.why(shadow, 'one start'))
            self.assertAlmostEqual(starts[0]['at'] - crash, 1500, delta=MINUTE)  # retryAt
            waits = shadow.between(crash + 90 + STEP_SECONDS, starts[0]['at'])
            self.assertTrue(waits and all(s['reasons'][0] == 'budget.backoff' for s in waits))
            self.met(shadow, starts[0], ('agree',))

    def test_a_darkbloom_outage_does_not_hold_the_start(self):
        super().test_a_darkbloom_outage_does_not_hold_the_start()
        shadow = self.settle()
        crash = shadow.mac.darkbloom.exits[-1][0]
        self.assertTrue([s for s in shadow.between(until=crash) if s['health'] == 'outage'])
        (start,) = shadow.acts(('start', 'restart'), crash)
        self.assertEqual(start['action'], 'start')
        self.assertTrue(90 <= start['at'] - crash <= 90 + 2 * STEP_SECONDS)
        self.met(shadow, start, ('agree',))

    def test_a_start_that_can_t_come_is_given_up_once_and_said(self):
        super().test_a_start_that_can_t_come_is_given_up_once_and_said()
        shadow = self.settle()
        crash = shadow.mac.darkbloom.exits[-1][0]
        self.never(shadow, ('start', 'restart'), crash, what='the quarantine')
        (told,) = shadow.acts(('notify',), crash)
        self.assertEqual(told['cause'], 'owed_gave_up')
        self.assertAlmostEqual(told['at'] - crash, manager.STOPPED_OWED_SECONDS, delta=2 * MINUTE)
        waits = shadow.between(crash + 90 + STEP_SECONDS, told['at'])
        self.assertTrue(all(s['reasons'][0] == 'budget.quarantine' for s in waits))
        self.met(shadow, told, ('agree',))


def unloaded_at(shadow):
    """When Darkbloom unloaded the model during the journey (after G11 was attached)."""
    start = shadow.steps[0]['at']
    return min(at for at, _ in shadow.mac.darkbloom.unloads if at >= start)


class FailedReloadShadow(ShadowReplay, replay.FailedReloadReplay):
    """§9: reload, which fails (a load error, or its 4 minutes), then a restart within 30 min
    of the unload, earlier than live's (timing). Never a second restart for it. A session that
    never served on a model whose demand fell 95% is never restarted (the stall ladder's demand
    bar). After the journey the fake's quiet night looks like a stall to the verdict trigger
    (gemma's demand is still there, this Mac's own share says ~11 jobs were due): G11 restarts
    it, where live's verdict trigger only sends test requests during its own soak."""

    def test_manager_on(self):
        super().test_manager_on()
        self.g11_escalated()

    def test_manual_mode(self):
        super().test_manual_mode()
        self.g11_escalated()

    def test_manual_mode_a_session_that_never_served(self):
        super().test_manual_mode_a_session_that_never_served()
        shadow = self.g11_escalated()
        self.never(shadow, ('restart',), -math.inf, unloaded_at(shadow), 'the thin session')

    def g11_escalated(self):
        shadow = self.settle()
        unloaded = unloaded_at(shadow)
        first = shadow.acts(since=unloaded)[0]
        self.assertEqual(first['action'], 'reload')
        self.assertLessEqual(first['at'] - unloaded, MINUTE)
        self.met(shadow, first, ('agree',))
        restarts = shadow.acts(('restart',), unloaded)
        restarts = [a for a in restarts if a['cause'] == 'model_not_loaded']
        self.assertEqual(len(restarts), 1, self.why(shadow, 'one restart', unloaded))
        self.assertLessEqual(restarts[0]['at'] - unloaded, 30 * MINUTE)
        row = self.met(shadow, restarts[0], ('timing',))
        self.assertGreater(row['delta_s'], 2 * MINUTE)  # earlier than live
        return shadow


class SavedListShadow(ShadowReplay, replay.SavedListReplay):
    """§9: the owed start's target is provider.toml's list, never a single model over it."""

    def test_a_restart_keeps_the_saved_list(self):
        super().test_a_restart_keeps_the_saved_list()
        shadow = self.settle()
        (start,) = shadow.acts(('start', 'restart'), shadow.mac.darkbloom.exits[-1][0])
        self.assertEqual((start['action'], start['target']), ('start', sorted([GPT, QWEN])))
        self.met(shadow, start, ('agree',))


class FileCacheShadow(ShadowReplay, replay.FileCacheReplay):
    """§9: purge, then reload, within a minute; never a restart."""

    def test_the_cache_is_purged_then_the_model_loads(self):
        super().test_the_cache_is_purged_then_the_model_loads()
        shadow = self.settle()
        unloaded = unloaded_at(shadow)
        first = shadow.acts(since=unloaded)[0]
        self.assertEqual((first['action'], first['cause']), ('purge_reload', 'model_not_loaded'))
        self.assertLessEqual(first['at'] - unloaded, MINUTE)
        self.met(shadow, first, ('agree',))
        self.never(shadow, ('restart', 'start'), unloaded)


class ResidualMemoryShadow(ShadowReplay, replay.ResidualMemoryReplay):
    """§9: 5e-06 GB is model_not_loaded, not loading: one reload within a minute, a session
    that never served too. The never-served session (gemma's demand down 95%) is only probed,
    never restarted, before its unload (the stall ladder's demand bar)."""

    def test_a_few_bytes_are_not_a_load(self):
        super().test_a_few_bytes_are_not_a_load()
        self.g11_reloaded()

    def test_in_manual_mode_too(self):
        super().test_in_manual_mode_too()
        self.g11_reloaded()

    def test_a_session_that_never_served_is_reloaded_as_fast(self):
        super().test_a_session_that_never_served_is_reloaded_as_fast()
        shadow = self.g11_reloaded()
        self.never(shadow, ('restart',), -math.inf, unloaded_at(shadow), 'the thin session')

    def g11_reloaded(self):
        shadow = self.settle()
        unloaded = unloaded_at(shadow)
        (reload,) = shadow.acts(('reload',), unloaded)
        self.assertLessEqual(reload['at'] - unloaded, MINUTE)
        self.assertEqual(reload['link'], 'model_not_loaded')
        loading = [s for s in shadow.between(unloaded, reload['at']) if s['phase'] == 'loading']
        self.assertEqual(loading, [], self.why(shadow, 'waited on loading'))
        self.met(shadow, reload, ('agree',))
        self.never(shadow, ('restart',), unloaded, what='after the unload')
        return shadow


class LockOutShadow(ShadowReplay, replay.LockOutReplay):
    """§9: a test request at 10-15 min into the refused session, a restart at 20-25 min if no
    job came; none when the request unlocks work. Never a restart before a test request. G11
    knows the owner's key worked (Sep 29 08:41) except in Manual below: without that it leaves
    the test request to live (pre.no_key, live_only) and restarts after live's. Since
    friday-set live is earlier on both rungs (B15's test request right after the start; the
    session trigger's at ~7.5 min and restart at ~17.5 min): where live's first test request
    unlocks work G11 never acts, and where it doesn't G11 follows live's ladder (g11_followed_live)
    instead of running its own."""

    key_worked = True

    def test_demand_mode_probes_then_restarts(self):
        super().test_demand_mode_probes_then_restarts()
        self.g11_followed_live()

    def test_after_steady_work_on_another_model_too(self):
        super().test_after_steady_work_on_another_model_too()
        self.g11_followed_live()

    def test_manual_mode_probes_then_restarts(self):
        self.key_worked = False
        super().test_manual_mode_probes_then_restarts()
        # Without the key G11 would leave the test request to live (pre.no_key); since
        # friday-set live's comes first anyway (~10.8 min, the Guardian's cadence in Manual),
        # before G11 suspects the stall, so G11 follows live's ladder as in demand mode.
        self.g11_followed_live()

    def test_a_test_request_that_works_needs_no_restart(self):
        super().test_a_test_request_that_works_needs_no_restart()
        shadow = self.settle()
        session = shadow.refused[-1]
        # B15 (friday-set): live's own test request right after the start (switch-probe, ~2
        # min in) is served and unlocks the session, long before G11's 10 minutes of silence
        # (STALL_SUSPECT_SECONDS). There is no stall left to probe or restart: G11 sees the Mac
        # earning and never acts, and nothing is left to compare but the two switches.
        mac = shadow.mac
        tried = [at for at, *_ in mac.darkbloom.probes if at >= session]
        paid = self.paid_at(mac, session)
        story = replay.story(mac, session)
        self.assertTrue(tried and tried[0] - session < gsp.STALL_SUSPECT_SECONDS, story)
        self.assertTrue(paid is not None and paid - session < gsp.STALL_SUSPECT_SECONDS)
        self.never(shadow, gsp.ACTING, session)
        after = shadow.between(paid + 2 * MINUTE, paid + 10 * MINUTE)
        self.assertTrue(after and all(s['health'] == 'earning' for s in after))
        found = [r['category'] for r in shadow.compared() if r['category'] != 'excluded']
        self.assertEqual(found, [], self.why(shadow, 'compared', session))

    def g11_followed_live(self, session=None, earns=True):
        """B15 and the stall ladder's session trigger (friday-set: SESSION_SILENCE_SECONDS 5
        min, SESSION_RESTART_SILENCE_SECONDS 15 min): live's test request lands ~7.5 min into the
        refused session and its restart ~17.5 min in, each before G11's own bar (10 min of
        silence to suspect, 20 to confirm). So G11 sends no test request of its own: it takes
        live's as its ladder's (a probation for the stall, then the rung failed when no job
        came) and waits for its confirmation, which live's restart pre-empts; the new session
        earns. Both of live's acts are live_only; G11 never restarts, before a test request
        or after. H1's never-served rule fires on its own before live's restart: live's test
        requests are no jobs of the session (B15's switch-probe included)."""
        shadow = self.settle()
        session = shadow.refused[-1] if session is None else session
        mac = shadow.mac
        tried = [at for at, *_ in mac.darkbloom.probes if at >= session]
        self.assertTrue(tried, replay.story(mac, session))
        self.assertIsNone(shadow.first('probe', session), self.why(shadow, 'own probe', session))
        rows = [r for r in shadow.compared('live_only') if r['live_at'] >= session]
        self.assertEqual(
            [(r['live_action'], subtype(r)) for r in rows],
            [('probe', 'none:health.ready_idle'), ('restart', 'wait:ladder.unconfirmed')],
            self.why(shadow, 'live_only', session),
        )
        probe, restart = rows
        self.assertLess(restart['live_at'] - session, gsp.STALL_CONFIRM_SECONDS)
        # Live's test request is G11's ladder rung: a probation for the stall right after it.
        opened = shadow.between(probe['live_at'], probe['live_at'] + 2 * STEP_SECONDS)
        found = [(s['phase'], s['cause']) for s in opened]
        self.assertIn(('probation', 'stall'), found, self.why(shadow, 'probation', session))
        # At live's restart: suspected, the test request spent and failed, not yet confirmed.
        (held,) = shadow.between(restart['live_at'] - STEP_SECONDS + 1, restart['live_at'] + 1)
        self.assertEqual((held['action'], held['reasons'][0]), ('wait', 'ladder.unconfirmed'))
        self.assertEqual((held['health'], held['cause']), ('stall_suspected', 'stall'))
        self.assertIn(['probe', 'ladder.failed'], held['blocked'])
        suspected = [
            s for s in shadow.between(session, restart['live_at'] + 1)
            if s['health'] == 'stall_suspected'
        ]  # fmt: skip
        self.assertTrue(suspected, self.why(shadow, 'never suspected', session))
        self.assertGreater(suspected[0]['at'], probe['live_at'])  # live's test request first
        self.assertIn('trigger.session', suspected[0]['reasons'])
        self.assertEqual(suspected[0]['stall'].get('sessionJobs'), 0)
        self.never(shadow, ('restart', 'start', 'bootstrap', 'probe'), session)
        if not earns:
            return shadow
        paid = self.paid_at(mac, session)
        after = shadow.between(paid + 2 * MINUTE, paid + 10 * MINUTE)
        self.assertTrue(after and all(s['health'] == 'earning' for s in after))
        return shadow


class SharedAccountShadow(ShadowReplay, replay.SharedAccountReplay):
    """§9: H1's rule on this Mac's own served requests, then a test request, one restart, and a
    notice once the restart budget quarantines (G4; live's notice counts as told). Never another
    Mac's jobs as a fix: the other Mac earns all day, and the restart's new session, refused too,
    fails its probation on this Mac's own requests. Since friday-set live's test request and
    restart both come before G11's (LockOutShadow.g11_followed_live): G11 suspects the stall on
    its own (live's test requests, B15's switch-probe included, are no jobs of the session) and
    judges live's rungs."""

    key_worked = True

    def test_another_mac_s_earnings_are_not_this_mac_s_paid_work(self):
        super().test_another_mac_s_earnings_are_not_this_mac_s_paid_work()
        session, again = self.shadow.refused[-2:]  # the restart's new session is refused too
        shadow = LockOutShadow.g11_followed_live(self, session, earns=False)
        (restart,) = [r for r in shadow.compared('live_only') if r['live_action'] == 'restart']
        self.assertEqual(restart['live_at'], replay.restarts(shadow.mac, session)[0][0])
        # Live's test request and restart, judged on this Mac's own requests: neither helped.
        verified = [s['verified'] for s in shadow.steps if s['verified']]
        stall = [v for v in verified if v.get('cause') == 'stall']
        self.assertEqual([v['outcome'] for v in stall], ['not_fixed', 'not_fixed'])
        self.assertEqual([v['action'] for v in stall], ['probe', 'restart'])
        held = [s for s in shadow.between(restart['live_at']) if s['cause'] == 'stall']
        self.assertTrue(['restart', 'ladder.cause_held'] in held[-1]['blocked'])
        self.assertTrue(['notify', 'ladder.told'] in held[-1]['blocked'])  # G4's notice
        # The new session: never served on this Mac's own requests (B15's served test request
        # right after the start is no job), so the stall is confirmed, never earning, though the
        # other Mac earns all day.
        after = shadow.between(again)
        found = [s for s in after if s['health'] == 'stall_confirmed']
        self.assertTrue(found, self.why(shadow, 'new session', again))
        self.assertIn('trigger.session', found[0]['reasons'])
        self.assertEqual([s for s in after if s['health'] == 'earning'], [])


class UnloadedAgentShadow(ShadowReplay, replay.UnloadedAgentReplay):
    """§9: load the launch agent again within 5 minutes; never a restart. After your own
    `darkbloom stop`: nothing, not even a notice (the stuck-stop grace)."""

    def test_manager_on_loads_it_again(self):
        super().test_manager_on_loads_it_again()
        self.g11_loaded_again()

    def test_in_manual_mode_too(self):
        super().test_in_manual_mode_too()
        self.g11_loaded_again()

    def test_a_users_stop_is_still_respected(self):
        super().test_a_users_stop_is_still_respected()
        shadow = self.settle()
        stop = shadow.mac.darkbloom.exits[-1][0]
        self.never(shadow, gsp.ACTING, stop, what='your stop')
        self.assertEqual(shadow.compared(), [])

    def g11_loaded_again(self):
        shadow = self.settle()
        failed = shadow.mac.darkbloom.exits[-1][0]
        (boot,) = shadow.acts(since=failed)
        self.assertEqual((boot['action'], boot['cause']), ('bootstrap', 'agent_unloaded'))
        self.assertLessEqual(boot['at'] - failed, 5 * MINUTE)
        self.met(shadow, boot, ('agree',))


class SleepShadow(ShadowReplay, replay.SleepReplay):
    """§9: nothing while asleep or in a DarkWake; after the wake the readings settle 180 s, then
    one reload; never a restart. Live reloads at the first tick after the wake, while G11's
    readings are still stale there (its G1 scope and the verdict come from before the sleep): live
    fixes it first, live_only."""

    def test_a_flat_battery_night(self):
        super().test_a_flat_battery_night()
        self.g11_slept()

    def test_lid_closed_with_maintenance_dark_wakes(self):
        super().test_lid_closed_with_maintenance_dark_wakes()
        self.g11_slept()

    def g11_slept(self):
        shadow = self.settle()
        start, end = shadow.mac.sleeps[-1]
        asleep = shadow.between(start + 1, end)
        self.assertTrue(all((s['action'], s['health']) == ('none', 'asleep') for s in asleep))
        self.never(shadow, ('restart', 'start', 'bootstrap', 'probe'), start, what='the night')
        self.assertLessEqual(len(shadow.acts(('reload', 'purge_reload'), start)), 1)
        woke = shadow.between(end, end + 3 * MINUTE)
        self.assertTrue(woke and all(s['action'] in ('wait', 'none') for s in woke))
        (row,) = shadow.compared('live_only')
        self.assertEqual((row['live_action'], subtype(row)), ('reload', 'wait:inputs.stale_scope'))


class UpdateWindowShadow(ShadowReplay, replay.UpdateWindowReplay):
    """§9: Darkbloom updating itself: wait until it is promoted (and hold after a relaunch);
    never a restart or reload in the window."""

    def test_a_self_update_runs_undisturbed(self):
        super().test_a_self_update_runs_undisturbed()
        self.g11_waited()

    def test_an_update_whose_first_start_fails_is_left_to_darkbloom(self):
        super().test_an_update_whose_first_start_fails_is_left_to_darkbloom()
        self.g11_waited()

    def g11_waited(self):
        shadow = self.settle()
        update = shadow.mac.darkbloom.updates[-1]
        self.never(shadow, CHANGES, update['start'], update['promoted'], 'the update window')
        window = shadow.between(update['start'], update['promoted'])
        self.assertTrue(any(s['phase'] == 'updating' for s in window))
        self.assertEqual([r for r in shadow.compared() if r['category'] != 'excluded'], [])


# ---- field cases from Darkbloom's Slack (Sep 26-29; the design's last section) ------------------
# Not replayed here, and why:
#   - another app on Darkbloom's port (Ollama on 11434): the fake has no port and no known
#     daemon-state signature for it, and the plan has no cause for it yet (it would walk
#     model_not_loaded's ladder: reload, restart, notice). WP4, with the signature from the thread.
#   - base-reward gaps (a busy Mac paid last, gaps a reboot fixed): verdict interpretation, which
#     needs the real G3 on credits (WP4: the fake writes credits and samples).
#   - a stall that a stop/start fixed, and "launchctl bootstrap failed: 5": LockOutShadow and
#     UnloadedAgentShadow above are those shapes.


class HeadlessBootstrapShadow(ShadowReplay, replay.Replay):
    """A Mac with no console login (headless, over SSH): launchd can't load Darkbloom's agent
    into gui/<uid>, so every `launchctl bootstrap` fails. The field case wants one try, then a
    notice, never a loop. G11 tries at 90 s and once more 5 minutes later (bootstrap is a
    retried rung), and passes it over once it failed twice in 24 h; you are told after the first
    try (live's notice comes with it, and G11 counts it as told). Live keeps trying every 5
    minutes within the restart budget (live_only). A console-user precondition, for one try
    only, is review N9's follow-up."""

    def test_one_bootstrap_then_a_notice(self):
        mac = self.mac()
        self.manager_on(mac)
        db, o = mac.darkbloom, mac.app
        real = o.runner

        def headless(argv, **kwargs):
            if [str(a) for a in argv[:2]] == ['/bin/launchctl', 'bootstrap']:
                if gs.stepping():  # the tripwire's rule, for this runner too
                    raise AssertionError('G11 ran launchctl during a step')
                with db.lock:
                    db.commands.append((mac.clock.time(), [str(a) for a in argv]))
                    db.bootstraps.append(mac.clock.time())
                text = 'Bootstrap failed: 125: Domain does not support specified action\n'
                return subprocess.CompletedProcess(argv, 125, stdout='', stderr=text)
            return real(argv, **kwargs)

        o.runner = headless
        start = mac.clock.now
        db.failed_restart()
        self.watch(mac, 40 * MINUTE)
        self.assertFalse(db.running())
        live = [r for r in replay.restarts(mac, start) if r[1] == 'bootstrap']
        shadow = self.settle()
        boots = shadow.acts(('bootstrap',), start)
        self.assertTrue(boots, self.why(shadow, 'no bootstrap', start))
        self.assertLessEqual(len(boots), 2, self.why(shadow, 'a loop', start))
        self.assertLessEqual(boots[0]['at'] - start, 2 * MINUTE)
        for boot in boots:
            self.met(shadow, boot, ('agree',))
        stopped = [s for s in shadow.steps if ['bootstrap', 'ladder.failed_twice'] in s['blocked']]
        self.assertTrue(stopped, self.why(shadow, 'never passed over', start))
        self.assertIn(['notify', 'ladder.told'], stopped[0]['blocked'])
        self.never(shadow, ('bootstrap',), stopped[0]['at'], what='after two failures')
        self.never(shadow, ('restart', 'start', 'reload', 'purge_reload', 'probe'), start)
        self.assertGreater(len(live), len(boots))
        extra = [r for r in shadow.compared('live_only') if r['live_action'] == 'bootstrap']
        self.assertEqual(len(extra), len(live) - len(boots))


class PowerCutShadow(ShadowReplay, replay.Replay):
    """Power came back after a cut and the Mac was "verification pending" again. The cut is the
    Mac off (BloomGauge suspended as in a sleep; it isn't relaunched here), then Darkbloom's
    launch agent starts a new session at login that the coordinator verifies for 12 minutes.
    §4: verifying, with its 16-minute deadline, and no restart, reload or test request inside
    it; live holds too (guardian_budget's verifying gate)."""

    def test_verification_after_power_returns_is_waited_out(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        mac.system_sleep(2 * 3600)  # no power: nothing runs
        db.end_process('power cut')
        db.trust_delay = 12 * MINUTE
        db.spawn()  # the launch agent at login: a new session to verify
        back, started = mac.clock.now, db.proc.started_at
        self.watch(mac, 40 * MINUTE, until=db.earning_ready)
        self.assertEqual(replay.restarts(mac, back), [], replay.story(mac, back))
        self.dark_before(mac, back, 20 * MINUTE, 'after the power cut')
        shadow = self.settle()
        verifying = [s for s in shadow.between(back) if s['phase'] == 'verifying']
        self.assertTrue(verifying, self.why(shadow, 'never verifying', back))
        self.assertEqual(verifying[0]['deadline'], started + gsp.VERIFY_GRACE_SECONDS)
        self.assertIn('gate.verifying', verifying[0]['reasons'])
        until = started + gsp.VERIFY_GRACE_SECONDS
        self.never(shadow, CHANGES, back, until, 'the verification')


class StuckSwitchShadow(ShadowReplay, replay.Replay):
    """A `darkbloom switch` that never finished, the GPU busy all the while: daemon-state says
    switching (0.9.10+), nothing is warm, and the switch holds the engine (no load through the
    local endpoint). Live code has no deadline for it: its manager waits for the load, then
    tries its reloads, then its watchdog restarts Darkbloom after about 35 minutes. G11's
    switching deadline (the drain, a 30-s barrier and three retries: about 13 minutes) ends it
    as a closed admission that isn't BloomGauge's: a notice (shadow_only), never a restart of
    someone else's switch (W4, decided Oct 2: a switch from outside the app, whose target
    BloomGauge doesn't know, is told only)."""

    def test_the_switch_deadline_fires_and_tells_you(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        proc = db.proc
        write, completion = db.write_state, db.local_completion
        stuck = lambda: db.proc is proc

        def write_state():
            write()
            if stuck():
                state = json.loads(db.state_path.read_text())
                state['model_switch'] = {'outcome': 'switching'}
                state['capacity']['gpu_memory_active_gb'] = 20.9  # the other model, loading
                db.state_path.write_text(json.dumps(state))

        def local(request, timeout):
            if stuck():
                raise urllib.error.HTTPError(request.full_url, 503, 'switching', {}, None)
            return completion(request, timeout)

        db.write_state, db.local_completion = write_state, local
        start = mac.clock.now
        db.unload(GEMMA)  # the switch let go of the model it served
        self.watch(mac, 60 * MINUTE, until=lambda: not stuck() and db.earning_ready())
        shadow = self.settle()
        switching = [s for s in shadow.between(start) if s['phase'] == 'switching']
        self.assertTrue(switching, self.why(shadow, 'never switching', start))
        due = switching[0]['deadline']
        self.assertAlmostEqual(due - start, gsp.SWITCH_SECONDS, delta=MINUTE)
        (told,) = shadow.acts(('notify',), start)
        self.assertEqual((told['cause'], told['health']), ('closed', 'closed'))
        self.assertTrue(due <= told['at'] <= due + MINUTE)
        self.assertIn(['restart', 'pre.not_own'], told['blocked'])
        self.never(shadow, CHANGES, start)
        (row,) = shadow.compared('shadow_only')  # live never tells you
        self.assertEqual(row['action'], 'notify')
        restarts = [at for at, kind in replay.restarts(mac, start) if kind == 'start']
        self.assertTrue(restarts and restarts[0] - told['at'] > 15 * MINUTE)  # live, much later


# ---- Sep 30 00:02-06:05: eligibility lost all night (LOCKOUT-2026-09-30.md) ---------------------


class EligibilityLossNightShadow(ShadowReplay, replay.Replay):
    """Sep 30 on Andrew's Mac (manager on, home gemma, Keep my model loaded off, no Autopilot, no
    stop of yours), earning until 00:01. At 00:01:58 Darkbloom's own service restarted: a new
    session that got no job, and whose base reward stopped too (none from the 00:00 epoch to
    05:46): the verdict went unknown, then not_eligible from ~00:18 all night, while five similar
    Macs were busy (median 336 req/h). The 00:14 test request came back model_not_loaded
    ("Darkbloom's record of this Mac is out of date") though gemma was warm; gemma's demand per
    warm Mac was 0.28, under the stall ladder's 0.33 restart gate, so live held (stall-hold at
    00:24). Darkbloom unloaded gemma after 60 idle minutes (~01:03), a reload was refused
    "Insufficient memory" (its weights in file cache), and reloads kept loading it again without
    bringing the base back. Base from 05:46, the first paid job at 06:05.

    The fake: T0 is 00:02. The new session is warm, trusted and authorized in daemon-state, but
    the coordinator pays it no base until T0 + 344 min, routes it nothing until T0 + 363.7 min and
    answers a self-route test request model_not_loaded. A session started before T0 + 363.7 min
    is lost the same way (friday-set: live now restarts at ~00:24, the peer trigger; its new
    session stays lost, as the live replay's lost_sessions, so the night goes on as it did). A
    5-minute public-counter
    window with no job and 5 busy peers stands for network_evidence (live's peer trigger) and for
    G3's peers reading. At the first idle unload a load without a purge is refused for memory
    (the night's build). From then on live's idle reload stands aside and its watchdog purges and
    reloads ~14.5 min after each unload (01:17, 02:33, 03:48, 05:03; the night: 01:22, 02:35,
    03:50, 05:04), each a 'recovered' that restarts G3's count: ~15 min unknown, then
    not_eligible again, as on the night. The last unload (06:03) delays the first job to 06:19.

    G11 must decide: a test request (live's since friday-set: its session trigger sends it at
    ~00:09, before G11's 10 minutes, and G11 takes it as its ladder's rung); once the verdict
    says not_eligible and that request brought no job, a restart for not_eligible, a new session
    (EV 0.5 x 120 - 17.4 = 42.6; before the fix it only told you, then waited all night), ~4.5
    min before live's (timing); never a restart for model_not_loaded while the model is warm; at
    each idle unload a purge_reload within a minute (the plain reload passed over: pre.memory);
    no restart or test request once the base is back. Live's restart is the one G11 decided, so
    G11 judges it (not a hypothetical attempt): its new session is lost too, so it didn't help,
    and G11 tells you once, after that verdict (~00:44), and holds the night's one restart (BK
    Main: one restart per episode, then a notice), never deciding it again every 30 minutes
    (~9 would-restarts before). Each purge_reload is one would-act too,
    judged after its 4 minutes (not warm: didn't help), then held; live's reload that loads the
    model afterwards shows the rung works, so the next unload is purge-reloaded again."""

    key_worked = True  # Sep 29 08:41: a self-route test request worked with the owner's key

    BASE_BACK = 344 * MINUTE  # 05:46
    WORK_BACK = 363.7 * MINUTE  # 06:05:41
    PEER_RATES = [300.0, 320.0, 336.0, 350.0, 380.0]

    def night(self, mac):
        db = mac.darkbloom
        db.owner_api_key = 'owner-api-key'
        mac.network.demand[GEMMA] = {'active': 150, 'queued': 5, 'warm': 425}  # 0.35 before 00:02
        self.manager_on(mac)
        t0 = mac.clock.now
        base_back, work_back = t0 + self.BASE_BACK, t0 + self.WORK_BACK
        warm = []  # (at, gemma warm) after every tick: the public-counter windows
        self.refused_load = None
        real = SimpleNamespace(
            base=db.base_eligible, api=db.api_completion, register=db.register, step=db.step,
            tick=mac.tick,
        )  # fmt: skip

        def stale():
            return bool(db.proc is not None and getattr(db.proc, 'stale', False))

        def base_eligible(now):
            return False if stale() and now < base_back else real.base(now)

        lost = []  # set once the night's session is up: every later session is lost too

        def register(proc, now):
            if lost and now < work_back:
                proc.stale = True  # live's restart (friday-set): its new session is lost too
            real.register(proc, now)
            if getattr(proc, 'stale', False):
                proc.first_job_at = work_back

        def api_completion(request, timeout):
            now = mac.clock.now
            if not (stale() and now < work_back):
                return real.api(request, timeout)
            body = json.loads(request.data)
            prompt = ((body.get('messages') or [{}])[-1] or {}).get('content') or ''
            db.probes.append((now, body.get('model'), prompt, False))
            text = io.BytesIO(b'model_not_loaded')
            raise urllib.error.HTTPError(request.full_url, 503, 'model_not_loaded', {}, text)

        def step(now):
            before = len(db.unloads)
            real.step(now)
            if len(db.unloads) > before and self.refused_load is None and stale():
                self.refused_load = now  # a load without a purge: "Insufficient memory"
                url = 'http://127.0.0.1:8000/v1/chat/completions'
                data = json.dumps({'model': GEMMA, 'max_tokens': 1}).encode()
                headers = {'Authorization': 'Bearer ' + db.api_key}
                request = urllib.request.Request(url, data=data, headers=headers)
                with self.assertRaises(urllib.error.HTTPError):
                    db.local_completion(request, 180)
                self.assertTrue(db.proc.load_error, 'the load was not refused for memory')

        def tick():
            real.tick()
            warm.append((mac.clock.now, bool(db.proc and GEMMA in db.proc.warm)))

        def windows(now):
            out, start = [], t0 - t0 % 300 + 300
            while start + 300 <= now:
                seen = [ok for at, ok in warm if start <= at <= start + 300]
                if seen and all(seen) and now - 3600 < start + 300:
                    out.append({
                        'at': start + 300, 'start': start, 'model': GEMMA, 'cell': 'M5 Pro|48',
                        'dedicated': True, 'requests': 0, 'trusted': True, 'peers': 5,
                        'peer_rates': list(self.PEER_RATES),
                    })  # fmt: skip
                start += 300
            return out

        db.base_eligible, db.api_completion, db.register, db.step = (
            base_eligible, api_completion, register, step
        )
        mac.tick = tick
        mac.app.network_evidence = SimpleNamespace(own_windows=windows)
        self.shadow.verdict.peers = lambda now: {'busy': True, 'quietSeconds': max(0, now - t0)}
        db.restart()  # Darkbloom's own service restart, 00:01:58 -> 00:02:00
        db.proc.stale = True
        lost.append(t0)
        mac.network.demand[GEMMA] = {'active': 92, 'queued': 0, 'warm': 325}  # 0.28
        self.watch(mac, 40 * MINUTE)
        mac.network.demand[GEMMA] = {'active': 30, 'queued': 0, 'warm': 325}  # 0.07-0.13
        self.watch(mac, 380 * MINUTE - (mac.clock.now - t0))
        return t0, base_back, work_back

    def test_g11_restarts_once_the_verdict_confirms_the_lost_eligibility(self):
        mac = self.mac(unload_cache=True)
        db = mac.darkbloom
        t0, base_back, work_back = self.night(mac)
        # Live (friday-set): the session trigger's test request at ~00:09 (5 min of silence, was
        # 10), refused; the peer trigger's restart at ~00:24, whose new session is lost too (its
        # own test request refused); then a hold, reloads, and no paid job until 06:05.
        story = replay.story(mac, t0)
        tried = [(at, ok) for at, _, _, ok in db.probes if at >= t0]
        silence = stall_recovery.SESSION_SILENCE_SECONDS
        self.assertTrue(tried and silence <= tried[0][0] - t0 <= silence + 5 * MINUTE, story)
        self.assertFalse(tried[0][1])
        (live_restart,) = [at for at, _ in replay.restarts(mac, t0)]
        peer = stall_recovery.PEER_RESTART_SILENCE_SECONDS
        self.assertTrue(peer <= live_restart - t0 <= peer + 5 * MINUTE, story)
        self.assertEqual([ok for at, ok in tried if at > live_restart][:1], [False], story)
        self.assertTrue([e for e in mac.events(('stall-hold',)) if e[0] > live_restart], story)
        self.assertEqual([t for t in db.paid if t0 <= t < work_back], [], story)
        self.assertIsNotNone(self.paid_at(mac, work_back), story)
        unloads = [at for at, _ in db.unloads if t0 <= at < work_back]
        self.assertGreaterEqual(len(unloads), 4, story)
        self.assertIsNotNone(self.refused_load)

        shadow = self.settle()
        # The test request: live's, sent before G11's 10 minutes of silence (live_only), so G11
        # sends none of its own and takes live's as its ladder's (a probation for the stall).
        self.assertIsNone(shadow.first('probe', t0), self.why(shadow, 'own probe', t0))
        (row,) = [r for r in shadow.compared('live_only') if r['live_action'] == 'probe']
        self.assertEqual((row['live_at'], subtype(row)), (tried[0][0], 'none:health.ready_idle'))
        self.assertLess(row['live_at'] - t0, gsp.STALL_SUSPECT_SECONDS)
        opened = shadow.between(row['live_at'], row['live_at'] + 2 * STEP_SECONDS)
        found = [(s['phase'], s['cause']) for s in opened]
        self.assertIn(('probation', 'stall'), found, self.why(shadow, 'probation', t0))
        # The restart once not_eligible is confirmed and the test request brought no job: the
        # night's only one (it was 9 before the shadow counterfactual).
        restarts = shadow.acts(('restart',), t0)
        self.assertEqual(len(restarts), 1, self.why(shadow, 'one restart a night', t0))
        first = restarts[0]
        when = self.why(shadow, 'restart time', t0)
        self.assertTrue(15 * MINUTE <= first['at'] - t0 <= 20 * MINUTE, when)  # ~00:19
        self.assertGreater(first['at'], tried[0][0] + gsp.PROBE_VERIFY_SECONDS)
        found = (first['cause'], first['health'], first['link'], first['grounds'])
        self.assertEqual(found, ('not_eligible', 'not_eligible', 'unknown', 'deadline'))
        self.assertEqual(first['blocked'], [])
        for code in ('ladder.rung_1', 'track.restart=0.500', 'ev.restart=47.6'):
            self.assertIn(code, first['reasons'])
        self.assertEqual(first['target'], [GEMMA])
        # Live's restart is that one, ~4.5 min later: timing (it was shadow_only while live
        # never restarted).
        row = self.met(shadow, first, ('timing',))
        self.assertEqual((row['live_action'], row['live_at']), ('restart', live_restart))
        self.assertGreater(row['delta_s'], 2 * MINUTE)  # G11 earlier
        # Live carried it out, so G11 judges the real restart (not a hypothetical attempt): its
        # new session is lost too, so it didn't help. G11 then tells you once (~00:44) and holds
        # the restart for the night.
        judged = [
            s for s in shadow.between(t0)
            if s['verified'] and s['verified']['action'] == 'restart'
        ]  # fmt: skip
        self.assertEqual(len(judged), 1, self.why(shadow, 'restart judged', t0))
        self.assertEqual(
            judged[0]['verified'],
            {'action': 'restart', 'cause': 'not_eligible', 'at': live_restart,
             'outcome': 'not_fixed'},
        )  # fmt: skip
        notices = shadow.acts(('notify',), t0)
        self.assertEqual(len(notices), 1, self.why(shadow, 'one notice a night', t0))
        told = notices[0]
        self.assertTrue(0 < told['at'] - judged[0]['at'] <= 5 * MINUTE, when)
        found = (told['cause'], told['reasons'][0])
        self.assertEqual(found, ('not_eligible', 'notify.not_eligible'))
        self.assertIn(['restart', 'ladder.cause_held'], told['blocked'])
        # Live told you first (its stall-hold after its restart's session got nothing): timing.
        row = self.met(shadow, told, ('timing',))
        self.assertEqual(row['live_who'], 'stall.hold')
        # One row for the restart, judged not_fixed; no hypothetical verify row.
        rows = [
            r for r in shadow.final_rows if r['kind'] == 'decision' and r['action'] == 'restart'
        ]
        self.assertEqual([r['category'] for r in rows], ['timing'])
        verify = [r for r in shadow.final_rows if r['kind'] == 'verify']
        self.assertFalse([r for r in verify if json.loads(r['evidence']).get('hypothetical')])
        found = [json.loads(r['evidence'])['outcome'] for r in verify if r['action'] == 'restart']
        self.assertEqual(found, ['not_fixed'])
        # Every idle unload: purge + reload within a minute (the load was refused for memory),
        # beside live's own reload (B21, 1ba6eec/eadb747 in thursday-set: the old load error no
        # longer holds it for the watchdog's 14 minutes, and a memory refusal clears the file
        # cache at once, so they agree); one would-act each (not again every 4 minutes), no
        # restart for the unloaded model (the night's restart is spent) and no second notice
        # (the night's notice came after its restart). Once judged, G11 rests: ready and idle
        # after the first, then the night's exhausted ladder.
        for unloaded in unloads:
            act = shadow.acts(since=unloaded)[0]
            found = (act['action'], act['cause'], act['blocked'])
            purge = ('purge_reload', 'model_not_loaded', [['reload', 'pre.memory']])
            self.assertEqual(found, purge, self.why(shadow, 'after the unload', unloaded))
            self.assertLessEqual(act['at'] - unloaded, MINUTE)
            row = self.met(shadow, act, ('agree',))
            self.assertTrue(0 <= row['delta_s'] <= 2 * MINUTE, when)  # live's reload
            judged = act['at'] + gsp.VERIFY['purge_reload'][0]
            after = shadow.between(judged, act['at'] + 6 * MINUTE)
            self.assertTrue(after, when)
            self.never(shadow, CHANGES + ('notify',), act['at'] + 1, judged, 'the verify window')
            held = after[0]
            if held['action'] == 'none':
                self.assertEqual(held['reasons'][0], 'health.ready_idle', when)
                continue
            self.assertEqual((held['action'], held['reasons'][0]), ('wait', 'ladder.exhausted'))
            # Live's reload took (the model is loaded): the night's cause again, its restart and
            # notice both spent.
            self.assertEqual(held['cause'], 'not_eligible', when)
            blocked = dict((a, code) for a, code in held['blocked'])
            self.assertEqual(
                (blocked['restart'], blocked['notify']), ('ladder.cause_held', 'ladder.told')
            )
        self.assertLessEqual(unloads[0] - self.refused_load, 1)
        reloads = shadow.acts(('purge_reload',), t0)
        every = [at for at, _ in db.unloads if at >= t0]
        self.assertEqual(len(reloads), len(every), self.why(shadow, 'one per unload', t0))
        self.never(shadow, ('reload',), t0, what='the night (file cache)')
        # Once Darkbloom pays the base again: no restart or test request; earning after a job.
        self.never(shadow, ('restart', 'probe', 'start', 'bootstrap'), base_back, what='base back')
        paid = self.paid_at(mac, work_back)
        after = shadow.between(paid + 2 * MINUTE, paid + 10 * MINUTE)
        self.assertTrue(after and all(s['health'] == 'earning' for s in after))


def tearDownModule():
    if not REPORT:
        return
    out = ['', 'G11 beside the replays (categories after a 31-minute tail):']
    for name, shadow in REPORTED:
        counts = collections.Counter(r['category'] for r in shadow.compared())
        out += ['%s  %s' % (name, dict(sorted(counts.items()))), shadow.timeline()]
        out += [shadow.rows_text()] if shadow.compared() else []
    print('\n'.join(out), file=sys.stderr)


if __name__ == '__main__':
    unittest.main()
