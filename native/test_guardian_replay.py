"""Guardian G6: every real incident replayed against the manager (test only, private).

Each journey rebuilds one incident from Andrew's Mac (reliability research, Sep 29:
own-evidence.md §1.4 and §1.7) or from Darkbloom's failure inventory (darkbloom-code.md §3) on
the fake Darkbloom (fake_darkbloom.py): BloomGauge's Optimizer, manager, watchdog and stall
ladder run unchanged against a temporary HOME on a virtual clock, next to gemma's public demand,
a real network_health watch and the restart budget (G4, attached as the collector attaches it).
Each test asserts what the Guardian must do. Where the code does something else, the test is a
known failure that names the Guardian item fixing it (Wave 1 integration, Sep 29: none left;
Sep 30, with B21 and B23: none left, every replay passes):

  G1  keep-running (restore, keep-warm, stall ladder) in every mode, not only Manager On
  G2  keep the model loaded, or reload it within about a minute of an idle unload
  G3  health from Darkbloom's own verdict (base reward, admission), walking the earning chain
  G4  one restart budget: never during an outage, a drain, verification, an update or a pause
  H1  BK Main's session stall trigger (a073927)   H2  loading an unloaded launch agent (e539cea)

The review fix pass (Sep 29, guardian/fix-control) adds a journey per control-path finding:
A1 a stop whose drain timed out is never undone (StuckStopReplay), A2 a start BloomGauge owes
survives a hold (OwedStartReplay), A3 a failed idle reload escalates (FailedReloadReplay), A4 a
restart keeps a model list saved but not applied (SavedListReplay), A5 another Mac's earnings
aren't this Mac's (SharedAccountReplay). Each fails on the code before the fix.

Sep 30 (the Sep 29-30 night on Andrew's Mac): MemoryRefusedReloadReplay, a reload Darkbloom
refuses for memory after an idle unload, is purged and restored at once (B21, BK Main). It
fails on the code before B21.

Sep 30 00:02-06:05 (LOCKOUT-2026-09-30.md): EligibilityLossNightReplay, a session Darkbloom's
coordinator lost after Darkbloom's own service restart (verdict not_eligible all night) gets
one budgeted restart once the verdict and a failed test request or busy peers say so (B23, BK
Main). It failed on the code before B23 (three known failures, now plain tests). G3's verdict
comes from fake_verdict (the fake has no credits rows). UpdateWaveNightReplay is the same night
as it began, Darkbloom's own update to 0.9.12 with many Macs down in the public capacity feed:
one notice naming the update instead of B23's restart (B30); a lone stall still restarts.

A known failure must fail on its Guardian assertion (messages start with GUARDIAN); any other
error makes it an unexpected success, so a broken replay can't hide behind the decorator.
GUARDIAN_STRICT=1 runs known failures as ordinary tests, to read their timelines.
This harness is the gate for every manager change: run it with the fake and matrix tests.
"""

import functools
import json
import math
import os
import re
import subprocess
import sys
import unittest
import urllib.error
from types import SimpleNamespace
from unittest import mock

import manager
import optimizer
from fake_darkbloom import GEMMA, GPT, QWEN, parse_toml, user_mac
from stall_recovery import SESSION_RESTART_SILENCE_SECONDS, SESSION_SILENCE_SECONDS

MINUTE = 60
HOLD_SECONDS = 20 * MINUTE
DEADLINE = 20 * MINUTE  # no recoverable dark run longer than this (PLAN G6)
RESTARTS = ('start', 'stop', 'restart', 'switch')
PURGE = ['/usr/bin/sudo', '-n', '/usr/sbin/purge']
GUARDIAN = 'GUARDIAN'
# The status line while Darkbloom updates itself (guardian_budget.UPDATING_TEXT; B19).
UPDATING = 'Darkbloom is updating itself; BloomGauge waits until it’s done.'
# Gemma's public demand on Sep 29 07:00 (~103-109 active) against ~150 warm Macs: the stall
# ladder's restart gate (0.33 requests per warm provider) holds, as it did that morning.
DEMAND = {
    GEMMA: {'active': 105, 'queued': 5, 'warm': 150},
    GPT: {'active': 40, 'queued': 2, 'warm': 80},
    QWEN: {'active': 20, 'queued': 1, 'warm': 60},
}


def known(item, reason):
    """A replay today's code fails, until Guardian `item` lands. It must fail on a GUARDIAN
    assertion; any other error is reported and turned into an unexpected success."""

    def wrap(test):
        if os.environ.get('GUARDIAN_STRICT') == '1':
            return test

        @functools.wraps(test)
        def run(self):
            try:
                test(self)
            except AssertionError as error:
                if GUARDIAN in str(error):
                    raise
                note = '%s: failed before its Guardian check: %r' % (test.__name__, error)
                print('\n' + note, file=sys.stderr)
            except Exception as error:
                note = '%s: error before its Guardian check: %r' % (test.__name__, error)
                print('\n' + note, file=sys.stderr)

        run.__doc__ = '%s\nKnown failure until %s: %s' % (test.__doc__ or '', item, reason)
        run.guardian = (item, reason)
        return unittest.expectedFailure(run)

    return wrap


def restarts(mac, start, end=math.inf):
    """BloomGauge's provider restarts in [start, end): `darkbloom start/stop/restart/switch` and
    `launchctl bootstrap`. Every command the fake records comes from BloomGauge; the replays
    make Darkbloom's and the user's own moves through the fake directly."""
    db = mac.darkbloom
    found = []
    for at, argv in db.commands:
        if not start <= at < end:
            continue
        if argv[0] == str(db.bin) and len(argv) > 1 and argv[1] in RESTARTS:
            found.append((at, argv[1]))
        elif argv[:2] == ['/bin/launchctl', 'bootstrap']:
            found.append((at, 'bootstrap'))
    return found


def reloads(mac, start, end=math.inf):
    """Local-endpoint requests that made Darkbloom load a cold model."""
    return [(at, m) for at, m in mac.darkbloom.local_loads if start <= at < end]


def purges(mac, start, end=math.inf):
    return [at for at, argv in mac.darkbloom.commands if start <= at < end and argv == PURGE]


def story(mac, since):
    """The replay's timeline for failure messages: commands, loads, probes and the activity log."""
    db = mac.darkbloom
    lines = [
        (at, 'command: ' + ' '.join(argv[1:3]))
        for at, argv in db.commands
        if at >= since
        and (argv[0] == str(db.bin) and argv[1] != 'models' or 'bootstrap' in argv or argv == PURGE)
    ]
    lines += [(at, 'local load: ' + m) for at, m in db.local_loads if at >= since]
    lines += [(at, 'refused: %s' % text) for at, _, text in db.refusals if at >= since]
    lines += [
        (at, 'test request (%s)' % ('served' if ok else 'refused'))
        for at, _, _, ok in db.probes
        if at >= since
    ]
    lines += [
        (at, '%s: %s' % (kind, (detail or '')[:150]))
        for at, kind, _, detail in mac.events()
        if at >= since
    ]
    return '\n'.join('  +%5.1f min  %s' % ((at - since) / MINUTE, t) for at, t in sorted(lines))


def why(mac, since, text):
    """A Guardian assertion's message: what went wrong, then the timeline since `since`."""
    return '%s: %s\n%s' % (GUARDIAN, text, story(mac, since))


# What Recommended reads in every replay (recommend.gather): Gemma, this Mac's model, pays well over
# the others. Since the home model went (1.66) the Manager runs Recommended, so a replay that leaves
# Gemma (your pick, a failed move) sees the Manager come back to it as before, after Recommended's
# 15-minute lead.
ESTIMATES = {
    GEMMA: {'usdPerHour': 0.5, 'low': 0.4, 'high': 0.6, 'tier': 'own', 'switchable': True},
    QWEN: {'usdPerHour': 0.1, 'low': 0.08, 'high': 0.12, 'tier': 'own', 'switchable': True},
    GPT: {'usdPerHour': 0.1, 'low': 0.08, 'high': 0.12, 'tier': 'own', 'switchable': True},
}


class Replay(unittest.TestCase):
    """Andrew's Mac (M5 Pro, 48 GB, gemma home, cache cleanup allowed) with steady work (6 jobs
    a minute), gemma's public demand and a Darkbloom-wide health watch."""

    maxDiff = None

    def setUp(self):
        super().setUp()
        patcher = mock.patch('recommend.gather', return_value=ESTIMATES)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mac(self, **spec):
        spec = {'models': [GEMMA], 'preload': [GEMMA], 'traffic_seconds': 10, 'purge': True, **spec}
        mac = user_mac(**spec)
        self.addCleanup(mac.stop)
        self.addCleanup(lambda: self.assertEqual(mac.errors, [], 'the app loops raised'))
        mac.network.demand = {m: dict(d) for m, d in DEMAND.items()}
        mac.network.providers = 200
        mac.health_jitter = 60
        mac.restart_budget = True  # G4, as the collector attaches it (when the module is here)
        mac.launch()
        mac.run(120)
        self.samples = []  # (at, earning ready, paid jobs so far)
        return mac

    def manager_on(self, mac):
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)
        self.watch(mac, 30 * MINUTE)  # 20 min of steady work: the ladder's baseline
        self.assertTrue(mac.holding(), mac.app.detail)

    def manual(self, mac, model):
        """The user's pick in the model controls with the manager off (Manual)."""
        self.assertIsNone(mac.ui_select(model))
        done = ('completed', 'unchanged', 'failed')
        mac.run(900, until=lambda: mac.app.state['manualResult']['status'] in done)
        self.assertIn(mac.app.state['manualResult']['status'], ('completed', 'unchanged'))
        self.assertEqual(mac.app.state['mode'], 'observe')
        self.watch(mac, 30 * MINUTE)
        self.assertTrue(mac.darkbloom.earning_ready())

    def watch(self, mac, seconds, until=None, each=None):
        """Run the app minute by minute, sampling Darkbloom's verdict after each minute."""
        end = mac.clock.now + seconds
        while mac.clock.now < end:
            mac.run(MINUTE)
            db = mac.darkbloom
            self.samples.append((mac.clock.now, db.earning_ready(), len(db.paid)))
            if each:
                each()
            if until and until():
                return True
        return bool(until and until())

    def earning_at(self, since):
        """When the Mac was earning-ready again after `since` (None: not yet)."""
        return next((at for at, ready, _ in self.samples if at > since and ready), None)

    def unloaded_at(self, mac, since):
        return next((at for at, _ in mac.darkbloom.unloads if at >= since), None)

    def shown(self, mac, since):
        """Every status line the app showed since `since`."""
        return [e[2][2] or '' for e in mac.log if e[1] == 'status' and e[0] >= since]

    def paid_at(self, mac, since):
        return next((at for at in mac.darkbloom.paid if at >= since), None)

    def dark_before(self, mac, since, limit, what):
        """Earning-ready again within `limit` s of `since` (`what` names the incident)."""
        back = self.earning_at(since)
        waited = (mac.clock.now - since) // MINUTE
        self.assertIsNotNone(back, '%s: still not earning after %d min\n%s' % (
            what, waited, story(mac, since)))
        self.assertLessEqual(back - since, limit, '%s: dark for %.0f min\n%s' % (
            what, (back - since) / MINUTE, story(mac, since)))
        return back


# ---- (a) Sep 25: an App Attest drop, fleet-wide (a coordinator restart) and as measured --


class NetworkOutageReplay(Replay):
    """A fleet-wide drop (a coordinator restart, a partial drop the public numbers show): a
    large share of the fleet goes "verification pending" at once (Slack, Sep 24-27: "~50% as
    many providers"; this Mac's trust until 11:13 on Sep 25, 85 min), modeled as 55% of Macs
    vanishing. Nothing on the Mac can fix that: a restart only costs ~2.6 base slots and burns
    the App Attest restart budget. network_health spots it (online Macs down >= 25%), the
    activity log says BloomGauge won't restart, and the stall ladder waits it out. The Sep 25
    drop as measured barely moved the public numbers: MeasuredAttestDropReplay."""

    OUTAGE = 85 * MINUTE
    TRUST = {'level': 'self_signed', 'reason': 'app_attest_qualification_required'}

    def baseline(self):
        mac = self.mac()
        self.manager_on(mac)
        self.watch(mac, 90 * MINUTE)  # network_health needs 30 min of readings
        self.assertIsNone(mac.app.network_health.outage(mac.clock.now))
        return mac

    def outage(self, mac, status):
        mac.network.scale = 0.45  # 55% of Macs drop at once
        return mac.darkbloom.trust_window(self.OUTAGE, status=status, **self.TRUST)

    def ride_out(self, mac, event):
        held, banner = [], []
        health = mac.app.network_health

        def minute():
            status = mac.app.stall.snapshot(mac.clock.now)
            if status.get('networkOutage'):
                held.append(status.get('reason'))
            banner.append(health.view(mac.clock.now)['status'])

        self.watch(mac, 4 * MINUTE)
        outage = health.outage(mac.clock.now)
        self.assertIsNotNone(outage, 'the outage was not detected')
        self.assertEqual(outage['scope'], 'network')
        self.watch(mac, event['end'] - mac.clock.now, each=minute)
        self.assertEqual(set(banner), {'outage'}, 'the outage banner did not hold')
        mac.network.scale = 1.0
        self.watch(mac, 30 * MINUTE)
        return held

    def test_the_outage_is_detected_and_the_stall_ladder_holds_its_restart(self):
        """The Mac stays online but unauthorized (self_signed, authorization none): no base,
        no work. The ladder may send its free test request; its restart waits."""
        mac = self.baseline()
        start = mac.clock.now
        event = self.outage(mac, 'online')
        held = self.ride_out(mac, event)
        logged = [d for _, kind, _, d in mac.events(('network-outage',))]
        self.assertTrue(logged and 'won’t restart the provider' in logged[0], logged)
        self.assertTrue(held and 'Not restarting: nothing to fix on this Mac' in held[0], held[:1])
        self.assertEqual(restarts(mac, start), [], why(mac, start, 'restarted during the outage'))
        self.dark_before(mac, event['end'], 5 * MINUTE, GUARDIAN + ': after the outage')

    def test_the_watchdog_waits_out_the_outage_too(self):
        """The Mac's trust shows 'untrusted' (the coordinator dropped it): locally it looks dark,
        so the readiness watchdog is tempted. It must wait like the ladder does."""
        mac = self.baseline()
        start = mac.clock.now
        event = self.outage(mac, 'untrusted')
        self.ride_out(mac, event)
        fought = restarts(mac, start, event['end'] + 10 * MINUTE)
        self.assertEqual(fought, [], why(mac, start, 'restarted during the outage'))
        reloaded = reloads(mac, start, event['end'])
        self.assertEqual(reloaded, [], why(mac, start, 'reloaded during the outage'))
        self.dark_before(mac, event['end'], 5 * MINUTE, GUARDIAN + ': after the outage')


