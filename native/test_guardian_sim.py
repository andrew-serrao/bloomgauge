"""Guardian G6: a seeded multi-day fault simulation of one Mac (test only, private).

Andrew's Mac (M5 Pro, 48 GB, gemma home, Manager On, steady work) runs for days on the fake
Darkbloom (fake_darkbloom.py) with a fast-forwarded clock (one control tick a minute) while a
seeded schedule injects the faults behind the dark periods in the Sep 5-29 ledger
(own-evidence.md §1.3-1.7) and Darkbloom's failure inventory (darkbloom-code.md §3): idle
unloads (some blocked by file cache), stuck drains (BloomGauge's own, or a stop of the user's
whose drain timed out, which must never be undone), trust flaps, Darkbloom-wide outages, memory
hogs, routing lock-outs, crashes, sleep (lid closed with DarkWakes, a flat battery),
self-updates, Autopilot, the user's pause and manual picks (which turn the manager off).
After every step (a simulated minute, and every provider command) the invariants are checked:

  restarts-per-hour   at most 3 automatic restarts in any rolling hour
  restarts-per-day    at most 6 automatic restarts in any rolling day
  restart-in-window   no restart during a Darkbloom-wide outage, a drain, the coordinator's
                      verification of the Mac, a self-update window or the user's pause
  autopilot-command   no model command (start, stop, switch, a load through the local
                      endpoint) while an Autopilot flag is set
  unpaid-recovery     a recovery counts only when earning resumes: the base reward and a paid
                      job (or, while the network has none for this Mac, the base reward alone)
                      within 30 min of every recovery BloomGauge reports
  dark-run            no recoverable dark run longer than 20 min (dark: neither base-reward
                      eligible nor paid work; asleep, an outage, an update window, the user's
                      pause, Autopilot and a memory hog with nothing loaded aren't recoverable)

Restarts are BloomGauge's `darkbloom start/stop/restart/switch` and `launchctl bootstrap`;
the user's own commands (and the picks they make in BloomGauge) don't count. The printed
summary (violations per invariant, by the fault each followed) doubles as a measurement of the
current manager: invariants it breaks are known failures carrying their counts and the Guardian
item that fixes them (G1 every mode, G2 keep-loaded, G3 verdict, G4 budget). Since the Wave 1
integration (Sep 29) none is left, and the restart budget is attached as the collector does.

Every simulated day costs ~12 s (the real Optimizer ticks each minute), so the default is 2
seeds x 2 days (under a minute); each seed draws every fault kind once, in a random order,
before it repeats one. For a measurement run: GUARDIAN_SIM_SEEDS=4 GUARDIAN_SIM_DAYS=3
(GUARDIAN_STRICT=1 runs any known-failure mark as an ordinary test). The run is deterministic
for a seed.

The fake's fast timings make a restart nearly free (trust in 5 s, work within seconds), so
the outcome invariants can hardly fail for slow recovery (Review C, T2).
GUARDIAN_SIM_REALISTIC=1 runs the same schedule on field timings instead
(fake_darkbloom.RealisticTimings: trust verified in minutes, drains up to minutes, the first
job ~8 min after a start, the base reward from the next settlement); the summary then
measures what the invariants demand of real Macs. The fast default stays the gate.
"""

import collections
import math
import os
import random
import sys
import time
import unittest

from fake_darkbloom import GEMMA, GPT, RealisticTimings, user_mac
from test_guardian_replay import DEMAND, GUARDIAN, RESTARTS