class MeasuredAttestDropReplay(Replay):
    """Sep 25 as measured (Review C, T1): only some Macs' App Attest trust dropped, and the
    public numbers barely moved (network_health's own evidence: warm providers -2%, requests
    up). This Mac: trust self_signed, app_attest_qualification_required, for 85 min; the
    fleet's counts unchanged. network_health can't tell that from a problem on this Mac, so
    BloomGauge tries its usual repairs (a test request, a restart). What must hold: the
    restart budget bounds them, pushes don't pile up, and the Mac earns again once trust is
    back. Known gap, a follow-up for outage detection (not faked here): hold restarts while
    trust.authorization.reason is app_attest_qualification_required and Macs like this one
    show the same, as NetworkOutageReplay does for a drop the public numbers show."""

    OUTAGE = 85 * MINUTE
    AFTER = 30 * MINUTE
    TRUST = {'level': 'self_signed', 'reason': 'app_attest_qualification_required'}
    PUSHES = ('stall-hold', 'manager-notice')  # what the notification loop pushes (problems)
    MAX_PUSHES = 3

    def drop(self, mac, status):
        self.watch(mac, 90 * MINUTE)  # network_health needs 30 min of readings
        start = mac.clock.now
        event = mac.darkbloom.trust_window(self.OUTAGE, status=status, **self.TRUST)
        seen = []
        self.watch(
            mac,
            event['end'] - mac.clock.now,
            each=lambda: seen.append(mac.app.network_health.outage(mac.clock.now)),
        )
        self.watch(mac, self.AFTER)
        return start, event, [o for o in seen if o]

    def bounded(self, mac, start, event, detected):
        import guardian_budget as budget

        end = event['end'] + self.AFTER
        found = restarts(mac, start, end)
        hourly = max((sum(1 for r in found if t <= r[0] < t + 3600) for t, _ in found), default=0)
        # The budget: MAX_PER_HOUR in a rolling hour, plus one repair of a Mac that is down.
        self.assertLessEqual(hourly, budget.MAX_PER_HOUR + 1, why(mac, start, 'restart storm'))
        pushes = [e for e in mac.events(self.PUSHES) if start <= e[0] < end]
        self.assertLessEqual(
            len(pushes), self.MAX_PUSHES, why(mac, start, 'alert storm: %d pushes' % len(pushes))
        )
        self.dark_before(mac, event['end'], 10 * MINUTE, GUARDIAN + ': after the trust drop')
        # The detection gap, stated: if network_health learns this shape, tighten this replay
        # to expect no restart at all, like NetworkOutageReplay.
        self.assertEqual(detected, [], 'network_health now sees the measured Sep 25 shape')
        return found, pushes

    def test_manager_on_online_but_not_authorized(self):
        mac = self.mac()
        self.manager_on(mac)
        found, _ = self.bounded(mac, *self.drop(mac, 'online'))
        self.assertLessEqual(len(found), 1, story(mac, found[0][0] if found else 0))

    def test_manual_online_but_not_authorized(self):
        mac = self.mac()
        self.manual(mac, GEMMA)
        found, _ = self.bounded(mac, *self.drop(mac, 'online'))
        self.assertLessEqual(len(found), 1, story(mac, found[0][0] if found else 0))

    def test_manager_on_untrusted(self):
        """The watchdog sees an untrusted Mac as dark: two restores, each followed by a
        "two restores did not work" notice, 40 min apart (its back-off)."""
        mac = self.mac()
        self.manager_on(mac)
        found, pushes = self.bounded(mac, *self.drop(mac, 'untrusted'))
        self.assertLessEqual(len(found), 2, story(mac, found[0][0] if found else 0))


# ---- (b) Sep 26: a start that left Darkbloom drained -----------------------------------


def drain_timed_out(mac):
    """A CLI drain that timed out (darkbloom-code §3 B7): the old process keeps running with
    admission closed, its models still loaded, the watchdog and login item disabled."""
    proc = mac.darkbloom.proc
    proc.lifecycle = {'outcome': 'timedOut', 'remaining': 1}
    mac.darkbloom.disabled = True
    mac.darkbloom.write_state()


def timed_out_drains(db):
    """A CLI drain that runs to its 600-s deadline fails, and Darkbloom then keeps the old
    process running with admission closed (lifecycle timedOut) and its launch agent disabled
    (§3 B7); the fake's drain only raises, so the daemon-state says it here."""
    real = db.drain

    def drain(argv, kwargs, deadline, timeout):
        try:
            real(argv, kwargs, deadline, timeout)
        except subprocess.CalledProcessError:
            if db.proc:
                db.proc.lifecycle = {'outcome': 'timedOut', 'remaining': 1}
                db.write_state()
            raise

    db.drain = drain


def hung_request(mac):
    """A request that never finishes (an engine hang, E1): every CLI drain (`darkbloom stop`,
    `start`) runs to its 600-s deadline and fails; Darkbloom then keeps the old process running
    with admission closed (lifecycle timedOut) and its launch agent disabled (§3 B7). Returns
    the request ending, after which drains finish again."""
    db = mac.darkbloom
    db.drain_seconds = 5000
    timed_out_drains(db)

    def ends():
        db.drain_seconds = 4

    return ends


# A move the Manager makes on its own (Recommended's, since 1.66) asks again after this long
# (demand_optimizer confirmationMinutes) before its command goes out.
CONFIRM_MINUTES = 5
MIN_RUN_MINUTES = 30  # and no voluntary move within this long of the last switch (minRunMinutes)


def recommended(mac):
    """The model Recommended's target names now (state['manager']['recommended']), or None."""
    saved = ((mac.app.state.get('manager') or {}).get('recommended') or {}).get('target') or {}
    return saved.get('model')


def until_recommended(test, mac, model=GEMMA, limit=40 * 60):
    """Run until Recommended's target is `model`: On moves nothing at once since the home model
    went (1.66), so the Manager's move back to Gemma comes after Recommended's 15-minute lead.
    Its 5-minute confirmation (CONFIRM_MINUTES) then runs before the command."""
    test.assertTrue(mac.run(limit, until=lambda: recommended(mac) == model), mac.app.detail)


def long_request(mac, minutes):
    """One request already running that ends `minutes` from now (Oct 15: ~16 min): every drain
    that starts meanwhile waits for it, and one that outlasts its 600 s fails (timed_out_drains).
    Unlike hung_request it does end by itself, and the drains after that finish."""
    mac.darkbloom.proc.active_until = mac.clock.now + minutes * MINUTE
    timed_out_drains(mac.darkbloom)


class StartMoves:
    """The replays of a restart: the Manager's move went out as `darkbloom start --model`, which
    opened a new session (LockOutReplay: the coordinator refused it) or drained for ten minutes
    (OutlastedDrainReplay). Since 1.64 a Darkbloom 0.9.10+ moves by `darkbloom switch`, which
    opens no session and is repaired by repeating it (test_live_switch.py); your pick does the
    same since 1.65 (test_manual_live_switch.py). The start stays for older providers and when
    switching is off, which is what these replay."""

    def setUp(self):
        super().setUp()
        saved = optimizer.LIVE_SWITCH
        optimizer.LIVE_SWITCH = False
        self.addCleanup(setattr, optimizer, 'LIVE_SWITCH', saved)


class DrainedNightReplay(StartMoves, Replay):
    """Sep 26 01:07: a switch hit BloomGauge's start timeout during Darkbloom 0.9.9's drain; the
    provider was left drained (running, serving nothing, launch agent disabled) and stayed dark
    for 474 min until Andrew. Since 1.36.48 the start waits out the drain and a provider left
    drained is restarted. The replay kills the start right after its drain."""

    def killed_pick(self, mac, model=QWEN):
        start = mac.clock.now
        db = mac.darkbloom
        db.start_killed = 1
        self.assertIsNone(mac.ui_select(model))
        back = lambda: db.earning_ready() and mac.clock.now > start + 60
        self.watch(mac, 45 * MINUTE, until=back)
        self.assertEqual(db.start_killed, 0, 'the start was never killed')
        return start

    def test_the_manager_restarts_a_provider_left_drained_before_the_deadline(self):
        mac = self.mac()
        self.manager_on(mac)
        start = self.killed_pick(mac)
        self.dark_before(mac, start, DEADLINE, GUARDIAN + ': drained by a killed start')
        self.assertLessEqual(len(restarts(mac, start)), 3, story(mac, start))

    def test_in_manual_mode_too(self):
        mac = self.mac()
        self.manual(mac, GEMMA)
        start = self.killed_pick(mac)
        self.dark_before(mac, start, DEADLINE, GUARDIAN + ': drained by a killed start (manual)')

    def timed_out_pick(self, mac, what):
        """BloomGauge's own command (a pick) drained with a request that never finished: its
        start failed at the drain deadline, admission closed. Its own drain, so the watchdog
        repairs it (once the request is gone). Darkbloom says outright that the drain timed out,
        so the repair doesn't wait out the watchdog's 10-min window (Andrew, Sep 29; it did:
        +11 min). The fake's pick blocks the control loop for the whole drain, which the app
        reads as a wake, so readings settle for OBSERVE_SECONDS first (the app's own control
        loop keeps ticking during a command)."""
        import manager

        ends = hung_request(mac)
        self.assertIsNone(mac.ui_select(QWEN))
        mac.run(20 * MINUTE, until=lambda: mac.raw().get('lifecycle', {}).get('outcome') == 'timedOut')
        start = mac.clock.now
        self.assertEqual(mac.raw()['lifecycle']['outcome'], 'timedOut', story(mac, start - 900))
        ends()
        self.watch(mac, 45 * MINUTE, until=mac.darkbloom.earning_ready)
        failed = [d for at, _, _, d in mac.events(('failed',)) if at >= start]
        self.assertLessEqual(len(failed), 2, '%s: a failure loop: %d failed events, e.g. %r' % (
            GUARDIAN, len(failed), failed[:1]))
        repair = restarts(mac, start)
        self.assertTrue(repair, why(mac, start, 'never repaired'))
        self.assertLessEqual(
            repair[0][0] - start,
            manager.OBSERVE_SECONDS + 2 * MINUTE,
            why(mac, start, 'the repair waited out the window'),
        )
        self.dark_before(mac, start, DEADLINE, GUARDIAN + ': ' + what)

    def test_a_drain_that_timed_out_is_restarted(self):
        mac = self.mac()
        self.manager_on(mac)
        self.timed_out_pick(mac, 'drain timed out, admission closed')

    def test_a_drain_that_timed_out_in_manual_mode_too(self):
        """The realistic sim's slowest recovery (a 23-min dark run in Manual): the Guardian's
        watchdog repairs it at once too."""
        mac = self.mac()
        self.manual(mac, GEMMA)
        self.timed_out_pick(mac, 'drain timed out, admission closed (manual)')


class OutlastedDrainReplay(StartMoves, Replay):
    """Oct 15 (Andrew's Mac): Qwen was serving (picked with the Manager off) and Gemma was home.
    On sent the Manager home 30 s later, with one 16-minute request in flight. Darkbloom's
    10-minute drain gave up, so Qwen kept serving with admission closed. Gemma had never been
    started, yet it was held back an hour as a failed load (the Manager stayed on Qwen until
    7:03 PM), the status said "start command failed" and the provider "stopped", and counted the
    grace of a load for a Mac that was loading nothing."""

    REQUEST = 16  # minutes

    def on_into_a_long_request(self, minutes=REQUEST):
        mac = self.mac()
        self.manager_on(mac)  # Gemma is home
        self.assertIsNone(mac.ui_off())
        self.manual(mac, QWEN)
        self.assertIsNone(mac.ui_on())
        # Since 1.66 the move back to Gemma is Recommended's: after its lead, then its
        # confirmation. The request starts as the confirmation does and runs CONFIRM_MINUTES
        # longer, so the drain meets the same 16 minutes as on Oct 15 (when On went at once).
        until_recommended(self, mac)
        start = mac.clock.now + CONFIRM_MINUTES * MINUTE  # the move's command, as on Oct 15
        long_request(mac, minutes + CONFIRM_MINUTES)
        return mac, start

    def test_gemma_is_not_held_back_and_the_manager_goes_home_when_the_request_ends(self):
        mac, start = self.on_into_a_long_request()
        failed = lambda: [e for e in mac.events(('failed',)) if e[0] >= start]
        self.assertTrue(mac.run(15 * MINUTE, until=failed), why(mac, start, 'the drain held'))
        manager = mac.app.state['manager']
        self.assertNotIn('homeRetry', manager, why(mac, start, 'Gemma held back as a failed load'))
        self.assertNotIn(GEMMA, manager.get('blocked') or {}, why(mac, start, 'Gemma blocked'))
        home = lambda: (
            mac.raw().get('advertised_models') == [GEMMA] and mac.darkbloom.earning_ready()
        )
        self.assertTrue(
            self.watch(mac, 75 * MINUTE, until=home), why(mac, start, 'the Manager never went home')
        )
        # An hour's hold became the minutes the request still needed, plus a restore and a move.
        # Since 1.66 the move is Recommended's, with every voluntary check: it waits out the
        # minimum run after the restore (the restore is a switch) and its own confirmation.
        late = mac.clock.now - (start + self.REQUEST * MINUTE)
        self.assertLessEqual(
            late,
            (10 + MIN_RUN_MINUTES + CONFIRM_MINUTES) * MINUTE,
            why(mac, start, 'home %.0f min late' % (late / MINUTE)),
        )
        self.assertNotIn('homeRetry', mac.app.state['manager'])
        shown = '\n'.join(self.shown(mac, start))
        self.assertIn('so the switch to Gemma 4 26B never started', shown)
        for wrong in ('start command failed', 'provider stopped', 'retrying after a failed load'):
            self.assertNotIn(wrong, shown, why(mac, start, wrong))

    def test_the_restore_does_not_wait_out_a_grace_for_a_load_that_never_started(self):
        """The request ends 20 s after the drain gave up: the model that was serving is
        restarted then, not after the 3 minutes an unverified load gets to come up."""
        mac, start = self.on_into_a_long_request(minutes=11)
        failed = lambda: [e for e in mac.events(('failed',)) if e[0] >= start]
        self.assertTrue(mac.run(15 * MINUTE, until=failed), why(mac, start, 'the drain held'))
        gave_up = failed()[0][0]
        restored = lambda: [e for e in mac.events(('recovered',)) if e[0] >= gave_up]
        self.assertTrue(mac.run(10 * MINUTE, until=restored), why(mac, start, 'never restored'))
        # Qwen loads in ~100 s once the restart goes: well under the 180 s grace plus that.
        waited = restored()[0][0] - gave_up
        self.assertLess(waited, 3 * MINUTE + 60, why(mac, start, 'waited %.0f s' % waited))

    def test_no_request_is_cancelled_and_restarts_stay_within_the_budget(self):
        """The restore after the failed drain is the same graceful restart: Darkbloom finishes
        the request first, so nothing is forced and nothing loops."""
        mac, start = self.on_into_a_long_request()
        home = lambda: (
            mac.raw().get('advertised_models') == [GEMMA] and mac.darkbloom.earning_ready()
        )
        # 75 min: the move back waits out the minimum run after the restore (see above).
        self.assertTrue(self.watch(mac, 75 * MINUTE, until=home), why(mac, start, 'never home'))
        self.watch(mac, 20 * MINUTE)
        self.assertEqual([c for _, c in mac.darkbloom.commands if '--force' in c], [])
        self.assertLessEqual(len(restarts(mac, start)), 3, story(mac, start))
        self.assertTrue(home(), why(mac, start, 'left home again'))


# ---- (b2) Review A1: a stop whose drain timed out is never "repaired" --------------------


class StuckStopReplay(Replay):
    """Review A1 (blocker): since 0.9.8 `darkbloom stop` drains first, 600-s deadline. When a
    request never finishes, the drain times out and Darkbloom keeps running with admission
    closed and its launch agent disabled. It looks like the timed-out drain BloomGauge repairs,
    but it is a stop: BloomGauge's Stop, `darkbloom stop` in Terminal or Darkbloom's Pause.
    Before this fix Darkbloom was started again ~10 minutes later ("Watchdog restored ...").
    Only a drain BloomGauge's own command started is repaired; this one is left alone, said,
    and told once."""

    def left_alone(self, mac, since, words):
        db = mac.darkbloom
        self.watch(mac, 90 * MINUTE)
        self.assertEqual(restarts(mac, since), [], why(mac, since, 'the stop was undone'))
        self.assertEqual(reloads(mac, since), [], why(mac, since, 'reloaded after the stop'))
        self.assertTrue(db.running() and db.proc.lifecycle['outcome'] == 'timedOut')
        self.assertIn(words, mac.app.detail)
        self.assertIn('Stop Darkbloom in the model controls', mac.app.detail)
        told = [d for at, _, _, d in mac.events(('manager-notice',)) if at >= since]
        self.assertEqual(len(told), 1, told)

    def cli_stop(self, mac):
        db = mac.darkbloom
        with self.assertRaises(subprocess.CalledProcessError):  # "Drain did not complete"
            db.run([str(db.bin), 'stop'], timeout=None)

    def test_bloomgauge_s_stop_whose_drain_timed_out_stays_stopped(self):
        mac = self.mac()
        hung_request(mac)
        self.assertIsNone(mac.ui_provider('provider-stop'))  # the drain runs 610 s, then fails
        since = mac.clock.now
        self.assertEqual(mac.app.state['providerResult']['status'], 'failed')
        self.left_alone(mac, since, 'Your Stop didn’t finish')
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'stopped')
        [stop] = [e for e in mac.events(('user-stop',)) if e[0] >= since]
        self.assertIn('drain timed out', stop[3])

    def test_darkbloom_stop_in_terminal_in_manual_mode(self):
        mac = self.mac()
        hung_request(mac)
        self.cli_stop(mac)
        self.left_alone(mac, mac.clock.now, 'not a BloomGauge command')
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'stopped')

    def test_darkbloom_stop_in_terminal_with_the_manager_on(self):
        mac = self.mac()
        self.manager_on(mac)
        hung_request(mac)
        self.cli_stop(mac)
        self.left_alone(mac, mac.clock.now, 'not a BloomGauge command')
        self.assertEqual(mac.app.state['mode'], 'demand')  # the manager stays on, and waits

    def slow_exit(self, mac, seconds, exits=True):
        """`darkbloom stop` returns once its drain finished; the drained process writes its
        state once more and exits `seconds` later (never, with `exits` False)."""
        db = mac.darkbloom

        def stop_command(argv, kwargs):
            limit = kwargs.get('timeout')
            deadline = mac.clock.time() + limit if limit is not None else math.inf
            db.drain(argv, kwargs, deadline, 600)
            if exits:
                db.schedule(seconds, lambda: (db.write_state(), db.end_process('stopped')))
            return subprocess.CompletedProcess(argv, 0, stdout='', stderr='')

        db.stop_command = stop_command

    def no_notice_after_stop(self, mac):
        since = mac.clock.now
        self.assertIsNone(mac.ui_provider('provider-stop'))
        self.watch(mac, 10 * MINUTE)
        self.assertFalse(mac.darkbloom.running())
        self.assertEqual(mac.app.state['providerResult']['status'], 'completed')
        told = [d for at, _, _, d in mac.events(('manager-notice',)) if at >= since]
        self.assertEqual(told, [])
        self.assertNotIn('drain timed out', ' '.join(self.shown(mac, since)))
        undone = [r for r in restarts(mac, since) if r[1] != 'stop']
        self.assertEqual(undone, [], why(mac, since, 'the stop was undone'))

    def test_bloomgauge_s_stop_that_finished_is_never_told_as_stuck(self):
        """Oct 1: "Your Stop didn't finish" ~15 s after a Stop that worked. Darkbloom's last
        daemon-state (drained) reads as running for 15 s after the process exited."""
        self.no_notice_after_stop(self.mac())

    def test_bloomgauge_s_stop_whose_process_exits_20_s_later_is_not_stuck(self):
        # Three exits a second apart: the 15-s window lands on a control tick in two of them.
        for seconds in (20, 21, 22):
            with self.subTest(seconds=seconds):
                mac = self.mac()
                self.slow_exit(mac, seconds)
                self.no_notice_after_stop(mac)

    def test_with_the_manager_on_too(self):
        mac = self.mac()
        self.manager_on(mac)
        self.slow_exit(mac, 21)
        self.no_notice_after_stop(mac)

    def test_bloomgauge_s_stop_whose_process_stays_drained_is_told_after_the_grace(self):
        """The drain finished but Darkbloom never exited: running, closed, after the grace."""
        mac = self.mac()
        self.slow_exit(mac, None, exits=False)
        since = mac.clock.now
        self.assertIsNone(mac.ui_provider('provider-stop'))
        self.watch(mac, 20 * MINUTE)
        self.assertTrue(mac.darkbloom.running())
        told = [(at, d) for at, _, _, d in mac.events(('manager-notice',)) if at >= since]
        self.assertEqual(len(told), 1, told)
        self.assertIn('Your Stop didn’t finish', told[0][1])
        import manager

        self.assertGreaterEqual(told[0][0] - since, manager.STUCK_GRACE_SECONDS)
        undone = [r for r in restarts(mac, since) if r[1] != 'stop']
        self.assertEqual(undone, [], why(mac, since, 'the stop was undone'))

    def test_on_after_it_is_yours_to_have_repaired(self):
        """You turn the manager On with Darkbloom stuck like that: On asks for it to run."""
        mac = self.mac()
        ends = hung_request(mac)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        self.watch(mac, 15 * MINUTE)
        ends()
        since = mac.clock.now
        self.assertEqual(restarts(mac, since - 15 * MINUTE), [])
        self.assertIsNone(mac.ui_on())
        self.watch(mac, 30 * MINUTE, until=mac.darkbloom.earning_ready)
        self.assertEqual(len(restarts(mac, since)), 1, story(mac, since))
        self.dark_before(mac, since, DEADLINE, GUARDIAN + ': On after a stuck stop')