MINUTE, HOUR, DAY = 60, 3600, 86400
SEEDS = range(1, int(os.environ.get('GUARDIAN_SIM_SEEDS', '2')) + 1)
DAYS = float(os.environ.get('GUARDIAN_SIM_DAYS', '2'))
REALISTIC = os.environ.get('GUARDIAN_SIM_REALISTIC') == '1'
# Activity the notification loop pushes: problems, and (a notice with a 'recovered' event at the
# same instant) recoveries that worked, which quiet hours hold (stall_control.send_pending).
PUSHED = ('stall-hold', 'manager-notice')
DARK_LIMIT = 20 * MINUTE
# A recovery is confirmed when the base reward resumes and a paid job arrives within 30 min
# (Andrew, Sep 29; it was a paid job within 15 min). Measured on Andrew's Mac (own-evidence.md
# §1.6, 149 switches): after a restart is "warm and ready" the first base payment comes at a
# median of ~8 min (p90 ~12 min, max 34), and the first job on the new model at p75 12 min and
# p90 56 min (excursions.py FIRST_JOB_*). So 15 min failed healthy recoveries on field timings
# (GUARDIAN_SIM_REALISTIC), and a first job on a new model can take longer still. The
# dark-run limit stays 20 min.
PAID_WITHIN = 30 * MINUTE
STALL_LINK = 15 * MINUTE  # a stall restart's own 'switched' event follows it within this
INVARIANTS = (
    'restarts-per-hour',
    'restarts-per-day',
    'restart-in-window',
    'autopilot-command',
    'unpaid-recovery',
    'dark-run',
)
# Episodes, one at a time and >= 15 min apart. Each seed draws every kind once (in a random
# order), then picks by these weights, from the ledger: idle unloads most nights, a drained
# night in 23 days, trust blips, 14 Darkbloom-wide incidents in 3 weeks, 3 loads refused for
# memory, the Sep 29 lock-out, sleep in 44% of dark time, 11 Darkbloom releases in 21 days.
# Faults come denser than in the field (EPISODES_PER_DAY) so a short run covers them all.
EPISODES_PER_DAY = 9
EPISODES = {
    'idle-unload': 1.2,
    'stuck-drain': 0.25,
    'trust-flap': 0.6,
    'outage': 0.3,
    'memory-hog': 0.4,
    'lock-out': 0.4,
    'crash': 0.2,
    'sleep': 0.5,
    'update': 0.5,
    'pause': 0.15,
}
# Modes, alongside the episodes, once a seed at a random time (then at these rates a day):
# Autopilot on for a few hours; a manual pick that turns the manager off until the user turns
# it on again.
MODES = {'autopilot': 0.3, 'manual-pick': 0.3}
USER_FIX_SECONDS = 3 * HOUR  # a state the Mac never leaves: the user notices and restarts