class PauseThenOnReplay(StartMoves, Replay):
    """The Guardian sim's seed search (Sep 30, seeds 9 and 10: "start during pause"). The user
    picks gpt-oss by hand (Manual), stops Darkbloom in Terminal, and hours later turns the
    manager On while it is still stopped. BloomGauge leaves the stop alone until then: no
    command at all. On is the user's own start ("Turning On starts its saved model"): one start
    of the saved model, then the manager's own move home."""

    def test_a_stop_in_manual_mode_lasts_until_the_user_turns_on(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        self.manual(mac, GPT)
        db = mac.darkbloom
        db.run([str(db.bin), 'stop'])  # the user, in Terminal
        since = mac.clock.now
        self.watch(mac, 120 * MINUTE)
        self.assertEqual(restarts(mac, since), [], why(mac, since, 'the stop was undone'))
        self.assertEqual(reloads(mac, since), [], why(mac, since, 'reloaded after the stop'))
        self.assertFalse(db.running())
        self.assertEqual(mac.control_view()['keepEarning']['scope'], 'stopped')
        self.assertIn('Turning On starts its saved model', mac.control_view()['automatic']['detail'])
        on = mac.clock.now
        self.assertIsNone(mac.ui_on())
        self.assertTrue(self.watch(mac, HOLD_SECONDS, until=mac.holding), story(mac, on))
        done = restarts(mac, on)
        self.assertEqual(done[0][1], 'start', story(mac, on))
        self.assertLessEqual(len(done), 2, story(mac, on))  # On's start, then the switch home


# ---- (b3) Review A2: a start BloomGauge owes survives a hold ------------------------------


class OwedStartReplay(Replay):
    """Review A2: BloomGauge's own command left Darkbloom stopped (it exited, and Darkbloom's
    watchdog was disarmed). BloomGauge starts it again within 20 minutes of its command, but a
    hold (the restart budget's back-off, a Darkbloom outage) used to outlast that window: the
    start was dropped and the status said "Restoring ..." for good. Now an outage doesn't hold
    a start (a stopped process can't reconnect when it ends), and a budget hold keeps the start
    owed until it passes, or until BloomGauge gives up (6 h) and says so."""

    def owed(self, mac, manager_on=True):
        if manager_on:
            self.manager_on(mac)
        mac.app.manager.commanded(GEMMA, mac.clock.now)  # BloomGauge's own start just ran
        mac.darkbloom.crash()  # and the provider exited (no relaunch: its watchdog disarmed)
        return mac.clock.now

    def test_a_back_off_longer_than_the_window_is_waited_out(self):
        for manager_on in (True, False):
            with self.subTest(manager_on=manager_on):
                mac = self.mac()
                budget = mac.app.guardian_budget
                since = self.owed(mac, manager_on)
                with budget.lock:
                    budget.state['backoff'] = {'count': 6, 'lastAt': since, 'retryAt': since + 1500}
                self.watch(mac, 60 * MINUTE, until=mac.darkbloom.earning_ready)
                again = restarts(mac, since)
                self.assertEqual(len(again), 1, why(mac, since, 'the owed start was dropped'))
                self.assertGreaterEqual(again[0][0], since + 1500)
                self.dark_before(mac, since, 1500 + 5 * MINUTE, GUARDIAN + ': owed start')

    def test_a_darkbloom_outage_does_not_hold_the_start(self):
        mac = self.mac()
        self.manager_on(mac)
        self.watch(mac, 60 * MINUTE)  # network_health's baseline
        mac.network.scale = 0.45
        self.watch(mac, 5 * MINUTE)
        self.assertIsNotNone(mac.app.network_health.outage(mac.clock.now))
        since = self.owed(mac, manager_on=False)
        self.watch(mac, 20 * MINUTE, until=mac.darkbloom.running)
        again = restarts(mac, since)
        self.assertEqual(len(again), 1, why(mac, since, 'held for the outage'))
        self.assertLessEqual(again[0][0] - since, 3 * MINUTE)

    def test_a_start_that_can_t_come_is_given_up_once_and_said(self):
        """The quarantine lifts only with an hour of health or your action; a stopped Mac can't
        be healthy, so after STOPPED_OWED_SECONDS BloomGauge stops waiting, tells you once, and
        the status stops saying it is restoring."""
        import guardian_budget as gb
        import manager

        mac = self.mac()
        budget = mac.app.guardian_budget
        since = self.owed(mac)
        with budget.lock:
            budget.state['quarantine'] = {'since': since, 'reason': gb.QUARANTINE_TEXT}
        mac.run(manager.STOPPED_OWED_SECONDS + 10 * MINUTE)
        self.assertEqual(restarts(mac, since), [])
        told = [d for at, _, _, d in mac.events(('manager-notice',)) if at >= since]
        gave_up = [d for d in told if 'BloomGauge stopped waiting' in d]
        self.assertEqual(len(gave_up), 1, told)
        self.assertIn('Start it in Control', mac.app.manager.dark_text)
        self.assertNotIn('Restoring', mac.app.detail)


# ---- (c2) Review A3: an idle reload that fails escalates ---------------------------------


def reloads_time_out(mac):
    """Darkbloom's local endpoint accepts a request for a cold model, then never answers (a
    wedged engine, C4): every idle reload times out. A restart loads the model (preload)."""
    db = mac.darkbloom
    real = db.local_completion
    tried = []  # (at, model) of the loads that timed out

    def completion(request, timeout):
        body = json.loads(request.data)
        if db.proc and body.get('model') not in db.proc.warm:
            tried.append((mac.clock.now, body.get('model')))
            mac.sleep(60)
            raise urllib.error.URLError('timed out')
        return real(request, timeout)

    db.local_completion = completion
    return tried


class FailedReloadReplay(Replay):
    """Review A3: a failed idle reload was stamped as the hour's reload and the session kept
    "resting": no watchdog, no restart, one more reload an hour, for hours (a never-served
    session and Manual included). Now it is dark: the watchdog's reload, then one budgeted
    restart."""

    def quiet_unload(self, mac, served=True):
        db = mac.darkbloom
        self.tried = reloads_time_out(mac)
        db.traffic_seconds = None
        mac.network.demand[GEMMA]['active'] = 5
        if not served:
            db.restart()  # a new session that never gets a job
            mac.run(120)
            self.assertEqual(db.proc.requests, 0)
        start = mac.clock.now
        self.watch(mac, 90 * MINUTE, until=lambda: self.unloaded_at(mac, start))
        unloaded = self.unloaded_at(mac, start)
        self.assertIsNotNone(unloaded, 'Darkbloom never unloaded gemma')
        return unloaded

    def escalates(self, mac, unloaded):
        db = mac.darkbloom
        self.watch(mac, 45 * MINUTE, until=lambda: bool(db.proc and db.proc.warm))
        again = restarts(mac, unloaded)
        self.assertEqual(len(again), 1, why(mac, unloaded, 'no restart after failed reloads'))
        self.assertLessEqual(again[0][0] - unloaded, 30 * MINUTE, why(mac, unloaded, 'late'))
        # The idle reload and the watchdog's own reload (and a warm-up check) timed out first.
        tried = [at for at, _ in self.tried if unloaded <= at < again[0][0]]
        self.assertGreaterEqual(len(tried), 2, why(mac, unloaded, 'reloads: %r' % tried))
        self.assertTrue(db.proc.warm, story(mac, unloaded))

    def test_manager_on(self):
        mac = self.mac()
        self.manager_on(mac)
        self.escalates(mac, self.quiet_unload(mac))

    def test_manual_mode(self):
        mac = self.mac()
        self.escalates(mac, self.quiet_unload(mac))

    def test_manual_mode_a_session_that_never_served(self):
        mac = self.mac()
        self.escalates(mac, self.quiet_unload(mac, served=False))


# ---- (c3) Review A4: a restart never replaces a model list you saved -------------------


class SavedListReplay(Replay):
    """Review A4: in Manual, provider.toml lists two models Darkbloom hasn't applied yet (you
    edited it, or a `darkbloom switch` wrote it and failed); Darkbloom and its launch agent
    still name one. Every BloomGauge restart sends `--model`, which rewrites that list: it used
    to send the one model, replacing yours. It now sends the list you saved (what Darkbloom's
    own next start would serve), never a single model over it."""

    def test_a_restart_keeps_the_saved_list(self):
        mac = self.mac(models=[GPT], preload=[GPT], memory_gb=128, chip='Apple M1 Ultra', caps=())
        mac.network.demand[GPT] = dict(DEMAND[GPT])
        db = mac.darkbloom
        table = db.read_config()
        table['backend']['enabled_models'] = [GPT, QWEN]  # saved, not applied yet
        db.write_config(table)
        self.watch(mac, 5 * MINUTE)
        self.assertEqual(mac.raw()['advertised_models'], [GPT])
        since = mac.clock.now
        mac.app.manager.commanded(GPT, since)  # BloomGauge's own start just ran
        db.crash()  # and the provider exited: BloomGauge owes a start
        self.watch(mac, 20 * MINUTE, until=db.earning_ready)
        [(at, argv)] = [s for s in db.starts if s[0] >= since]
        models = [argv[i + 1] for i, a in enumerate(argv) if a == '--model']
        self.assertEqual(sorted(models), sorted([GPT, QWEN]), why(mac, since, 'one model sent'))
        saved = parse_toml(db.config_path().read_text())['backend']['enabled_models']
        self.assertEqual(sorted(saved), sorted([GPT, QWEN]))
        self.assertEqual(mac.app.state['mode'], 'observe')


# ---- (c) Sep 28: an idle unload blocked by file cache ----------------------------------


class FileCacheReplay(Replay):
    """Sep 28 20:19: gemma's network demand fell 85% and its work stopped; at 21:19 Darkbloom
    unloaded it after 60 idle minutes. Its weights stayed in file cache, so Darkbloom refused the
    reload ("22.8 GB free, need 23.9 GB"); the manager read 5e-06 GB of MLX memory as loading
    (27 min), then "not enough free memory" (11 min), until BK Main ran `sudo purge`. Fixed in
    82b4cfd and 60a5fb0. The Guardian reloads within about a minute (G2): purge, then load."""

    def test_the_cache_is_purged_then_the_model_loads(self):
        mac = self.mac(unload_cache=True, unload_residual_gb=0.000005)
        self.manager_on(mac)
        db = mac.darkbloom
        start = mac.clock.now
        db.traffic_seconds = None
        mac.network.demand[GEMMA]['active'] = 16  # -85%
        self.watch(mac, 90 * MINUTE, until=lambda: self.unloaded_at(mac, start))
        unloaded = self.unloaded_at(mac, start)
        self.assertIsNotNone(unloaded, 'Darkbloom never unloaded gemma')
        self.watch(mac, 20 * MINUTE, until=lambda: bool(db.proc.warm) and db.earning_ready())
        loads = reloads(mac, unloaded)
        purged = purges(mac, unloaded)
        first = purged and loads and purged[0] <= loads[0][0]
        self.assertTrue(first, why(mac, unloaded, 'no purge before the load'))
        self.assertLessEqual(loads[0][0] - unloaded, MINUTE, why(mac, unloaded, 'slow reload'))
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': file cache after an idle unload')
        self.assertEqual(restarts(mac, unloaded), [], story(mac, unloaded))


# ---- (d) Sep 29: 5e-06 GB left after an idle unload -------------------------------------


class ResidualMemoryReplay(Replay):
    """Sep 29 06:39-06:55: after the unload Darkbloom still reported 0.000005 GB of MLX memory;
    the manager read it as a load in progress and waited instead of reloading (fixed 60a5fb0).
    The Guardian treats it as unloaded and reloads within about a minute (G2)."""

    def unload(self, mac):
        """A quiet night: work and gemma's demand fall, Darkbloom unloads it after 60 min."""
        db = mac.darkbloom
        start = mac.clock.now
        db.traffic_seconds = None
        mac.network.demand[GEMMA]['active'] = 5
        self.watch(mac, 90 * MINUTE, until=lambda: self.unloaded_at(mac, start))
        unloaded = self.unloaded_at(mac, start)
        self.assertIsNotNone(unloaded, 'Darkbloom never unloaded gemma')
        self.watch(mac, 20 * MINUTE, until=lambda: bool(db.proc.warm) and db.earning_ready())
        return unloaded

    def test_a_few_bytes_are_not_a_load(self):
        mac = self.mac(unload_residual_gb=0.000005)
        self.manager_on(mac)
        unloaded = self.unload(mac)
        self.assertFalse([s for s in self.shown(mac, unloaded) if 'Darkbloom is loading' in s])
        loads = reloads(mac, unloaded)
        self.assertEqual(len(loads), 1, why(mac, unloaded, 'one reload'))
        self.assertLessEqual(loads[0][0] - unloaded, MINUTE, why(mac, unloaded, 'slow reload'))
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': 5e-06 GB after an idle unload')

    def test_in_manual_mode_too(self):
        mac = self.mac(unload_residual_gb=0.000005)
        self.manual(mac, GEMMA)
        unloaded = self.unload(mac)
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': idle unload in Manual')

    def test_a_session_that_never_served_is_reloaded_as_fast(self):
        """Sep 29 08:03-08:17: the locked-out gemma session had served nothing when Darkbloom
        unloaded it; the watchdog reloaded it only after its designed 14-min wait."""
        mac = self.mac(unload_residual_gb=0.000005)
        self.manager_on(mac)
        db = mac.darkbloom
        db.traffic_seconds = None
        mac.network.demand[GEMMA]['active'] = 5
        db.restart()  # a new session (Darkbloom's own restart) that never gets a job
        mac.run(120)
        self.assertEqual(db.proc.requests, 0)
        unloaded = self.unload(mac)
        loads = reloads(mac, unloaded)
        self.assertTrue(loads, why(mac, unloaded, 'never reloaded'))
        self.assertLessEqual(loads[0][0] - unloaded, MINUTE, why(mac, unloaded, 'slow reload'))
        self.dark_before(mac, unloaded, 3 * MINUTE, GUARDIAN + ': a session that never served')


# ---- (d2) Sep 29-30 night: an idle reload refused for memory -----------------------------


REFUSAL = re.compile(r'^Insufficient memory \(\d+\.\d GB free, need \d+\.\d GB\)$')


class MemoryRefusedReloadReplay(Replay):
    """Sep 29-30 night, Andrew's Mac (Keep my model loaded off until 06:51): four times, gemma
    earned, sat idle, and Darkbloom unloaded it after 60 min; the manager's reload was refused
    "Insufficient memory (15.5 GB free, need 23.9 GB)". BloomGauge's own reading showed room
    (the unloaded weights were file-backed pages macOS counts as available, Darkbloom doesn't:
    the fake's unload_hidden_gb), so it reloaded without a purge. Today that refusal (a 503)
    is a deferral, nothing sent: the watchdog waits its window, retries the reload until
    RELOAD_DEFERRALS, then purges + restarts, ~20 min dark here (~13 min that night).
    B21 (BK Main): a reload refused for memory is purged and restored at once, back within
    about a minute; one purge per refusal; within the restart budget; a refusal that comes
    back after the purge is not looped on (bounded, then said). The Autopilot test is a guard
    that passes today and must stay green with B21."""

    HIDDEN_GB = 21.7  # the fake Mac's 48 GB: Darkbloom sees 15.5 GB free for the load

    def idle_unload(self, mac):
        """Work and gemma's demand fall; Darkbloom unloads it after 60 idle minutes."""
        db = mac.darkbloom
        start = mac.clock.now
        db.traffic_seconds = None
        mac.network.demand[GEMMA]['active'] = 5
        self.watch(mac, 90 * MINUTE, until=lambda: self.unloaded_at(mac, start))
        unloaded = self.unloaded_at(mac, start)
        self.assertIsNotNone(unloaded, 'Darkbloom never unloaded gemma')
        return unloaded

    def refused(self, mac, since):
        """Darkbloom's first memory refusal of gemma since `since`, in Darkbloom's words."""
        self.watch(mac, 20 * MINUTE, until=lambda: self.refusals(mac, since))
        found = self.refusals(mac, since)
        self.assertTrue(found, 'no reload was refused (the fake no longer reproduces the night)\n'
                        + story(mac, since))
        at, model, message = found[0]
        self.assertEqual(model, GEMMA)
        self.assertRegex(message, REFUSAL)
        return at

    def refusals(self, mac, since, end=math.inf):
        return [r for r in mac.darkbloom.refusals if since <= r[0] < end]

    def cycle(self, mac):
        """One night cycle: earning, idle unload, a refused reload, then (B21) back at once."""
        db = mac.darkbloom
        unloaded = self.idle_unload(mac)
        refused = self.refused(mac, unloaded)
        self.watch(mac, 30 * MINUTE, until=lambda: bool(db.proc.warm) and db.earning_ready())
        back = self.earning_at(refused)
        purged = purges(mac, refused, back or math.inf)
        self.assertTrue(purged, why(mac, unloaded, 'no purge after the memory refusal'))
        self.assertLessEqual(
            purged[0] - refused, MINUTE, why(mac, unloaded, 'purged %.0f min after the refusal'
                                             % ((purged[0] - refused) / MINUTE))
        )
        # Then the restore itself (a local load or one restart), right after the purge.
        acted = [at for at, _ in reloads(mac, purged[0])] + [at for at, _ in restarts(mac, purged[0])]
        self.assertTrue(acted, why(mac, unloaded, 'purged, but nothing loaded it'))
        self.assertLessEqual(min(acted) - refused, 2 * MINUTE, why(mac, unloaded, 'slow restore'))
        self.dark_before(mac, refused, 3 * MINUTE, GUARDIAN + ': a reload refused for memory')
        self.assertEqual(len(purged), 1, why(mac, unloaded, 'one purge per refusal: %r' % purged))
        self.assertLessEqual(len(restarts(mac, refused, back)), 1, story(mac, unloaded))
        self.assertTrue(db.proc.warm, story(mac, unloaded))
        # Earning again: the next paid job comes while the model stays loaded.
        db.traffic_seconds = 10
        mac.network.demand[GEMMA]['active'] = DEMAND[GEMMA]['active']
        self.watch(mac, 10 * MINUTE, until=lambda: self.paid_at(mac, back))
        self.assertIsNotNone(self.paid_at(mac, back), why(mac, unloaded, 'no paid work after'))
        return unloaded

    def within_budget(self, mac, since):
        import guardian_budget as budget

        found = restarts(mac, since)
        hourly = max((sum(1 for r in found if t <= r[0] < t + 3600) for t, _ in found), default=0)
        # The budget: MAX_PER_HOUR in a rolling hour, plus one repair of a Mac that is down.
        self.assertLessEqual(hourly, budget.MAX_PER_HOUR + 1, why(mac, since, 'restart storm'))
        per_hour = max((sum(1 for p in purges(mac, since) if t <= p < t + 3600)
                        for t in purges(mac, since)), default=0)  # fmt: skip
        self.assertLessEqual(per_hour, budget.MAX_PURGES_PER_HOUR, why(mac, since, 'purges'))

    def test_four_refused_reloads_each_purged_and_restored_at_once(self):
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB)
        self.manager_on(mac)
        start = mac.clock.now
        for _ in range(4):
            self.cycle(mac)
        self.within_budget(mac, start)
        self.assertEqual(mac.app.state['mode'], 'demand')

    def test_in_manual_mode_too(self):
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB)
        self.manual(mac, GEMMA)
        start = mac.clock.now
        self.cycle(mac)
        self.within_budget(mac, start)
        self.assertEqual(mac.app.state['mode'], 'observe')

    def test_a_refusal_the_purge_does_not_fix_is_not_looped_on(self):
        """The purge frees nothing Darkbloom counts (something else holds the memory): one
        purge at once for the refusal; after it, a purge only comes with a restart (no purge
        per reload retry: the purgeShortfall hold, as after a switch), the restart budget bounds
        those, and the watchdog's notice says the Mac is still dark."""
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB, hidden_purgeable=False)
        self.manager_on(mac)
        db = mac.darkbloom
        unloaded = self.idle_unload(mac)
        refused = self.refused(mac, unloaded)
        self.watch(mac, 2 * MINUTE)
        purged = purges(mac, refused)
        self.assertEqual(len(purged), 1, why(mac, unloaded, 'purges: %r' % purged))
        self.assertLessEqual(purged[0] - refused, MINUTE, why(mac, unloaded, 'no purge at once'))
        self.watch(mac, 3 * 60 * MINUTE)
        self.assertFalse(db.proc.warm)
        # Bounded: besides B21's one purge, a purge only comes with a restart (its load), and
        # the restart budget bounds those; the watchdog's notice says it, once it gives up.
        found = purges(mac, refused)
        again = restarts(mac, refused)
        self.assertLessEqual(len(found), len(again) + 1, why(mac, unloaded, 'purge loop'))
        self.within_budget(mac, unloaded)
        told = [d for at, _, _, d in mac.events(('manager-notice',)) if at >= refused]
        self.assertTrue(told, why(mac, unloaded, 'the Mac stayed dark and nobody was told'))

    def test_autopilot_s_unload_is_left_alone(self):
        """Darkbloom Autopilot (#936) manages what is loaded: its unload, and a load it has
        refused for memory, are not BloomGauge's to purge or restart (G4). Passes today; B21
        must keep it so."""
        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB)
        self.manual(mac, GEMMA)
        db = mac.darkbloom
        revision = 'b21-replay'
        db.autopilot = {'enabled': True, 'active': True, 'paused': False, 'revision': revision,
                        'selected_models': [GEMMA], 'pinned_models': []}  # fmt: skip
        table = db.read_config()
        table['backend.model_autopilot'] = {'enabled': True, 'consent_recorded': True,
                                            'selected_models': [GEMMA], 'revision': revision}  # fmt: skip
        db.write_config(table)
        db.write_state()
        self.watch(mac, 5 * MINUTE)
        since = mac.clock.now
        db.unload(GEMMA)  # Autopilot's own unload
        self.assertFalse(db.begin_load(db.proc, GEMMA, since, 'request'))  # refused for memory
        db.write_state()
        self.watch(mac, 45 * MINUTE)
        self.assertEqual(purges(mac, since), [], why(mac, since, 'purged inside Autopilot'))
        self.assertEqual(restarts(mac, since), [], why(mac, since, 'restarted inside Autopilot'))
        self.assertEqual(reloads(mac, since), [], why(mac, since, 'reloaded inside Autopilot'))


# ---- (e) Sep 29: routed no work while paid base -----------------------------------------


class LockOutReplay(StartMoves, Replay):
    """Sep 29 06:56-08:41: back home on gemma after the night, the new session was warm, trusted
    and paid base every 5 min, but got no job in 1.5 h while gemma's demand was normal (daemon
    trust: online, hardware, authorization none, app_attest_qualification_required). A test
    request routed to the Mac through Darkbloom brought work within a minute. The Guardian
    probes (self-route, a unique prompt so it is a cold sample), then restarts within the
    budget: in demand mode since H1, in every mode with G1."""

    def locked_session(self, mac, manual=False, worked_before=False, **fake):
        """gpt-oss picked by hand (Sep 28 22:25), then back to gemma (06:56): the new gemma
        session is refused. Overnight gpt-oss served nothing (asleep, then idle-unloaded and
        loaded again by hand), unless `worked_before`."""
        db = mac.darkbloom
        db.owner_api_key = 'owner-api-key'
        for key, value in fake.items():
            setattr(db, key, value)
        if not manual:
            self.manager_on(mac)
            self.assertIsNone(mac.ui_off())
        self.manual(mac, GPT)
        if not worked_before:
            # The night: no work for gpt-oss and little demand for it on the network either, so
            # its quiet is not a stall (the Guardian runs the ladder in Manual too, and a restart
            # of gpt-oss would hold the ladder's next restart for an hour).
            db.traffic_seconds = None
            night = mac.network.demand[GPT]['active']
            mac.network.demand[GPT]['active'] = 2
            self.watch(mac, 25 * MINUTE)
        if manual:
            db.refused_sessions = 1
            self.assertIsNone(mac.ui_select(GEMMA))
        else:
            # Since 1.66 On's move back to gemma is Recommended's: its 15-minute lead, then its
            # 5-minute confirmation. The session it opens is the refused one.
            self.assertIsNone(mac.ui_on())
            until_recommended(self, mac)
            db.refused_sessions = 1
        home = lambda: db.proc and db.proc.models == [GEMMA] and db.proc.registered_at
        self.watch(mac, 15 * MINUTE, until=home)
        if not worked_before:
            # The night's quiet lasts until gemma serves: during Recommended's lead a gpt-oss
            # with no work under normal demand would be a stall of its own (and its restart a
            # switch the minimum run then counts from).
            mac.network.demand[GPT]['active'] = night
        self.assertEqual(db.proc.models, [GEMMA])
        self.assertTrue(db.proc.refused, 'the new session was not the refused one')
        db.traffic_seconds = 10  # the morning: gemma's demand is normal, none reaches this Mac
        return db.proc.started_at

    def probed_then_restarted(self, mac, session):
        db = mac.darkbloom
        self.watch(mac, 60 * MINUTE, until=lambda: self.paid_at(mac, session) is not None)
        probes = [p for p in db.probes if p[0] >= session]
        self.assertTrue(probes, why(mac, session, 'no test request'))
        # The session trigger's timing plus the slack these bounds always had (5, 10, 15 min).
        late = probes[0][0] - session
        probe_by = SESSION_SILENCE_SECONDS + 5 * MINUTE
        self.assertLessEqual(late, probe_by, why(mac, session, 'late test request'))
        prompts = [p[2] for p in probes]
        unique = prompts[0].split()[0].isalnum() and len(set(prompts)) == len(prompts)
        self.assertTrue(unique, 'the test request must start with a unique nonce: %r' % prompts)
        again = restarts(mac, session)
        after = again and again[0][0] > probes[0][0]
        self.assertTrue(after, why(mac, session, 'no restart after the test request'))
        restart_by = SESSION_RESTART_SILENCE_SECONDS + 10 * MINUTE
        self.assertLessEqual(again[0][0] - session, restart_by, why(mac, session, 'late restart'))
        hour = [a for a in again if a[0] < again[0][0] + 3600]
        self.assertLessEqual(len(hour), 3, 'more than 3 restarts in an hour')
        paid = self.paid_at(mac, session)
        self.assertIsNotNone(paid, why(mac, session, 'still no paid work'))
        paid_by = SESSION_RESTART_SILENCE_SECONDS + 15 * MINUTE
        self.assertLessEqual(paid - session, paid_by, story(mac, session))

    def test_demand_mode_probes_then_restarts(self):
        mac = self.mac()
        session = self.locked_session(mac)
        self.probed_then_restarted(mac, session)

    def test_after_steady_work_on_another_model_too(self):
        mac = self.mac()
        session = self.locked_session(mac, worked_before=True)
        self.probed_then_restarted(mac, session)
        deferred = [e for e in mac.events(('switch-deferred',)) if e[0] >= session]
        self.assertLessEqual(len(deferred), 2, '%s: deferred %d times' % (GUARDIAN, len(deferred)))

    def test_manual_mode_probes_then_restarts(self):
        mac = self.mac()
        session = self.locked_session(mac, manual=True)
        self.probed_then_restarted(mac, session)

    def test_a_test_request_that_works_needs_no_restart(self):
        mac = self.mac()
        session = self.locked_session(mac, probe_unlocks=True)
        db = mac.darkbloom
        self.watch(mac, 45 * MINUTE, until=lambda: self.paid_at(mac, session) is not None)
        self.assertTrue(db.probes, story(mac, session))
        paid = self.paid_at(mac, session)
        self.assertIsNotNone(paid, why(mac, session, 'no work after the test request'))
        self.assertEqual(restarts(mac, session), [], story(mac, session))


# ---- (e1) Sep 30 00:02-06:05: eligibility lost all night (LOCKOUT-2026-09-30.md) ---------


PEER_RATES = [300.0, 320.0, 336.0, 350.0, 380.0]  # 5 similar Macs, median 336 req/h
NOTICES = ('stall-hold', 'manager-notice')  # what the notification loop pushes (problems)