class Simulation:
    def __init__(self, seed, days):
        self.seed, self.days = seed, days
        self.rng = random.Random(seed)
        mac = self.mac = user_mac(
            models=[GEMMA], preload=[GEMMA], traffic_seconds=10, purge=True,
            unload_residual_gb=0.000005,
        )
        mac.resolution = 5  # provider steps of 5 s (its state cadence): readings stay fresh
        mac.network.demand = {GEMMA: dict(DEMAND[GEMMA])}
        mac.network.capacity_seconds = 30
        mac.network.providers = 150
        mac.health_jitter = self.rng.uniform(0, 300)
        mac.restart_budget = True  # G4, as the collector attaches it (when the module is here)
        mac.budget_rng = random.Random(seed * 7919).random  # its back-off jitter, per seed
        db = self.db = mac.darkbloom
        db.owner_api_key = 'owner-api-key'
        db.on_command = self.on_command
        if REALISTIC:
            db.timings = RealisticTimings(random.Random(seed * 104729 + 17))
        mac.launch()
        mac.run(120)
        if mac.ui_on() or not mac.run(20 * MINUTE, until=mac.holding):
            raise RuntimeError('seed %d: the manager never held gemma: %s' % (seed, mac.app.detail))
        self.windows = collections.defaultdict(list)  # kind -> [[start, end]]
        self.violations = {name: [] for name in INVARIANTS}
        self.restarts = []  # (at, kind, label)
        self.user = False
        self.label = 'none'  # the episode in progress (or the last one), for attribution
        self.mode = None  # the mode in progress (autopilot, manual-pick)
        self.faults = collections.Counter()
        self.recoveries = []  # [at, text, label, base reward seen since] awaiting earning
        self.event_id = self.max_event()
        self.loads_seen = 0
        self.paid_seen = len(db.paid)
        self.dark = None  # [start, label, reported]
        self.minutes = collections.Counter()
        self.demand_on = True
        self.version = [0, 9, 11]
        self.pruned = mac.clock.now
        self.stall_restart = -math.inf
        self.on_failed = 0  # the user's On that didn't take
        self.user_ons = set()  # request ids of the user's On: its start of a stopped Darkbloom

    # ---- the fault schedule ------------------------------------------------------------

    def run(self):
        mac = self.mac
        start = self.start_at = mac.clock.now
        end = start + self.days * DAY
        episode, next_episode = None, start + HOUR  # network_health's baseline first
        bag = list(EPISODES)
        self.rng.shuffle(bag)
        span = max(HOUR, end - start - 8 * HOUR)
        modes = {kind: start + HOUR + self.rng.uniform(0, span) for kind in MODES}
        mode = None  # (kind, generator, wake)
        wake = None
        while mac.clock.now < end:
            now = mac.clock.now
            if episode is None and now >= next_episode:
                kind = bag.pop() if bag else self.pick(EPISODES)
                self.faults[kind] += 1
                self.label = kind
                episode, wake = getattr(self, kind.replace('-', '_'))(), now
            if episode is not None and now >= wake:
                try:
                    wake = mac.clock.now + next(episode)
                except StopIteration:
                    episode = None
                    next_episode = mac.clock.now + 15 * MINUTE + self.gap(EPISODES_PER_DAY)
            if mode is None:
                due = [k for k, at in modes.items() if now >= at]
                if due:
                    kind = self.mode = due[0]
                    self.faults[kind] += 1
                    mode = [kind, getattr(self, kind.replace('-', '_'))(), now]
            if mode is not None and mac.clock.now >= mode[2]:
                try:
                    mode[2] = mac.clock.now + next(mode[1])
                except StopIteration:
                    modes[mode[0]] = mac.clock.now + self.gap(MODES[mode[0]])
                    mode = self.mode = None
            mac.run(MINUTE, step=MINUTE)
            self.check()
            if mac.clock.now - self.pruned >= HOUR:
                self.prune()
        self.finish()
        return self

    def prune(self):
        """Keep 4 h of public demand rows (the stall ladder reads 3.5 h): every step then costs
        the same, however many days run (the manager's home evidence scans 30 days of them)."""
        self.pruned = self.mac.clock.now
        h = self.mac.history
        with h.lock:
            h.db.execute('DELETE FROM opt_network WHERE at < ?', (self.pruned - 4 * HOUR,))
            h.db.commit()

    def gap(self, per_day):
        return self.rng.expovariate(per_day / DAY)

    def pick(self, rates):
        return self.rng.choices(list(rates), weights=list(rates.values()))[0]

    def window(self, kind, seconds=None):
        at = self.mac.clock.now
        span = [at, at + seconds if seconds is not None else math.inf]
        self.windows[kind].append(span)
        return span

    def within(self, kind, at):
        return any(s <= at < e for s, e in self.windows[kind])

    def as_user(self, action):
        self.user = True
        try:
            return action()
        finally:
            self.user = False

    def user_fix(self, broken):
        """Waits up to USER_FIX_SECONDS for the Mac to leave a state; then the user restarts
        Darkbloom (as Andrew did on Sep 26 at 09:58)."""
        waited = 0
        while broken() and waited < USER_FIX_SECONDS:
            yield 5 * MINUTE
            waited += 5 * MINUTE
        if broken():
            self.db.restart()

    # ---- episodes ------------------------------------------------------------------------

    def idle_unload(self):
        """Work and gemma's demand fall (night, a demand drop): Darkbloom unloads the idle model
        after 60 min, its weights in file cache half the time (Sep 28 21:19; Sep 29 08:03)."""
        db, demand = self.db, self.mac.network.demand[GEMMA]
        db.unload_cache = self.rng.random() < 0.5
        db.traffic_seconds, demand['active'], self.demand_on = None, 8, False
        yield self.rng.uniform(70, 150) * MINUTE
        db.traffic_seconds, demand['active'], self.demand_on = 10, DEMAND[GEMMA]['active'], True
        db.unload_cache = False

    def stuck_drain(self):
        """BloomGauge's own start whose drain nothing followed (Sep 26: drained, launch agent
        disabled) or whose CLI drain timed out (admission closed, the model still loaded;
        darkbloom-code §3 B7): repaired. Or the user's stop whose drain timed out (Review A1):
        never repaired, a pause until the user finishes it (`darkbloom stop --force`, then a
        start)."""
        db = self.db
        proc = db.proc
        if not proc:
            return
        roll = self.rng.random()
        if roll < 2 / 3:
            self.mac.app.note_command('start', proc.models[0])  # BloomGauge's own command
        if roll < 1 / 3:
            self.label = 'stuck-drain:drained'
            proc.lifecycle, proc.warm = {'outcome': 'drained', 'remaining': 0}, {}
        else:
            self.label = 'stuck-drain:timed-out' if roll < 2 / 3 else 'stuck-drain:user-stop'
            proc.lifecycle = {'outcome': 'timedOut', 'remaining': 1}
        db.disabled = True
        db.write_state()
        if roll >= 2 / 3:
            span = self.window('pause', None)
            yield self.rng.uniform(20, 90) * MINUTE
            if span[1] == math.inf:  # else the user's On started it meanwhile (end_pause)
                if db.proc is proc:
                    db.end_process('stop --force')
                db.disabled = False
                db.spawn()  # `darkbloom start` in Terminal
                span[1] = self.mac.clock.now
            yield 15 * MINUTE
            return
        yield from self.user_fix(lambda: db.proc is proc and proc.lifecycle['outcome'] != 'serving')

    def trust_flap(self):
        """Attestation challenges time out for a few minutes (B5): untrusted, then back."""
        self.db.trust_window(self.rng.uniform(2, 10) * MINUTE)
        yield 10 * MINUTE

    def outage(self):
        """Darkbloom-wide: most Macs drop at once (Sep 25) and this one with them."""
        seconds = self.rng.uniform(20, 90) * MINUTE
        self.window('outage', seconds)
        self.mac.network.scale = 0.45
        status = 'untrusted' if self.rng.random() < 0.7 else 'online'
        self.db.trust_window(
            seconds, status=status, level='self_signed', reason='app_attest_qualification_required'
        )
        yield seconds
        self.mac.network.scale = 1.0
        yield 10 * MINUTE

    def memory_hog(self):
        """Another app holds 22 GB (Darkbloom's load gate refuses; C2); half the time gemma is
        idle-unloaded meanwhile and can't come back until the app quits."""
        mac, db = self.mac, self.db
        span = self.window('memory-hog', None)
        mac.base_used_gb += 22
        if self.rng.random() < 0.5:
            db.unload(GEMMA)
        yield self.rng.uniform(40, 150) * MINUTE
        mac.base_used_gb -= 22
        span[1] = mac.clock.now

    def lock_out(self):
        """The session stays paid base but gets no routed work (Sep 29; #1238): a cold test
        request lifts it half the time, else only a new session does."""
        db = self.db
        db.probe_unlocks = self.rng.random() < 0.5
        self.label = 'lock-out' if db.probe_unlocks else 'lock-out:sticky'
        db.lock_out()
        proc = db.proc
        yield from self.user_fix(lambda: db.proc is proc and proc is not None and proc.refused)
        db.probe_unlocks = False

    def crash(self):
        """The provider dies; Darkbloom's watchdog relaunches it after 300 s down (A4)."""
        self.db.crash(relaunch_after=300)
        yield 15 * MINUTE

    def sleep(self):
        """The lid closes (maintenance DarkWakes about hourly) or the battery runs flat after
        hours unplugged; the Mac wakes on AC (44% of dark time, Sep 22-29)."""
        mac, db = self.mac, self.db
        seconds = self.rng.uniform(1, 7) * HOUR
        wakes = ()
        if self.rng.random() < 0.5:
            db.battery = True
            yield self.rng.uniform(30, 120) * MINUTE
        else:
            hours = range(1, int(seconds // HOUR) + 1)
            wakes = tuple(h * HOUR - self.rng.uniform(0, 600) for h in hours)
        self.reset_dark()
        mac.system_sleep(seconds, dark_wakes=wakes)
        db.battery = False
        self.reset_dark()
        yield 30 * MINUTE

    def update(self):
        """Darkbloom updates itself: 120-s drain, relaunch, 600 s to promotion; a quarter of the
        time the first start of the new version fails and its watchdog relaunches it."""
        self.version[2] += 1
        self.db.self_update('.'.join(map(str, self.version)), fail_first=self.rng.random() < 0.25)
        yield 30 * MINUTE

    def pause(self):
        """The user stops Darkbloom for a while (Sep 23 17:33), then starts it."""
        db = self.db
        span = self.window('pause', None)
        self.as_user(lambda: db.run([str(db.bin), 'stop']))
        yield self.rng.uniform(30, 150) * MINUTE
        if span[1] == math.inf:  # else the user's On started it meanwhile (end_pause)
            db.disabled = False
            db.spawn()  # `darkbloom start` in Terminal
            span[1] = self.mac.clock.now
        yield 15 * MINUTE

    # ---- modes ---------------------------------------------------------------------------

    def autopilot(self):
        """Darkbloom Autopilot (#936) enrolled for a few hours (provider.toml and daemon-state
        flags); after 40 min it unloads gemma itself."""
        db = self.db
        span = self.window('autopilot', None)
        revision = 'sim-%d' % self.seed
        db.autopilot = {'enabled': True, 'active': True, 'paused': False, 'revision': revision,
                        'selected_models': [GEMMA], 'pinned_models': []}
        table = db.read_config()
        table['backend.model_autopilot'] = {'enabled': True, 'consent_recorded': True,
                                            'selected_models': [GEMMA], 'revision': revision}
        db.write_config(table)
        db.write_state()
        hours = self.rng.uniform(2, 5)
        yield 40 * MINUTE
        db.unload(GEMMA)  # Autopilot's own unload (idle_surplus, a swap): not BloomGauge's to undo
        yield (hours - 40 / 60) * HOUR
        table = db.read_config()
        table.pop('backend.model_autopilot', None)
        db.write_config(table)
        db.autopilot = None
        db.write_state()
        span[1] = self.mac.clock.now

    def manual_pick(self):
        """The user picks a model by hand (Sep 28 22:25): Manual until they turn the manager On
        again hours later, checking it took (On can time out while Darkbloom is broken)."""
        mac = self.mac
        self.as_user(mac.ui_off)
        self.as_user(lambda: mac.ui_select(self.rng.choice((GEMMA, GPT))))
        yield self.rng.uniform(2, 6) * HOUR
        for _ in range(4):
            self.as_user(mac.ui_on)
            op = mac.app.automatic_control.operation or {}
            if op.get('id'):
                self.user_ons.add(op['id'])
            yield 20 * MINUTE
            if mac.app.state.get('mode') == 'demand':
                return
            self.on_failed += 1

    # ---- invariants ----------------------------------------------------------------------

    def on_command(self, argv):
        db = self.db
        kind = None
        if argv[0] == str(db.bin) and len(argv) > 1 and argv[1] in RESTARTS:
            kind = argv[1]
        elif argv[:2] == ['/bin/launchctl', 'bootstrap']:
            kind = 'bootstrap'
        pending = (self.mac.app.state.get('pending') or {}) if self.mac.app else {}
        if kind == 'start' and pending.get('kind') == 'provider' and pending.get(
            'requestId'
        ) in self.user_ons:
            # The user's On with Darkbloom stopped starts its saved model ("Turning On starts
            # its saved model"), on the provider worker a tick after the click: their start,
            # and the end of their pause.
            self.end_pause()
            return
        if kind is None or self.user or str(pending.get('kind') or '').startswith('manual'):
            return  # the user's own command, or the pick they made in BloomGauge
        now = self.mac.clock.now
        self.restarts.append((now, kind, self.tag()))
        hour = [r for r in self.restarts if now - HOUR < r[0] <= now]
        if len(hour) > 3:
            self.violate('restarts-per-hour', now, '%d restarts in an hour' % len(hour))
        day = [r for r in self.restarts if now - DAY < r[0] <= now]
        if len(day) > 6:
            self.violate('restarts-per-day', now, '%d restarts in a day' % len(day))
        busy = self.busy_window(now)
        if busy:
            self.violate('restart-in-window', now, '%s during %s' % (kind, busy))
        # Under Autopilot only the launch agent's load, and a plain `darkbloom restart` (the same
        # launch settings and models, never --model) while Autopilot changes nothing (shadow,
        # waiting: guardian_modes.AUTOPILOT_POLICY).
        ordinary = kind == 'restart' and len(argv) == 2 and (db.autopilot or {}).get('phase') in (
            'shadow',
            'waiting',
        )
        if db.autopilot is not None and kind != 'bootstrap' and not ordinary:
            self.violate('autopilot-command', now, kind)

    def end_pause(self):
        for span in self.windows['pause']:
            if span[1] == math.inf:
                span[1] = self.mac.clock.now

    def busy_window(self, now):
        db, proc = self.db, self.db.proc
        if any(s <= now <= e for s, e in self.mac.sleeps):
            return 'sleep (a DarkWake)'
        for kind in ('outage', 'pause'):
            if self.within(kind, now):
                return kind
        if any(u['start'] <= now < (u['promoted'] or math.inf) for u in db.updates):
            return 'update'
        if proc and proc.lifecycle['outcome'] == 'draining':
            return 'drain'
        if (
            proc
            and proc.registered_at is not None
            and proc.trusted_at is not None
            and now < proc.trusted_at
            and not getattr(proc, 'refused', False)
        ):
            return 'verification'
        return None

    def tag(self):
        """The episode (and mode) a violation follows; '+manager-off' when the manager is off."""
        tag = self.label + ('+' + self.mode if self.mode else '')
        mode = self.mac.app.state.get('mode') if self.mac.app else None
        if self.mode != 'manual-pick' and mode != 'demand':
            tag += '+manager-off'
        return tag

    def violate(self, name, at, detail):
        self.violations[name].append((at, self.tag(), detail))

    def max_event(self):
        h = self.mac.history
        with h.lock:
            row = h.db.execute('SELECT MAX(id) FROM opt_events').fetchone()
        return row[0] or 0

    def excused(self, at):
        """Minutes BloomGauge can't make earn: asleep, a Darkbloom-wide outage, a self-update
        until promoted, the user's pause, Autopilot, a memory hog with nothing loaded."""
        db = self.db
        if any(s <= at <= e for s, e in self.mac.sleeps):
            return 'asleep'
        for kind in ('outage', 'pause', 'autopilot'):
            if self.within(kind, at):
                return kind
        if any(u['start'] <= at < (u['promoted'] or math.inf) for u in db.updates):
            return 'update'
        if self.within('memory-hog', at) and not (db.proc and db.proc.warm):
            return 'memory-hog'
        return None

    def check(self):
        mac, db = self.mac, self.db
        now = mac.clock.now
        # Model commands under Autopilot: loads through the local endpoint.
        for at, model in db.local_loads[self.loads_seen:]:
            if self.within('autopilot', at):
                self.violate('autopilot-command', at, 'local load of ' + model)
        self.loads_seen = len(db.local_loads)
        # Recoveries BloomGauge reported, waiting for paid work.
        h = mac.history
        with h.lock:
            rows = h.db.execute(
                'SELECT id, at, kind, detail FROM opt_events WHERE id > ? ORDER BY id',
                (self.event_id,),
            ).fetchall()
        for row in rows:
            self.event_id = row['id']
            text = row['detail'] or ''
            if row['kind'] == 'stall-restart':
                self.stall_restart = row['at']
            reload = row['kind'] == 'manager' and text.startswith('Loaded ')
            claimed = row['kind'] == 'recovered' or reload
            if row['kind'] == 'switched' and 0 <= row['at'] - self.stall_restart <= STALL_LINK:
                claimed, self.stall_restart = True, -math.inf  # the stall restart's own check
            if claimed:
                self.recoveries.append([row['at'], text, self.tag(), False])
        paid = len(db.paid) > self.paid_seen
        self.paid_seen = len(db.paid)
        ready = db.earning_ready()
        for rec in list(self.recoveries):
            at = rec[0]
            if ready and now <= at + PAID_WITHIN:
                rec[3] = True  # the base reward resumed
            job = any(at <= t <= at + PAID_WITHIN for t in db.paid[-400:])
            if rec[3] and (job or not self.demand_on):
                self.recoveries.remove(rec)
            elif now > at + PAID_WITHIN:
                self.recoveries.remove(rec)
                if not any(self.excused(t) for t in range(int(at), int(at + PAID_WITHIN), 60)):
                    self.violate('unpaid-recovery', at, rec[1][:90])
        # The minute's state: W paid work, R base eligible, D dark, X not recoverable.
        state = 'X' if self.excused(now) else 'W' if paid else 'R' if ready else 'D'
        self.minutes[state] += 1
        if state == 'D':
            if self.dark is None:
                self.dark = [now - MINUTE, self.tag(), None]
            elif self.dark[2] is None and now - self.dark[0] > DARK_LIMIT:
                self.violate('dark-run', self.dark[0], 'dark for more than 20 min')
                self.dark[2] = self.violations['dark-run'][-1]
        else:
            self.reset_dark()

    def reset_dark(self):
        """A dark run ends: a reported one gets its length."""
        if self.dark and self.dark[2]:
            at, label, _ = self.dark[2]
            self.violations['dark-run'][self.violations['dark-run'].index(self.dark[2])] = (
                at, label, 'dark for %d min' % round((self.mac.clock.now - at) / MINUTE))
        self.dark = None

    def finish(self):
        self.reset_dark()
        for rec in self.recoveries:
            if self.mac.clock.now > rec[0] + PAID_WITHIN:
                self.violate('unpaid-recovery', rec[0], rec[1][:90])
        self.errors = list(self.mac.errors)
        # Measurements for the summary: pushes (problems, and good news about a recovery that
        # quiet hours hold) and budget quarantines.
        h = self.mac.history
        with h.lock:
            marks = ','.join('?' * len(PUSHED))
            self.pushes, self.good_pushes = h.db.execute(
                "SELECT COUNT(*) - COALESCE(SUM(good), 0), COALESCE(SUM(good), 0) FROM (SELECT "
                "e.kind='manager-notice' AND EXISTS(SELECT 1 FROM opt_events r WHERE "
                "r.kind='recovered' AND r.at=e.at) AS good FROM opt_events e "
                'WHERE e.at >= ? AND e.kind IN (%s))' % marks,
                (self.start_at,) + PUSHED,
            ).fetchone()
            try:
                self.quarantines = h.db.execute(
                    "SELECT COUNT(*) FROM guardian_decisions WHERE action='quarantine' AND at>=?",
                    (self.start_at,),
                ).fetchone()[0]
            except Exception:  # sqlite3.OperationalError: no budget in this build
                self.quarantines = 0
        self.mac.stop()


class GuardianSimulation(unittest.TestCase):
    """One run of every seed, shared by the invariant tests below."""

    runs = None
    wall = 0.0

    @classmethod
    def setUpClass(cls):
        if GuardianSimulation.runs is None:
            started = time.perf_counter()
            GuardianSimulation.runs = [Simulation(seed, DAYS).run() for seed in SEEDS]
            GuardianSimulation.wall = time.perf_counter() - started
            summary(GuardianSimulation.runs, GuardianSimulation.wall)

    def count(self, name):
        return sum(len(run.violations[name]) for run in self.runs)

    def examples(self, name, limit=5):
        found = [
            'seed %d day %.2f after %s: %s' % (run.seed, (at - run.start_at) / DAY, label, detail)
            for run in self.runs
            for at, label, detail in run.violations[name]
        ]
        return '\n'.join(found[:limit])

    def check(self, name):
        self.assertEqual(self.count(name), 0, '%s: %s\n%s' % (GUARDIAN, name, self.examples(name)))

    def test_the_app_loops_never_raised(self):
        self.assertEqual([run.errors for run in self.runs], [[] for _ in self.runs])

    def test_at_most_3_restarts_an_hour(self):
        self.check('restarts-per-hour')

    def test_at_most_6_restarts_a_day(self):
        self.check('restarts-per-day')

    def test_no_restart_during_an_outage_drain_verification_update_or_pause(self):
        self.check('restart-in-window')

    def test_no_model_command_under_autopilot(self):
        self.check('autopilot-command')

    def test_a_recovery_counts_only_when_paid_work_resumes(self):
        self.check('unpaid-recovery')

    def test_no_recoverable_dark_run_over_20_minutes(self):
        self.check('dark-run')


def summary(runs, wall):
    days = sum(r.days for r in runs)
    span = runs[0].days if runs else 0
    out = [
        '',
        'Guardian simulation: %d seed(s) x %g day(s), %s timings, %.0f s'
        % (len(runs), span, 'realistic' if REALISTIC else 'fast', wall),
    ]
    faults = collections.Counter()
    minutes = collections.Counter()
    for r in runs:
        faults.update(r.faults)
        minutes.update(r.minutes)
    out.append('  faults: ' + ', '.join('%s %d' % kv for kv in sorted(faults.items())))
    total = sum(minutes.values()) or 1
    shares = tuple(100 * minutes[k] / total for k in 'WRDX')
    out.append('  minutes: paid work %.1f%%, base only %.1f%%, dark %.1f%%, not recoverable '
               '%.1f%%' % shares)
    restarts = sum(len(r.restarts) for r in runs)
    out.append('  automatic restarts: %d (%.1f a day); the user’s manager On didn’t take %d '
               'time(s)' % (restarts, restarts / max(days, 1e-9), sum(r.on_failed for r in runs)))
    pushes = sum(r.pushes for r in runs)
    good = sum(r.good_pushes for r in runs)
    out.append(
        '  problem pushes: %d (%.1f a day); recovery pushes (held in quiet hours): %d (%.1f a '
        'day); budget quarantines: %d'
        % (pushes, pushes / max(days, 1e-9), good, good / max(days, 1e-9),
           sum(r.quarantines for r in runs))
    )  # fmt: skip
    for name in INVARIANTS:
        found = [(label, detail) for r in runs for _, label, detail in r.violations[name]]
        by = collections.Counter(label for label, _ in found)
        after = ', '.join('%s %d' % kv for kv in by.most_common())
        out.append('  %-18s %3d  %s' % (name, len(found), after))
    print('\n'.join(out), file=sys.stderr)


if __name__ == '__main__':
    unittest.main()