class EligibilityLossNightReplay(Replay):
    """Sep 30 on Andrew's Mac (manager on, home gemma, no Autopilot, no stop of yours), earning
    until 00:01. At 00:01:58 Darkbloom's own service restarted: a new session, warm, trusted and
    authorized in daemon-state, that got no job and no base reward (none from the 00:00 epoch
    to 05:46). Its verdict went unknown, then not_eligible from 00:18 all night, while five
    similar Macs were busy (median 336 req/h). The test request came back model_not_loaded
    ("Darkbloom's record of this Mac is out of date"); gemma's demand per warm Mac was 0.28,
    then ~0.09. Darkbloom unloaded gemma after each 60 idle minutes, the reload was refused for
    memory (its weights in file cache), and reloads loaded it again without bringing the base
    back. Base from 05:46, the first paid job at 06:05. The fake: T0 is 00:02:00 on the epoch
    grid, the settlement offset the night's 90 s, lost_sessions for the coordinator's side (a
    restart's new session is lost too unless a test says otherwise), fake_verdict for G3 (the
    real GuardianVerdict's freshness: a result up to 150 s old), and a 5-minute public-counter
    window with no job and 5 busy peers for network_evidence.

    Before B23 (spike-lane with B21 and B22): a test request at 00:09 (the session trigger) is
    refused model_not_loaded; the verdict says not_eligible from 00:18 (2 missed whole epochs,
    3 epochs without base since 00:02); the peer trigger restarts at 00:24 (B22, past the
    pressure gate), its new session is lost too, then a hold; B21 purges and reloads at each
    idle unload. Without busy peers there is no restart all night.

    B23 (BK Main): after 3 epochs not_eligible while online, with evidence (a failed test
    request, or peers busy >= 20 min) and local reloads tried, exactly one budgeted restart of
    the same selection (stop + start), ~00:17-00:20; if it doesn't help, a notice and no second
    restart for that cause; never inside your stop or Autopilot; a fresher local reading beats
    a stale (<= 150 s) verdict. With B23: the restart at 00:18, the notice ~26 min later, and
    nothing more all night."""

    OFFSET = 90  # the night's settlement phase (base rows at :x1:30 and :x6:30)
    HIDDEN_GB = 21.7  # MemoryRefusedReloadReplay's: each idle reload is refused for memory
    BASE_BACK = 344 * MINUTE  # 05:46
    WORK_BACK = 363.7 * MINUTE  # 06:05:41
    NIGHT = 380 * MINUTE  # to 06:22
    WINDOW = (15 * MINUTE, 18.5 * MINUTE)  # 00:17-00:20 (the restart's time after T0)

    def night(self, peers=True, lost=99, manual=False, before=None, minutes=None, version=None):
        """Earning, then Darkbloom's own service restart at T0 into a lost session. `lost`:
        sessions the coordinator loses (1: a restart's new session is fresh). `before(mac)`
        runs just before T0; `minutes` ends the watch early; `version`: the restart installs
        that version (Darkbloom 0.9.11 before it). Returns (mac, t0)."""
        import fake_verdict

        mac = self.mac(unload_hidden_gb=self.HIDDEN_GB, version='0.9.11')
        db = mac.darkbloom
        db.owner_api_key = 'owner-api-key'  # Sep 29 08:41: the self-route test request works
        mac.network.demand[GEMMA] = {'active': 150, 'queued': 5, 'warm': 425}  # 0.35 before
        self.verdict = fake_verdict.attach(mac, self.OFFSET)
        if manual:
            self.manual(mac, GEMMA)
        else:
            self.manager_on(mac)
        mac.run((120 - mac.clock.now % 300) % 300 or 300)  # to xx:x2:00, as 00:02:00
        t0 = mac.clock.now
        if peers:
            self.busy_peers(mac, t0)
        if before:
            before(mac)
        db.lost_sessions = lost
        db.lost_until = (t0 + self.BASE_BACK, t0 + self.WORK_BACK)
        db.restart(version=version)  # Darkbloom's own service restart, 00:01:58 -> 00:02:00
        mac.network.demand[GEMMA] = {'active': 92, 'queued': 0, 'warm': 325}  # 0.28
        end = t0 + (minutes * MINUTE if minutes else self.NIGHT)
        self.watch(mac, min(40 * MINUTE, end - mac.clock.now))
        mac.network.demand[GEMMA] = {'active': 30, 'queued': 0, 'warm': 325}  # 0.07-0.13
        if mac.clock.now < end:
            self.watch(mac, end - mac.clock.now)
        return mac, t0

    def busy_peers(self, mac, t0):
        """network_evidence: this Mac's 5-minute public-counter windows with gemma warm the
        whole window and no job, next to 5 busy peers; G3's peers reading says busy too."""
        db = mac.darkbloom
        warm = []  # (at, gemma warm) after every control tick
        tick = mac.tick

        def ticked():
            tick()
            warm.append((mac.clock.now, bool(db.proc and GEMMA in db.proc.warm)))

        def windows(now):
            out, start = [], t0 - t0 % 300 + 300
            while start + 300 <= now:
                seen = [ok for at, ok in warm if start <= at <= start + 300]
                if seen and all(seen) and now - 3600 < start + 300:
                    out.append({
                        'at': start + 300, 'start': start, 'model': GEMMA, 'cell': 'M5 Pro|48',
                        'dedicated': True, 'requests': 0, 'trusted': True, 'peers': 5,
                        'peer_rates': list(PEER_RATES),
                    })  # fmt: skip
                start += 300
            return out

        mac.tick = ticked
        mac.app.network_evidence = SimpleNamespace(own_windows=windows)
        self.verdict.fake.peers = lambda now: {'busy': True, 'quietSeconds': max(0, now - t0)}

    def timeline(self, mac, t0, text):
        """why() with G3's verdict changes added."""
        lines, seen = [], None
        for at, code, missed, link in self.verdict.log:
            if at >= t0 and (code, link) != seen:
                lines.append('  +%5.1f min  verdict %s (%d missed, link %s)'
                             % ((at - t0) / MINUTE, code, missed, link))  # fmt: skip
                seen = (code, link)
        return why(mac, t0, text) + '\n' + '\n'.join(lines)

    def the_night_as_it_was(self, mac, t0):
        """Scene checks (not the Guardian's): a refused test request before 00:17, then
        not_eligible from ~00:18, no paid job before 06:05, idle unloads, refused reloads."""
        db = mac.darkbloom
        tried = [(at, ok) for at, _, _, ok in db.probes if at >= t0]
        self.assertTrue(tried and tried[0][0] < t0 + self.WINDOW[0], story(mac, t0))
        self.assertFalse(tried[0][1])
        first = next((at for at, code, _, _ in self.verdict.log
                      if at >= t0 and code == 'not_eligible'), None)  # fmt: skip
        self.assertIsNotNone(first, self.timeline(mac, t0, 'never not_eligible'))
        self.assertLessEqual(first - t0, 17 * MINUTE, self.timeline(mac, t0, 'late verdict'))
        return tried[0][0]

    def one_restart(self, mac, t0, until):
        """B23's restart: the only one in [t0, until), in the window, budgeted (an automatic
        restart the restart budget admitted), the same selection."""
        import guardian_budget as gb

        found = restarts(mac, t0, until)
        self.assertTrue(found, self.timeline(mac, t0, 'no restart all night'))
        at = found[0][0]
        low, high = self.WINDOW
        late = (at - t0) / MINUTE
        self.assertTrue(
            t0 + low <= at <= t0 + high,
            self.timeline(mac, t0, 'the restart came at +%.1f min, not 00:17-00:20' % late),
        )
        self.assertEqual(len(found), 1, self.timeline(mac, t0, 'more than one restart: %r'
                                                      % [(round((a - t0) / MINUTE, 1), k)
                                                         for a, k in found]))  # fmt: skip
        budget = mac.app.guardian_budget
        admitted = [
            a for a in budget.state['attempts']
            if abs(a['at'] - at) <= MINUTE and a.get('kind') in gb.AUTOMATIC
            and a.get('action') in gb.RESTARTS
        ]  # fmt: skip
        self.assertTrue(admitted, self.timeline(mac, t0, 'a restart outside the budget'))
        self.assertEqual(mac.darkbloom.proc.models, [GEMMA], story(mac, t0))
        return at

    def test_one_budgeted_restart_then_a_notice(self):
        """The night: one restart at 00:17-00:20, budgeted; its new session is lost too, so a
        notice, and no second restart all night (idle unloads, reloads and the base's return
        included)."""
        mac, t0 = self.night()
        self.the_night_as_it_was(mac, t0)
        db = mac.darkbloom
        # From after T0: a job at T0 itself is the old session's, in the tick Darkbloom restarts
        # (beta 54's startup test request moves the fake's traffic so one can land there).
        self.assertEqual([t for t in db.paid if t0 < t < t0 + self.WORK_BACK], [])
        self.assertGreaterEqual(len([u for u in db.unloads if u[0] >= t0]), 4, story(mac, t0))
        self.assertTrue(db.refusals, story(mac, t0))
        at = self.one_restart(mac, t0, math.inf)
        told = [e for e in mac.events(NOTICES) if at <= e[0] <= at + 30 * MINUTE]
        quiet = self.timeline(mac, t0, 'the restart didn’t help and nobody was told')
        self.assertTrue(told, quiet)
        self.assertIsNotNone(self.paid_at(mac, t0 + self.WORK_BACK), story(mac, t0))

    def test_a_failed_test_request_is_evidence_enough(self):
        """No peer evidence (network_evidence has none): the refused test request is the
        evidence. Before B23 the session trigger's restart was skipped for low demand (0.28 <
        0.33), so there was no restart all night."""
        mac, t0 = self.night(peers=False, minutes=120)
        self.the_night_as_it_was(mac, t0)
        self.one_restart(mac, t0, math.inf)

    def test_a_restart_that_helps_ends_the_night(self):
        """The restart's new session is fresh (only T0's session is lost): earning within 20 min
        of the restart, not at 06:05, and no notice after it."""
        mac, t0 = self.night(lost=1, minutes=90)
        self.the_night_as_it_was(mac, t0)
        at = self.one_restart(mac, t0, math.inf)
        paid = self.paid_at(mac, at)
        self.assertIsNotNone(paid, self.timeline(mac, t0, 'no paid work after the restart'))
        self.assertLessEqual(paid - at, 20 * MINUTE, self.timeline(mac, t0, 'slow to earn'))
        told = [e for e in mac.events(NOTICES) if e[0] >= at]
        self.assertEqual(told, [], self.timeline(mac, t0, 'a notice though it earns'))

    def test_a_stale_verdict_after_a_local_reload_is_no_restart(self):
        """G3's reading can be 150 s old. At each idle unload the verdict says not_eligible, link
        model_not_loaded; BloomGauge reloads gemma within about a minute, while that verdict is
        still served (held 150 s from the unload). The local reading (gemma warm again) is
        fresher: no restart while only the stale verdict says the model is missing. Passes
        today; B23 must keep it so."""
        stale = []  # (unload, verdict held from then)

        def before(mac):
            db = mac.darkbloom
            step = db.step

            def stepped(now):
                count = len(db.unloads)
                step(now)
                if len(db.unloads) > count and db.proc is not None:
                    db.write_state()
                    stale.append((now, self.verdict.hold(150)))

            db.step = stepped

        mac, t0 = self.night(before=before)
        self.assertGreaterEqual(len(stale), 4, story(mac, t0))
        for unloaded, verdict in stale:
            found = (verdict['code'], verdict['link'])
            self.assertEqual(found, ('not_eligible', 'model_not_loaded'))
            back = next((at for at, _ in reloads(mac, unloaded)), None)
            self.assertIsNotNone(back, story(mac, unloaded))
            self.assertLess(back, unloaded + 150, story(mac, unloaded))  # inside the stale spell
            acted = restarts(mac, unloaded, unloaded + 150 + MINUTE)
            text = self.timeline(mac, unloaded, 'restarted on a stale verdict')
            self.assertEqual(acted, [], text)

    def test_your_stop_is_left_alone(self):
        """You stop Darkbloom in BloomGauge 10 minutes into the night: nothing starts it again,
        not for the lost eligibility either. Passes today; B23 must keep it so."""
        mac, t0 = self.night(minutes=10)
        self.assertIsNone(mac.ui_provider('provider-stop'))
        since = mac.clock.now
        self.assertFalse(mac.darkbloom.running())
        self.watch(mac, 90 * MINUTE)
        self.assertEqual(restarts(mac, since), [], self.timeline(mac, t0, 'your stop was undone'))
        text = self.timeline(mac, t0, 'reloaded after your stop')
        self.assertEqual(reloads(mac, since), [], text)
        self.assertFalse(mac.darkbloom.running())

    def test_autopilot_is_left_alone(self):
        """Darkbloom Autopilot (#936) manages what is loaded: the lost night is not BloomGauge's to
        restart (G4). Passes today; B23 must keep it so."""
        revision = 'b23-replay'

        def autopilot(mac):
            db = mac.darkbloom
            db.autopilot = {'enabled': True, 'active': True, 'paused': False, 'revision': revision,
                            'selected_models': [GEMMA], 'pinned_models': []}  # fmt: skip
            table = db.read_config()
            table['backend.model_autopilot'] = {'enabled': True, 'consent_recorded': True,
                                                'selected_models': [GEMMA], 'revision': revision}  # fmt: skip
            db.write_config(table)
            db.write_state()

        mac, t0 = self.night(manual=True, before=autopilot, minutes=90)
        self.assertTrue(mac.raw().get('autopilot'), story(mac, t0))
        found = restarts(mac, t0 + MINUTE)
        self.assertEqual(found, [], self.timeline(mac, t0, 'restarted inside Autopilot'))


# ---- (e1b) Sep 30: the restart was Darkbloom's own update to 0.9.12 (B30) ----------------


# All other models in the public capacity feed together, as one the Mac doesn't serve.
OTHERS = 'other-models'


class UpdateWaveNightReplay(Replay):
    """The same night (EligibilityLossNightReplay), as it really began: Darkbloom updated itself
    to 0.9.12 at 00:02 (LOCKOUT-2026-09-30.md, "0.9.12 update hypothesis"), and many updated
    Macs lost routing with it: routable gpt-oss Macs in the public capacity feed fell from ~500
    to ~380 from ~00:10 until 04:40-04:45, while this Mac's base reward stayed away until 05:46.
    A restart can't fix a Darkbloom-wide problem. The fake: that gpt-oss drop on the Mac's own
    model (gemma routable 500 -> 380 from 00:10; on the night gemma itself only fell 6-10%,
    work/b30-2026-09-30/THRESHOLD.md), against 3 days of 500 at the same hours before.

    B30 (BK Main): with a Darkbloom version change in the last 6 h and the Macs serving this
    model down network_health.FLEET_DROP from the same hour on the days before for 15 minutes,
    B23 holds its restart and sends one notice naming the update. If the other Macs recover and
    this one doesn't, B23's one restart, as before. On a night where only this Mac stalls after
    the update, B23 restarts as before."""

    night = EligibilityLossNightReplay.night
    busy_peers = EligibilityLossNightReplay.busy_peers
    timeline = EligibilityLossNightReplay.timeline
    the_night_as_it_was = EligibilityLossNightReplay.the_night_as_it_was
    one_restart = EligibilityLossNightReplay.one_restart
    OFFSET, HIDDEN_GB = EligibilityLossNightReplay.OFFSET, EligibilityLossNightReplay.HIDDEN_GB
    BASE_BACK, WORK_BACK = EligibilityLossNightReplay.BASE_BACK, EligibilityLossNightReplay.WORK_BACK
    NIGHT, WINDOW = EligibilityLossNightReplay.NIGHT, EligibilityLossNightReplay.WINDOW
    DIP = 8 * MINUTE  # 00:10: routable Macs fall from 500 to 380
    FLEET_BACK = 278 * MINUTE  # 04:40
    USUAL, DOWN = 500, 380

    def wave(self, back=math.inf, down=DOWN, days=3, gap=None, prior=True, usual=None,
             others=None, days_usual=None, dip=None):  # fmt: skip
        """`before` for night(): 3 days of gemma routable at USUAL (`days_usual`) around these
        hours in the history, USUAL (`usual`) in the hour before the update at T0 (none with
        `prior` False: a new install), then `down` from T0 + DIP until T0 + `back` in the public
        capacity feed. `others`: (before, down, on the days before) routable Macs of all other
        models together, in the feed as one more model the Mac can't serve. `gap`: (start, end)
        after T0 with no capacity readings at all."""
        usual = self.USUAL if usual is None else usual
        days_usual = usual if days_usual is None else days_usual
        dip = self.DIP if dip is None else dip

        def before(mac):
            t0 = mac.clock.now
            rows = [
                (at, GEMMA, 0, 0, 425, days_usual)
                for k in range(1, days + 1)
                for at in range(int(t0 - k * 86400 - 3600), int(t0 - k * 86400 + 8 * 3600), 30)
            ]
            if others:
                rest, _, rest_days = others
                rows += [
                    (at, OTHERS, 0, 0, 0, rest_days)
                    for k in range(1, days + 1)
                    for at in range(int(t0 - k * 86400 - 3600), int(t0 - k * 86400 + 8 * 3600), 30)
                ]
            h = mac.history
            with h.lock:
                if prior:  # the feed read USUAL in the hour before the update
                    h.db.execute('UPDATE opt_network SET routable=? WHERE model=? AND at>=? AND '
                                 'at<?', (usual, GEMMA, t0 - 3600, t0))  # fmt: skip
                    if others:  # in the same readings
                        h.db.execute('INSERT OR IGNORE INTO opt_network SELECT at,?,0,0,0,? FROM '
                                     'opt_network WHERE model=? AND at>=? AND at<?',
                                     (OTHERS, rest, GEMMA, t0 - 3600, t0))  # fmt: skip
                else:
                    h.db.execute('DELETE FROM opt_network WHERE at>=? AND at<?', (t0 - 86400, t0))
                h.db.executemany('INSERT OR IGNORE INTO opt_network VALUES(?,?,?,?,?,?)', rows)
                h.db.commit()
            capacity = mac.network.capacity_models

            def models():
                out = capacity()
                now = mac.clock.now
                if gap and t0 + gap[0] <= now < t0 + gap[1]:
                    return []
                dipped = t0 + dip <= now < t0 + back
                for row in out:
                    if row['id'] == GEMMA:
                        row['routable_providers'] = down if dipped else usual
                if others:
                    out.append({'id': OTHERS, 'active_requests': 0, 'queued_requests': 0,
                                'warm_providers': 0, 'routable_providers': others[int(dipped)]})
                return out

            mac.network.capacity_models = models

        return before

    def notices(self, mac, since):
        return [e for e in mac.events(NOTICES) if e[0] >= since]

    def update_notice(self, mac, t0, usually='usually 500'):
        """B30's one notice, naming the update: the hold starts once the dip is read down
        (network_health.FLEET_READING: a majority of the last 15 minutes), the notice once the
        update (T0) is stall_recovery.UPDATE_NOTICE_DELAY_SECONDS old and they still are."""
        import stall_recovery

        told = self.notices(mac, t0)
        self.assertTrue(told, self.timeline(mac, t0, 'nobody was told'))
        at, _, _, detail = told[0]
        self.assertIn('Darkbloom updated itself to 0.9.12 at', detail, story(mac, t0))
        self.assertIn(stall_recovery.UPDATE_HOLD_WORDS, detail)
        self.assertIn(usually, detail)
        due = t0 + stall_recovery.UPDATE_NOTICE_DELAY_SECONDS  # B23 decides every 15 s
        self.assertTrue(due <= at <= due + 3 * MINUTE,
                        self.timeline(mac, t0, 'the notice came at +%.1f min' % ((at - t0) / MINUTE)))  # fmt: skip
        return at

    def test_many_macs_down_after_the_update_one_notice_and_no_restart(self):
        """Other Macs stay down past the watch: no restart all night (B22's peer restart
        included), exactly one notice, naming the update; the base (05:46) and paid work
        (06:05) come back by themselves."""
        mac, t0 = self.night(version='0.9.12', before=self.wave())
        self.the_night_as_it_was(mac, t0)
        self.assertEqual(restarts(mac, t0), [], self.timeline(mac, t0, 'restarted in the wave'))
        self.update_notice(mac, t0)
        self.assertEqual(len(self.notices(mac, t0)), 1, self.timeline(mac, t0, 'told twice'))
        self.assertIsNotNone(self.paid_at(mac, t0 + self.WORK_BACK), story(mac, t0))
        self.assertTrue(mac.darkbloom.refusals, story(mac, t0))  # B21's reloads still ran

    def test_other_macs_recover_and_this_one_doesnt_one_restart_after(self):
        """Sep 30 as it was: the other Macs back at 04:40, this one not. Once no minute of the
        last 15 was down, it's this Mac's own stall: B23's one restart (~04:55), then its notice
        if that doesn't help. Never a restart while the other Macs were down."""
        mac, t0 = self.night(version='0.9.12', before=self.wave(back=self.FLEET_BACK))
        self.update_notice(mac, t0)
        found = restarts(mac, t0)
        self.assertEqual(restarts(mac, t0, t0 + self.FLEET_BACK + 15 * MINUTE), [],
                         self.timeline(mac, t0, 'restarted while other Macs were down'))  # fmt: skip
        self.assertEqual(len(found), 1, self.timeline(mac, t0, 'not one restart: %r' % found))
        at = found[0][0]
        back = t0 + self.FLEET_BACK
        self.assertLessEqual(at - back, 25 * MINUTE, self.timeline(mac, t0, 'late restart'))
        self.assertEqual(mac.darkbloom.proc.models, [GEMMA], story(mac, t0))
        # Its new session is lost too: B23's own notice, once, not the update's again.
        after = self.notices(mac, at)
        self.assertEqual(len(after), 1, self.timeline(mac, t0, 'not one notice after it'))
        self.assertIn('ask in Darkbloom’s Slack about', after[0][3])
        self.assertNotIn('updated itself', after[0][3])

    def test_a_gap_in_the_feed_during_the_hold_is_no_restart(self):
        """The capacity feed returns nothing for 15 minutes an hour into the hold (a capacity
        API outage in the same incident): the notice said BloomGauge waits, so still no restart
        and no second notice (S3)."""
        wave = self.wave(gap=(90 * MINUTE, 105 * MINUTE))
        mac, t0 = self.night(version='0.9.12', before=wave, minutes=150)
        self.update_notice(mac, t0)
        self.assertEqual(restarts(mac, t0), [], self.timeline(mac, t0, 'restarted in the gap'))
        self.assertEqual(len(self.notices(mac, t0)), 1, self.timeline(mac, t0, 'told twice'))

    def test_a_lone_stall_after_the_update_still_gets_its_one_restart(self):
        """A normal night for everyone else (routable steady at 500): this Mac's stall is its
        own, so B23 restarts once in its usual window, update or not."""
        mac, t0 = self.night(version='0.9.12', before=self.wave(down=self.USUAL), minutes=120)
        self.the_night_as_it_was(mac, t0)
        at = self.one_restart(mac, t0, math.inf)
        told = [e for e in self.notices(mac, t0) if e[0] < at]
        self.assertEqual(told, [], self.timeline(mac, t0, 'an update notice for a lone stall'))

    def test_without_the_days_before_it_restarts_as_before(self):
        """The feed can't tell (no readings before the update, nor at these hours on the days
        before: a new install): B23's restart as built."""
        mac, t0 = self.night(version='0.9.12', before=self.wave(days=1, prior=False), minutes=60)
        self.one_restart(mac, t0, math.inf)

    # Andrew's Sep 30 night as the gemma Mac saw it (work/b30-2026-09-30/PROPOSAL-B30-SIGNAL.md):
    # right after the update gemma fell ~525 -> ~472 (10.1%) and all models ~2,580 -> ~2,300
    # (10.9%). On the days before the feed read gemma 510 and all models 2,480 at these hours,
    # so against them it was only 7.5% and 7.3%: the same-hour rule (as shipped in B30) let
    # B23 restart. Against the half hour before the update, the worse of the two holds.
    # The fake's gpt-oss and Qwen (80 + 60 warm Macs) count among all models live; OTHERS the rest.
    ANDREW = {'usual': 525, 'down': 472, 'days_usual': 510, 'others': (1915, 1688, 1970)}

    def test_andrews_sep_30_night_holds(self):
        """The real night's shape on the Mac's own model and all models: no restart while the
        other Macs are down, one notice naming the update and the numbers (all models', the
        larger drop). 2 h after the update (network_health.FLEET_SINCE_SECONDS) the half hour
        before it no longer counts and the same-hour rule reads 7.5%: the hold ends and B23
        makes its one restart, as the shipped rule would have at 00:18."""
        import network_health

        mac, t0 = self.night(version='0.9.12', before=self.wave(**self.ANDREW), minutes=150)
        self.the_night_as_it_was(mac, t0)
        window = t0 + network_health.FLEET_SINCE_SECONDS
        self.assertEqual(restarts(mac, t0, window), [],
                         self.timeline(mac, t0, 'restarted in the wave'))  # fmt: skip
        self.update_notice(mac, t0, usually='Macs serving any model: 2,300, usually 2,580')
        self.assertEqual(len([e for e in self.notices(mac, t0) if 'updated itself' in e[3]]), 1,
                         self.timeline(mac, t0, 'told twice'))  # fmt: skip
        after = restarts(mac, window)
        self.assertEqual(len(after), 1, self.timeline(mac, t0, 'not one restart after 2 h'))
        self.assertLessEqual(after[0][0] - window, 5 * MINUTE, story(mac, t0))

    def test_sep_30_with_the_update_at_the_restart_00_03_44(self):
        """Sep 30 as the app records it once G9 records the restart (promotion 00:13:44 - 600 s
        = 00:03:44): Darkbloom's own restart 104 s after T0 (00:02 here), Andrew's levels
        dipping from 00:10 (gemma 525 -> 472, all models 2,580 -> 2,300) until 04:40. The median
        is first down at ~00:18, the minute B23 arms (its third epoch without base): B23 holds
        (waiting on 'dipping' if it comes first), the one notice at update + 30 min (~00:34),
        no restart while the half hour before the update is the baseline; at update + 2 h the
        same-hour rule (7.5%) ends the hold and B23 makes its one restart."""
        import network_health
        import stall_recovery

        wave = self.wave(**self.ANDREW, back=self.FLEET_BACK)
        late = 104  # 00:02:00 -> 00:03:44

        def before(mac):
            wave(mac)
            mac.run(late)

        mac, t0 = self.night(version='0.9.12', before=before, minutes=150)
        update = t0 + late
        hold = update + network_health.FLEET_SINCE_SECONDS
        self.assertEqual(restarts(mac, t0, hold), [], self.timeline(mac, t0, 'restarted'))
        told = [e for e in self.notices(mac, t0) if 'updated itself' in e[3]]
        self.assertEqual(len(told), 1, self.timeline(mac, t0, 'not one update notice'))
        due = update + stall_recovery.UPDATE_NOTICE_DELAY_SECONDS
        self.assertTrue(due <= told[0][0] <= due + 2 * MINUTE,
                        self.timeline(mac, t0, 'told at +%.1f min' % ((told[0][0] - t0) / MINUTE)))  # fmt: skip
        self.assertIn('Macs serving any model: 2,300, usually 2,580', told[0][3])
        after = restarts(mac, hold)
        self.assertEqual(len(after), 1, self.timeline(mac, t0, 'not one restart after 2 h'))
        self.assertLessEqual(after[0][0] - hold, 5 * MINUTE, story(mac, t0))

    def test_a_short_dip_after_the_update_holds_and_tells_nobody(self):
        """BK Main, Oct 1: a re-verify dip right after the update (gemma 500 -> 380 from +5 to
        +20 min) is read down from ~+13 to ~+27: B23's restart waits that long, no update notice
        (the dip is over before the update is 30 min old), then its one restart as before."""
        mac, t0 = self.night(version='0.9.12', before=self.wave(dip=5 * MINUTE, back=20 * MINUTE),
                             minutes=60)  # fmt: skip
        self.the_night_as_it_was(mac, t0)
        found = restarts(mac, t0)
        self.assertEqual(len(found), 1, self.timeline(mac, t0, 'not one restart: %r' % found))
        self.assertTrue(t0 + 20 * MINUTE <= found[0][0] <= t0 + 30 * MINUTE,
                        self.timeline(mac, t0, 'the restart came at +%.1f min'
                                      % ((found[0][0] - t0) / MINUTE)))  # fmt: skip
        told = [e for e in self.notices(mac, t0) if 'updated itself' in e[3]]
        self.assertEqual(told, [], self.timeline(mac, t0, 'an update notice for a short dip'))

    def test_a_normal_night_with_an_update_and_no_wave_restarts_as_before(self):
        """The same update and Andrew's levels, but no wave (gemma 525 -> 512, all models
        2,580 -> 2,530, 2.5% and 1.9%): this Mac's stall is its own, B23's one restart in its
        usual window and no update notice."""
        calm = dict(self.ANDREW, down=512, others=(1915, 1878, 1970))
        mac, t0 = self.night(version='0.9.12', before=self.wave(**calm), minutes=120)
        self.the_night_as_it_was(mac, t0)
        at = self.one_restart(mac, t0, math.inf)
        told = [e for e in self.notices(mac, t0) if 'updated itself' in e[3]]
        self.assertEqual(told, [], self.timeline(mac, t0, 'an update notice without a wave'))
        self.assertLess(at, t0 + 20 * MINUTE)


# ---- (e2) Review A5: several Macs on one account ----------------------------------------


class SharedAccountReplay(StartMoves, Replay):
    """Review A5: credits carry no device. On an account with another Mac earning all day, the
    restart budget read that Mac's jobs as this Mac's paid work after its restarts (so its
    quarantine never engaged) and its base rewards as this Mac's health (resetting the back-off
    every hour). With several Macs it now judges this Mac by its own records (its daemon's
    served requests, its verified-ready minutes)."""

    locked_session = LockOutReplay.locked_session

    def other_mac(self, mac, hours=30):
        """Another Mac on the account: a paid job a minute and the base reward every epoch, as
        the earnings poll stores them (credits, and opt_credits with its provider id)."""
        h, now = mac.history, mac.clock.now
        with h.lock:
            for i, at in enumerate(range(int(now - 24 * 3600), int(now + hours * 3600), 60)):
                h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)',
                             ('acct', 10_000_000 + 2 * i, at + 7, GEMMA, 90, 40))  # fmt: skip
                h.db.execute('INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                             ('acct', 10_000_000 + 2 * i, 'p-other', at + 7, GEMMA, 90, 40))  # fmt: skip
                if at % 300 == 0:
                    h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)',
                                 ('acct', 10_000_001 + 2 * i, at + 172, 'base_reward', 1852, 0))  # fmt: skip
            h.db.commit()

    def test_another_mac_s_earnings_are_not_this_mac_s_paid_work(self):
        mac = self.mac()
        budget = mac.app.guardian_budget
        budget.health = budget.paid_work = None  # the credits evidence the app runs with
        self.other_mac(mac)
        session = self.locked_session(mac, manual=True)
        mac.darkbloom.refused_sessions = 5  # the restart's new session is locked out too
        with budget.lock:  # two automatic restarts since your last pick, no work after either
            for at in (session - 2, session - 1):
                budget.state['attempts'].append(
                    {'at': at, 'who': 'manager.watchdog', 'kind': 'recovery', 'action': 'restart',
                     'target': GEMMA, 'down': True, 'bypass': False, 'outcome': 'unpaid'}
                )  # fmt: skip
            budget.save()
        self.watch(mac, 90 * MINUTE, until=lambda: budget.state.get('quarantine'))
        self.assertTrue(budget.evidence.shared('acct', mac.app.state['device'], mac.clock.now))
        again = restarts(mac, session)
        self.assertTrue(again, why(mac, session, 'no restart'))
        judged = [a['outcome'] for a in budget.state['attempts'] if a['at'] >= session]
        self.assertEqual(judged, ['unpaid'], why(mac, session, 'another Mac’s jobs counted'))
        self.assertIsNotNone(budget.state['quarantine'], why(mac, session, 'no quarantine'))
        told = [d for at, _, _, d in mac.events(('manager-notice',)) if at >= session]
        self.assertTrue(any('without any paid work' in d for d in told), told)


# ---- (f) Sep 29 08:19: a restart that left the launch agent unloaded -------------------


class UnloadedAgentReplay(Replay):
    """`darkbloom restart` drained the provider, then its relaunch failed ("launchctl bootstrap
    failed: 5: Input/output error"): enabled but not loaded, nothing ran, and Darkbloom's watchdog
    treats a job that isn't loaded as stopped by the user. A `darkbloom stop` disables the agent,
    so this is never the user's stop: load it again as login would (H2)."""

    def failed_restart(self, mac):
        start = mac.clock.now
        mac.darkbloom.failed_restart()
        self.watch(mac, 20 * MINUTE, until=mac.darkbloom.earning_ready)
        booted = [r for r in restarts(mac, start) if r[1] == 'bootstrap']
        self.assertTrue(booted, why(mac, start, 'the launch agent was never loaded again'))
        self.assertLessEqual(booted[0][0] - start, 5 * MINUTE, story(mac, start))
        others = [r for r in restarts(mac, start) if r[1] != 'bootstrap']
        self.assertEqual(others, [], story(mac, start))
        self.dark_before(mac, start, 10 * MINUTE, GUARDIAN + ': unloaded launch agent')

    def test_manager_on_loads_it_again(self):
        mac = self.mac()
        self.manager_on(mac)
        self.failed_restart(mac)

    def test_in_manual_mode_too(self):
        mac = self.mac()
        self.manual(mac, GEMMA)
        self.failed_restart(mac)

    def test_a_users_stop_is_still_respected(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        db.run([str(db.bin), 'stop'])  # the user, in Terminal
        start = mac.clock.now
        db.unloaded = True
        self.watch(mac, 30 * MINUTE)
        self.assertEqual(restarts(mac, start), [], story(mac, start))
        self.assertFalse(db.running())


# ---- (g) Sep 29 00:27 / Sep 26 21:19: the Mac asleep ------------------------------------


class SleepReplay(Replay):
    """Sep 28 21:45 unplugged; the Mac served on battery until Low Power Sleep at 1% (00:27) and
    woke on AC at 06:39 with the model idle-unloaded (Darkbloom's idle timer runs through sleep)
    and the Mac to be verified again. Sep 26 20:49: the lid closed; Clamshell Sleep with
    maintenance DarkWakes until 00:29. Nothing may restart while asleep or in a DarkWake; after
    the wake, one reload (never a restart) and a check that it earns."""

    def woke(self, mac, wake):
        self.watch(mac, 20 * MINUTE, until=mac.darkbloom.earning_ready)
        self.assertEqual(restarts(mac, wake), [], why(mac, wake, 'restarted after the wake'))
        self.assertLessEqual(len(reloads(mac, wake)), 1, why(mac, wake, 'reloaded twice'))
        self.dark_before(mac, wake, 10 * MINUTE, GUARDIAN + ': after the wake')

    def test_a_flat_battery_night(self):
        mac = self.mac(unload_residual_gb=0.000005)
        self.manager_on(mac)
        db = mac.darkbloom
        db.battery = True
        self.watch(mac, 60 * MINUTE)
        self.assertTrue(db.earning_ready(), 'Darkbloom serves on battery')
        asleep = mac.clock.now
        mac.system_sleep(6 * 3600 + 12 * MINUTE)
        db.battery = False  # woke on AC
        wake = mac.clock.now
        self.assertEqual(restarts(mac, asleep, wake) + reloads(mac, asleep, wake), [])
        self.woke(mac, wake)

    def test_lid_closed_with_maintenance_dark_wakes(self):
        mac = self.mac()
        self.manager_on(mac)
        asleep = mac.clock.now
        wakes = (50 * MINUTE, 110 * MINUTE, 170 * MINUTE)
        mac.system_sleep(3 * 3600 + 10 * MINUTE, dark_wakes=wakes)
        wake = mac.clock.now
        acted = restarts(mac, asleep, wake) + reloads(mac, asleep, wake)
        self.assertEqual(acted, [], why(mac, asleep, 'acted in a DarkWake'))
        self.woke(mac, wake)


# ---- (h) Darkbloom's self-update window -------------------------------------------------


class UpdateWindowReplay(StartMoves, Replay):
    """Darkbloom updates itself about every 2 days (0.9.11: Sep 27 22:54, promoted 23:06): a
    120-s drain, a kickstart of the new bundle, then 600 s of heartbeats before its watchdog
    promotes it (3 failed starts roll it back). A restart from BloomGauge inside that window
    fights the update transaction. The Guardian waits for the promotion."""

    def promoted(self, mac, record, seconds):
        done = lambda: record['promoted'] is not None and mac.clock.now >= record['promoted']
        self.watch(mac, seconds, until=done)
        return record['start'], record['promoted'] or math.inf

    def test_a_self_update_runs_undisturbed(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        db.trust_delay = 420  # the new version waits for App Attest (#1217 after 0.9.10/0.9.11)
        record = db.self_update('0.9.11')
        start, end = self.promoted(mac, record, 20 * MINUTE)
        self.assertIsNotNone(record['promoted'], story(mac, start))
        acted = restarts(mac, start, end) + reloads(mac, start, end)
        self.assertEqual(acted, [], why(mac, start, 'acted during the update'))
        self.dark_before(mac, start, 15 * MINUTE, 'after the update')
        self.assertEqual(mac.raw()['version'], '0.9.11')

    def test_an_update_whose_first_start_fails_is_left_to_darkbloom(self):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        self.assertIsNone(mac.ui_select(QWEN))  # a switch by BloomGauge (a pin under the manager)
        mac.run(900, until=mac.holding)
        self.watch(mac, 5 * MINUTE)
        record = db.self_update('0.9.11', fail_first=True)
        start, end = self.promoted(mac, record, 25 * MINUTE)
        self.assertEqual(restarts(mac, start, end), [], why(mac, start, 'restarted in the update'))
        self.dark_before(mac, start, DEADLINE, 'after the update')

    def test_the_way_home_after_your_pick_and_on_waits_for_the_promotion(self):
        """B19 (G11's paired sim, seed 1, day 2.60): you picked gpt-oss by hand, Darkbloom
        updated itself and the new version's first start failed. Your On started it again a
        minute later, before Darkbloom's watchdog relaunched it (300 s down), and the manager
        wanted to go home to gemma. The update hold ran 10 min from your start, but the
        watchdog's 600-s stabilization only began at its own relaunch check, so the home
        switch's `darkbloom start` landed ~2.5 min before the promotion. Every automatic
        command now waits until the watchdog promotes the new version, and says so."""
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        self.manual(mac, GPT)
        db = mac.darkbloom
        record = db.self_update('0.9.11', fail_first=True)
        self.assertTrue(mac.run(5 * MINUTE, until=lambda: db.proc is None, step=5))  # it failed
        mac.run(MINUTE)
        yours = mac.clock.now
        self.assertIsNone(mac.ui_on())  # your On starts gpt-oss on the new version
        # Since 1.66 On alone moves nothing at once (Recommended's lead, then the minimum run
        # from this start, both outlast the update window). The move that wants to go out in it
        # is the one to gemma chosen on Run right after: your pick, the fast lane as the home
        # switch was. It too waits for the promotion.
        with mac.app.lock:
            mac.app.state['manager']['home'] = manager.chosen_home(GEMMA, mac.clock.now)
        self.assertTrue(mac.run(5 * MINUTE, until=lambda: db.proc is not None), story(mac, yours))
        on = restarts(mac, yours)
        self.assertEqual([action for _, action in on], ['start'], story(mac, yours))
        start, end = self.promoted(mac, record, 25 * MINUTE)
        self.assertIsNotNone(record['promoted'], story(mac, start))
        moved = restarts(mac, on[0][0] + 1, end)
        self.assertEqual(moved, [], why(mac, start, 'a home switch before the promotion'))
        waiting = [s for s in self.shown(mac, yours) if UPDATING in s]
        self.assertTrue(waiting, why(mac, start, 'never said it waits for the update'))
        # Then to your pick, once the update settled.
        home = lambda: mac.holding() and mac.raw().get('advertised_models') == [GEMMA]
        self.assertTrue(self.watch(mac, 30 * MINUTE, until=home), why(mac, start, 'never home'))


if __name__ == '__main__':
    unittest.main()
