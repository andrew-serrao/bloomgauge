"""The keeps-earning gate's fault scenarios (test only, private).

Each scenario runs the real app against the fake Darkbloom, with the Replay harness of
test_guardian_replay.py, injects one fault, and judges the whole run with the meters of
keeps_earning_meters.py: the pass line the 1.65 plan sets (decision 6). A scenario today's code
fails is marked `known`: pnpm test lists it as an expected failure and names the fix it waits
for. keeps_earning_gate.py runs them all with GUARDIAN_STRICT=1, where that mark does nothing
and a failure blocks the release.
"""

import subprocess
import threading
import types
from unittest import mock

import collector
import keeps_earning_meters as meters
import serving_now
import test_guardian_replay as base
from fake_darkbloom import GEMMA, QWEN, FakeDarkbloom
from provider_reporting import state_fresh

MINUTE = 60
# Filled by GateReplay.judge(): test id -> {'name', 'measures', 'fails'}, for the gate's scorecard.
RESULTS = {}


class Timeline:
    """Samples the fake every few virtual seconds, whoever advances its clock. A UI call
    (ui_on, ui_select) holds the clock through a whole drain, so the replays' once-a-minute
    watch cannot see those minutes; the fake's background step runs at every virtual second."""

    def __init__(self, mac):
        self.mac = mac
        self.samples = []
        self.next_at = mac.clock.now
        real = mac.background

        def background():
            real()
            self.sample()

        mac.background = background

    def sample(self):
        now = self.mac.clock.now
        if now < self.next_at:
            return
        self.next_at = now + meters.SAMPLE_SECONDS
        db = self.mac.darkbloom
        proc = db.proc
        ready = bool(db.earning_ready(now))
        model = None
        if ready:
            warm = [m for m in proc.models if m in proc.warm] or sorted(proc.warm)
            model = proc.current if proc.current in warm else warm[0]
        closed = bool(proc and not db.admits(proc))
        self.samples.append(meters.Sample(now, ready, bool(proc), closed, model))


class Serving:
    """The collector's reading of the request in flight, given to the app at every collect as in
    production (Collector.observe_serving). The replays' collect() builds no ServingNow, so
    without this the guards that wait for a request, and the fixes that hold a move behind one,
    never see a request here. The app's restart (mac.launch) gets a new tracker that restores
    the kept spell, as the collector's start does."""

    def __init__(self, mac):
        self.mac = mac
        self.shim = None
        self.collect = mac.collect
        mac.collect = self.observe

    def attach(self, o):
        shim = types.SimpleNamespace(
            optimizer=o,
            serving_now=serving_now.ServingNow(),
            serving_kept=(getattr(o, 'state', None) or {}).get('servingSpell'),
            serving_kept_at=0,
        )
        shim.keep_serving_spell = types.MethodType(collector.Collector.keep_serving_spell, shim)
        if shim.serving_kept:
            shim.serving_now.restore(shim.serving_kept)
        o.serving_now = shim.serving_now
        self.shim = shim
        return shim

    def observe(self, now):
        mac = self.mac
        shim = self.shim
        if shim is None or shim.optimizer is not mac.app:
            shim = self.attach(mac.app)
        raw = mac.raw()
        fresh = raw if raw and state_fresh(raw, now) else {}
        collector.Collector.observe_serving(shim, fresh, None, now)
        self.collect(now)


def commands_of(mac, since=0):
    """BloomGauge's provider commands since `since`, as the meters read them (the fake records
    only what BloomGauge sent, apart from the ones the replays run as the user)."""
    db = mac.darkbloom
    found = []
    for index, (at, argv) in enumerate(db.commands):
        if at < since or index in db.by_user:
            continue
        if argv[0] == str(db.bin) and len(argv) > 1 and argv[1] in meters.PROVIDER_COMMANDS:
            models = [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == '--model']
            model = models[0] if models else None
            found.append(meters.Command(at, argv[1], model, '--force' in argv))
        elif argv[:2] == ['/bin/launchctl', 'bootstrap']:
            found.append(meters.Command(at, 'bootstrap', None, False))
        elif argv[:2] == ['/bin/launchctl', 'enable']:
            found.append(meters.Command(at, 'enable', None, False))
    return found


def home(mac):
    """Gemma, the Manager's home model, is the only model advertised and the Mac earns."""
    return mac.raw().get('advertised_models') == [GEMMA] and mac.darkbloom.earning_ready()


def hidden_request(mac, minutes):
    """Oct 24 evening: a request Darkbloom accepts in the instant before a drain begins, which
    no reading before the command could show. The first drain finds it running for `minutes`;
    the fake's drain waits, gives up at its 600-s deadline and, as Darkbloom 0.10.0 does, leaves
    admission closed with the launch agent disabled. Returns {'at', 'ends'}: the clock when it
    arrived and when it ends (empty until a drain starts)."""
    db = mac.darkbloom
    real = db.drain
    base.timed_out_drains(db)
    graceful = db.drain
    arrived = {}

    def drain(argv, kwargs, deadline, timeout, force=False):
        if force:
            return real(argv, kwargs, deadline, timeout, force=True)
        proc = db.proc
        if proc and not arrived:
            arrived['at'] = mac.clock.time()
            arrived['ends'] = proc.active_until = arrived['at'] + minutes * MINUTE
        return graceful(argv, kwargs, deadline, timeout)

    db.drain = drain
    return arrived


def clears_at(request):
    """When a request nobody could see stops holding admission closed: when it ends, or when
    BloomGauge's automatic restart cancels it (Andrew, Oct 21), whichever comes first."""
    return min(request['ends'], request['at'] + serving_now.AUTO_FORCE_SECONDS)


def closed_limit(request):
    """The longest admission may stay closed behind that request: until it clears, plus the
    pass line's two minutes."""
    return clears_at(request) - request['at'] + meters.CLOSED_SECONDS


def waits_for(item, reason):
    """base.known (an expected failure while pnpm test runs, a plain test under the gate), and the
    gate's scorecard names the fix a red scenario waits for."""

    def mark(test):
        test.gate_waits_for = (item, reason)
        return base.known(item, reason)(test)

    return mark


class GateReplay(base.Replay):
    """Andrew's Mac, as in every replay, plus the gate's eyes: a timeline of what the fake says
    every few seconds and a ledger of the BloomGauge provider commands that failed."""

    def setUp(self):
        super().setUp()
        self.failures = []  # (finished, argv) of the BloomGauge provider commands that failed
        # Since the home model went (1.66) On moves nothing at once: Recommended names Gemma
        # (base.ESTIMATES), so its own move back to Gemma, after a 15-minute lead, is judged here.
        real = FakeDarkbloom.run
        test = self

        def run(db, argv, **kwargs):
            try:
                done = real(db, argv, **kwargs)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                test.failed(db, argv)
                raise
            if done.returncode:
                test.failed(db, argv)
            return done

        # The app's worker threads advance the clock too (Mac.sleep), so two threads can reach
        # the fake's state-file write together, and one finds the other's temp file gone.
        write_state = FakeDarkbloom.write_state
        writing = threading.RLock()

        def write_state_alone(db):
            with writing:
                return write_state(db)

        # Before mac(): the app keeps the fake's bound `run`, so the patch must be in place.
        for name, replacement in (('run', run), ('write_state', write_state_alone)):
            patch = mock.patch.object(FakeDarkbloom, name, replacement)
            patch.start()
            self.addCleanup(patch.stop)

    def failed(self, db, argv):
        argv = [str(a) for a in argv]
        provider = argv[0] == str(db.bin) and len(argv) > 1 and argv[1] in meters.PROVIDER_COMMANDS
        if provider or argv[:2] == ['/bin/launchctl', 'bootstrap']:
            self.failures.append((db.mac.clock.time(), argv))

    def failed_at(self, since):
        """When BloomGauge's first provider command since `since` failed (None: none did)."""
        return next((at for at, _ in self.failures if at >= since), None)

    def mac(self, **spec):
        mac = super().mac(**spec)
        self.timeline = Timeline(mac)
        self.serving = Serving(mac)
        return mac

    def judge(self, mac, name, since, fault_at=None, clear_at=None, asked=(), limits=None,
              extra=()):
        """Fail the test when the run since `since` breaks the pass line. `extra` is what the
        scenario itself found wrong."""
        measures = meters.measure(
            self.timeline.samples, commands_of(mac, since), fault_at, clear_at, asked, since
        )
        fails = meters.verdict(measures, limits) + list(extra)
        RESULTS[self.id()] = {'name': name, 'measures': measures, 'fails': fails}
        if fails:
            self.fail(base.why(mac, since, '; '.join(fails)))
        return measures

    def qwen_by_hand(self, mac):
        """The Manager is on with Gemma home; the user then picks Qwen by hand (Manager off)."""
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        self.manual(mac, QWEN)

    def moves_by(self, command):
        """How the Manager moves: `start` (live switching off, as on Oct 15 and Oct 24) or
        `switch` (Darkbloom 0.9.10 and later, the default)."""
        saved = base.optimizer.LIVE_SWITCH
        base.optimizer.LIVE_SWITCH = command == 'switch'
        self.addCleanup(setattr, base.optimizer, 'LIVE_SWITCH', saved)


# ---- a Manager move meets a request that is still running ------------------------------


class RequestReplay(base.StartMoves, GateReplay):
    """The move is `darkbloom start --model` (live switching is off, as it was on Oct 15 and
    Oct 24): Darkbloom drains, so admission is closed to new work until the request ends or its
    10-minute wait gives up."""

    FAULT = 'A request outlasts the drain'

    def test_manager_on_into_a_request_that_outlasts_the_drain(self):
        """Oct 15: Qwen was serving by hand, Gemma home, and On sent the Manager home with a
        16-minute request running. The drain gave up at 10 minutes and Qwen sat with admission
        closed until the request ended. The request was visible, so the Manager can wait for it
        before it closes anything (plan decision 5) and nothing needs repair."""
        mac = self.mac()
        self.qwen_by_hand(mac)
        start = mac.clock.now
        base.long_request(mac, 16)
        self.assertIsNone(mac.ui_on())  # Recommended then moves the Manager to Gemma
        mac.run(45 * MINUTE, until=lambda: home(mac))
        mac.run(20 * MINUTE)  # long enough to see it leave home again
        extra = [] if home(mac) else ['the Manager never went home to Gemma 4 26B']
        if any(c.force for c in commands_of(mac, start)):
            extra.append('a request was cancelled (--force)')
        self.judge(mac, 'Manager On into a 16-min request', start, limits={'commands': 3},
                   extra=extra)

    def hidden(self, minutes):
        """Qwen serving by hand, then Manager On with a `minutes` request that arrives in the
        instant before the Manager's drain. Runs until 40 minutes after the request ends."""
        mac = self.mac(version='0.10.0')
        self.qwen_by_hand(mac)
        start = mac.clock.now
        request = hidden_request(mac, minutes)
        self.assertIsNone(mac.ui_on())
        # The move waits out Recommended's lead and the 5-minute confirmation first.
        mac.run(45 * MINUTE, until=lambda: bool(request))
        self.assertTrue(request, 'the Manager never moved, so the request never arrived')
        mac.run((minutes + 40) * MINUTE)
        return mac, start, request

    def after_hidden(self, minutes):
        """Oct 24 evening, the bug of that night: the same move, but the request arrives in the
        instant before the drain, so no reading could show it. The drain gives up after 10
        minutes, Qwen keeps serving with admission closed and the launch agent disabled, and
        Darkbloom does not reopen by itself. No controller can avoid the wait for a request it
        cannot see; the one thing that may cancel it is BloomGauge's automatic restart after 20
        minutes. The pass line is closed no longer than that wait plus two minutes, earning
        again within 10 minutes of it, still the Manager, and home."""
        mac, start, request = self.hidden(minutes)
        extra = []
        if mac.app.state['mode'] != 'demand':
            extra.append('the Manager fell to Manual (mode %s)' % mac.app.state['mode'])
        if not home(mac):
            extra.append('the Manager never went home to Gemma 4 26B')
        self.judge(mac, 'Request accepted just before the drain (%d min)' % minutes, start,
                   fault_at=self.failed_at(start), clear_at=clears_at(request),
                   limits={'closed': closed_limit(request)}, extra=extra)

    def test_a_20_minute_request_accepted_just_before_the_drain(self):
        self.after_hidden(20)

    def test_a_34_minute_request_accepted_just_before_the_drain(self):
        """The longest of the Oct 24 stalls that ended by themselves."""
        self.after_hidden(34)

    def test_an_hour_long_request_accepted_just_before_the_drain(self):
        self.after_hidden(60)


# ---- the Manager meets a request it can see, and a tap that asks for nothing -------------


class BusyReplay(GateReplay):
    """Manager On while the provider is busy with a request it can see (it ends in a few
    minutes). Every move closes admission until the request ends, so the Manager waits for the
    request first (plan decision 5) and the Mac keeps taking work meanwhile."""

    FAULT = 'Manager turned On while busy'

    def on_while_busy(self, command, minutes):
        self.moves_by(command)
        mac = self.mac()
        self.qwen_by_hand(mac)
        start = mac.clock.now
        base.long_request(mac, minutes)
        self.assertIsNone(mac.ui_on())  # Recommended then moves the Manager to Gemma
        mac.run(45 * MINUTE, until=lambda: home(mac))
        mac.run(20 * MINUTE)
        extra = [] if home(mac) else ['the Manager never went home to Gemma 4 26B']
        self.judge(mac, 'Manager On into a %d-min request (%s)' % (minutes, command), start,
                   limits={'commands': 2}, extra=extra)

    def test_on_while_a_short_request_runs_by_start(self):
        self.on_while_busy('start', 4)

    def test_on_while_a_short_request_runs_by_live_switch(self):
        self.on_while_busy('switch', 4)


class TapReplay(GateReplay):
    """A tap on the model that is already serving changes nothing: BloomGauge answers "already
    selected" and sends the provider nothing, whoever is in charge and whatever is running."""

    FAULT = 'A tap on the serving model'

    def tap(self, name, manager):
        mac = self.mac()
        self.manager_on(mac)  # Gemma is home and serving
        if not manager:
            self.assertIsNone(mac.ui_off())
        start = mac.clock.now
        self.assertIsNone(mac.ui_select(GEMMA))
        mac.run(20 * MINUTE)
        state = mac.app.state
        extra = []
        if state['manualResult']['status'] != 'unchanged':
            extra.append('the tap was answered %r, not "unchanged"' % state['manualResult']['status'])
        if state['mode'] != ('demand' if manager else 'observe'):
            extra.append('the tap left the mode at %s' % state['mode'])
        self.judge(mac, name, start, limits={'commands': 0}, extra=extra)

    def test_a_tap_on_the_serving_model_with_the_manager_on(self):
        self.tap('Tap on the serving model (Manager On)', manager=True)

    def test_a_tap_on_the_serving_model_with_the_manager_off(self):
        self.tap('Tap on the serving model (Manager off)', manager=False)


# ---- a move that fails at once ----------------------------------------------------------


def moves_to_another(db, args):
    """The command's arguments name a model the provider does not host: a move, not a restart."""
    models = [args[i + 1] for i, a in enumerate(args[:-1]) if a == '--model']
    return bool(models and db.proc and models[0] not in db.proc.models)


def refuse_moves(mac, message):
    """From now on every `darkbloom start` and `darkbloom switch` that names another model than
    the one serving fails at once with `message` and touches nothing (Oct 21, 11:19 to 11:23: 17
    identical failures in four minutes). Returns the clock of each refusal."""
    db = mac.darkbloom
    refused = []
    real_start, real_switch = db.start_command, db.switch_command

    def start_command(argv, args, kwargs):
        if moves_to_another(db, args):
            refused.append(mac.clock.time())
            return db.fail(argv, kwargs, 1, message)
        return real_start(argv, args, kwargs)

    def switch_command(argv, args, kwargs):
        if moves_to_another(db, args):
            refused.append(mac.clock.time())
            return db.fail(argv, kwargs, 1, message)
        return real_switch(argv, args, kwargs)

    db.start_command, db.switch_command = start_command, switch_command
    return refused


class FailedMoveReplay(GateReplay):
    """The Manager's move fails at once and the provider is never touched, so it keeps serving
    what it served. Nothing is lost: the pass line is that BloomGauge does not hammer the
    provider (no storm, no more than two moves an hour), nothing closes and nothing restarts."""

    FAULT = 'A move fails at once'

    def refused_for_an_hour(self, command):
        self.moves_by(command)
        mac = self.mac()
        self.qwen_by_hand(mac)
        start = mac.clock.now
        refused = refuse_moves(mac, 'Error: the coordinator did not accept the request.')
        self.assertIsNone(mac.ui_on())
        mac.run(75 * MINUTE)
        self.assertTrue(refused, 'the Manager never tried to move')
        extra = []
        if mac.app.state['mode'] != 'demand':
            extra.append('the Manager fell to Manual (mode %s)' % mac.app.state['mode'])
        self.judge(mac, 'Move refused at once (%s)' % command, start,
                   fault_at=refused[0], extra=extra)

    def test_a_start_that_fails_at_once(self):
        self.refused_for_an_hour('start')

    def test_a_live_switch_that_fails_at_once(self):
        self.refused_for_an_hour('switch')


# ---- a live switch that outlasts its wait -----------------------------------------------


def request_at_switch(mac, minutes):
    """A request Darkbloom accepts in the instant before the first live switch drains: it runs
    for `minutes`, so past the switch's 300-s wait, and Darkbloom gives up leaving the switch
    `timedOut` with admission closed (Oct 23). Returns {'at', 'ends'}, empty until a switch
    toward another model starts."""
    db = mac.darkbloom
    real = db.switch_command
    arrived = {}

    def switch_command(argv, args, kwargs):
        if db.proc and not arrived and moves_to_another(db, args):
            arrived['at'] = mac.clock.time()
            arrived['ends'] = db.proc.active_until = arrived['at'] + minutes * MINUTE
        return real(argv, args, kwargs)

    db.switch_command = switch_command
    return arrived


class LiveSwitchReplay(GateReplay):
    """Darkbloom 0.9.10 and later: the Manager moves with `darkbloom switch --timeout 300`. A
    request nobody could see outlasts that wait, the switch times out and Darkbloom leaves
    admission closed ("repeat darkbloom switch to reconcile, or use darkbloom restart")."""

    FAULT = 'A request outlasts a live switch'

    def after_request(self, minutes):
        mac = self.mac(version='0.10.0')
        self.qwen_by_hand(mac)
        start = mac.clock.now
        request = request_at_switch(mac, minutes)
        self.assertIsNone(mac.ui_on())
        mac.run((minutes + 40) * MINUTE)
        self.assertTrue(request, 'the Manager never switched, so the request never arrived')
        extra = []
        if mac.app.state['mode'] != 'demand':
            extra.append('the Manager fell to Manual (mode %s)' % mac.app.state['mode'])
        if not home(mac):
            extra.append('the Manager never went home to Gemma 4 26B')
        self.judge(mac, 'Request accepted just before a live switch (%d min)' % minutes, start,
                   fault_at=self.failed_at(start), clear_at=clears_at(request),
                   limits={'closed': closed_limit(request)}, extra=extra)

    def test_an_8_minute_request_accepted_just_before_the_switch(self):
        self.after_request(8)

    def test_a_34_minute_request_accepted_just_before_the_switch(self):
        self.after_request(34)


# ---- a launch agent that no longer relaunches the provider ------------------------------


class DisabledAgentReplay(base.StartMoves, GateReplay):
    """Oct 24 evening: Darkbloom's drain disables the launch agent, so when the drain times out
    the agent stays disabled with admission closed. A provider that then dies is not relaunched
    by Darkbloom's watchdog; only BloomGauge can start it. What a user's `darkbloom stop` leaves
    looks the same, so BloomGauge must tell the two apart: its own drain it repairs, the user's
    stop it respects."""

    FAULT = 'A launch agent left disabled'

    def test_the_provider_dies_after_a_timed_out_drain_left_its_launch_agent_disabled(self):
        mac = self.mac(version='0.10.0')
        self.qwen_by_hand(mac)
        start = mac.clock.now
        request = hidden_request(mac, 90)
        self.assertIsNone(mac.ui_on())
        mac.run(25 * MINUTE, until=lambda: mac.raw().get('lifecycle', {}).get('outcome') == 'timedOut')
        self.assertTrue(request, 'the Manager never moved, so the request never arrived')
        db = mac.darkbloom
        self.assertTrue(db.disabled, 'the drain left the launch agent enabled')
        died = mac.clock.time()
        db.crash()  # the watchdog cannot relaunch a disabled job
        mac.run(70 * MINUTE)
        extra = []
        if mac.app.state['mode'] != 'demand':
            extra.append('the Manager fell to Manual (mode %s)' % mac.app.state['mode'])
        # Admission was closed from the request's arrival until the provider died: that stretch
        # belongs to the request. What follows the death is BloomGauge's to repair.
        limits = {'closed': (died - request['at']) + meters.CLOSED_SECONDS}
        self.judge(mac, 'Provider dies behind a disabled launch agent', start, fault_at=died,
                   clear_at=died, limits=limits, extra=extra)

    def test_a_provider_the_user_stopped_stays_stopped(self):
        """The counterpart: a stop the user typed is theirs, so nothing is sent for it."""
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        db.user_run('stop')
        start = mac.clock.now
        mac.run(60 * MINUTE)
        extra = []
        if db.proc:
            extra.append('the provider was started again after the user stopped it')
        self.judge(mac, 'Provider the user stopped', start, limits={'commands': 0}, extra=extra)


# ---- the network drops, the provider crashes, BloomGauge dies mid-move --------------------


class NetworkDropReplay(GateReplay):
    """This Mac loses its connection while the Manager is on and Gemma serves; the provider
    keeps running and tries to reconnect. Work must resume within 10 minutes of the connection
    returning, with no move to another model and no storm of restarts. Not gated: on main the
    readiness watchdog restarts the provider every 16 to 36 minutes of a long outage, each
    start "did not verify". The fake's `offline` was built for a maintenance DarkWake, so
    whether a real outage keeps the model loaded is still to be seen."""

    FAULT = 'The network drops'

    def drop(self, minutes):
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        start = mac.clock.now
        db.offline = True
        mac.run(minutes * MINUTE)
        back = mac.clock.time()
        db.wake()  # the connection returns; the coordinator verifies the Mac again
        mac.run(40 * MINUTE)
        self.judge(mac, 'Connection drops for %d min' % minutes, start, fault_at=start,
                   clear_at=back)

    def test_the_connection_drops_for_20_minutes(self):
        self.drop(20)

    def test_the_connection_drops_for_90_minutes(self):
        self.drop(90)


class CrashReplay(base.StartMoves, GateReplay):
    """The provider process dies, or BloomGauge's own command does."""

    FAULT = 'A crash'

    def test_the_provider_crashes_and_darkbloom_relaunches_it(self):
        """Darkbloom's watchdog kickstarts the job after 300 s; BloomGauge adds nothing that
        would stop the relaunch or repeat it."""
        mac = self.mac()
        self.manager_on(mac)
        start = mac.clock.now
        mac.darkbloom.crash(relaunch_after=300)
        mac.run(40 * MINUTE)
        self.judge(mac, 'Provider crashes (watchdog relaunch)', start, fault_at=start,
                   clear_at=start, limits={'commands': 1})

    def test_bloomgauges_start_is_killed_right_after_the_drain(self):
        """Sep 26: the start dies after Darkbloom drained, leaving it running, drained and
        disabled. BloomGauge starts it again."""
        mac = self.mac()
        self.manager_on(mac)
        db = mac.darkbloom
        start = mac.clock.now
        db.start_killed = 1
        self.assertIsNone(mac.ui_select(QWEN))
        picked = mac.clock.time()
        mac.run(60 * MINUTE)
        self.assertEqual(db.start_killed, 0, 'the start was never killed')
        killed = self.failed_at(start)
        self.assertIsNotNone(killed, 'the killed start was not seen failing')
        # The hung command holds the provider drained until BloomGauge gives up on it (its own
        # timeout). The user asked for that move; the repair after the failed command has the
        # 10 minutes the pass line gives it (on main it is done about 2 minutes after).
        limits = {'closed': (killed - picked) + meters.BACK_SECONDS}
        self.judge(mac, 'BloomGauge dies mid-move', start, fault_at=killed, clear_at=killed,
                   limits=limits)


class RestartReplay(base.StartMoves, GateReplay):
    """BloomGauge quits and opens again (an update, a crash, a login) while the provider keeps
    running. A restart is no reason to move or stop anything, and it must not lose a repair
    that was owed."""

    FAULT = 'BloomGauge restarts'

    def restarted(self, mac):
        extra = []
        if mac.app.state['mode'] != 'demand':
            extra.append('the Manager did not survive the restart (mode %s)' % mac.app.state['mode'])
        return extra

    def test_a_restart_while_the_manager_serves(self):
        mac = self.mac()
        self.manager_on(mac)
        start = mac.clock.now
        mac.run(10 * MINUTE)
        mac.launch()
        mac.run(40 * MINUTE)
        self.judge(mac, 'BloomGauge restarts at steady state', start, limits={'commands': 0},
                   extra=self.restarted(mac))

    def test_a_restart_after_a_drain_timed_out(self):
        """Oct 24 evening plus a restart: the request outlasted the drain, so Qwen sits with
        admission closed and the launch agent disabled, and BloomGauge opens again in that
        state. The repair is still owed once the request ends."""
        mac = self.mac(version='0.10.0')
        self.qwen_by_hand(mac)
        start = mac.clock.now
        request = hidden_request(mac, 34)
        self.assertIsNone(mac.ui_on())
        mac.run(25 * MINUTE, until=lambda: mac.raw().get('lifecycle', {}).get('outcome') == 'timedOut')
        self.assertTrue(request, 'the Manager never moved, so the request never arrived')
        mac.launch()
        mac.run(75 * MINUTE)
        extra = self.restarted(mac)
        if not home(mac):
            extra.append('the Manager never went home to Gemma 4 26B')
        self.judge(mac, 'BloomGauge restarts after a timed-out drain', start,
                   fault_at=self.failed_at(start), clear_at=clears_at(request),
                   limits={'closed': closed_limit(request)}, extra=extra)


# ---- Pause on battery: a pause the user asked for, and the way back from it ---------------


def fail_next(db, name, count, message='Error: refused.', code=1):
    """The next `count` calls of the fake's `name` command (start_command, stop_command,
    restart_command, addon_command) fail at once and touch nothing. Returns each failure's clock."""
    real = getattr(db, name)
    failed = []

    def command(argv, *args, **kwargs):
        if len(failed) < count:
            failed.append(db.mac.clock.time())
            kwargs = args[-1] if args and isinstance(args[-1], dict) else kwargs
            return db.fail(argv, kwargs if isinstance(kwargs, dict) else {}, code, message)
        return real(argv, *args, **kwargs)

    setattr(db, name, command)
    return failed


class PauseReplay(GateReplay):
    """Pause on battery (guardian_pause.py, private) is switched on and the Mac goes on battery.
    The pause is the user's own ask, so the stretch where admission is closed, or the provider
    stopped, is an `asked` window; what the pass line holds is the way back: earning-ready within
    10 minutes of the power returning (or of whatever else ended the pause), whatever fails on
    the way, no pause where none was asked for, and no command the pause does not need.
    HOLD: a Darkbloom with `darkbloom addon hold` (d-inference #1620: the provider stays
    connected, every model unloads, no stop and no start); else 0.10.3, where the pause is a
    stop and the way back a start."""

    FAULT = 'Pause on battery'
    HOLD = True
    GRACE = MINUTE  # the 10 s of steady power the way back waits for, and a control tick or two

    def mac(self, manager=False, **spec):
        mac = super().mac(
            addon_holds=self.HOLD, version='0.10.4' if self.HOLD else '0.10.3', **spec
        )
        self.assertIsNotNone(
            mac.app.pause_on_battery, 'the app has no Pause on battery (private module missing?)'
        )
        if manager:
            self.manager_on(mac)
        self.assertIsNone(mac.ui_battery_pause(enabled=True))
        mac.run(5 * MINUTE)
        return mac

    def unplugged(self, mac, minutes):
        """The cable comes out and stays out for `minutes`: (when it came out, when it is about
        to go back in)."""
        out = mac.clock.time()
        mac.plug(False)
        mac.run(minutes * MINUTE)
        return out, mac.clock.time()

    def lease(self):
        import guardian_pause

        return guardian_pause.LEASE_SECONDS

    def leftovers(self, mac):
        """What a pause that has ended must not leave behind: a hold, a pause the app still
        believes in, a Darkbloom that is down or does not earn."""
        db = mac.darkbloom
        left = []
        if mac.app.pause_on_battery.memory['pause']:
            left.append('the pause still stands once it should have ended')
        if db.holds:
            left.append('a hold is still on (%s)' % ', '.join(sorted(db.holds)))
        if not db.running():
            left.append('Darkbloom is not running')
        elif not db.earning_ready():
            left.append('Darkbloom does not earn')
        return left

    def manager_kept(self, mac):
        if mac.app.state['mode'] != 'demand':
            return ['the Manager did not survive the pause (mode %s)' % mac.app.state['mode']]
        return []


class HoldPauseReplay(PauseReplay):
    """A Darkbloom with add-on holds: the pause is a hold and BloomGauge sends no stop, no start
    and no restart, so every scenario here is limited to 0 provider commands unless it says
    otherwise."""

    HOLD = True

    def test_30_minutes_on_battery_then_power(self):
        mac = self.mac()
        start = mac.clock.now
        out, back = self.unplugged(mac, 30)
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Hold: 30 min on battery, then power', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 0},
                   extra=self.leftovers(mac))

    def test_a_loose_cable(self):
        """30 seconds on battery, 30 on power, ten times: a pause needs a full minute of battery,
        so none starts and Darkbloom is never touched."""
        mac = self.mac()
        db = mac.darkbloom
        start = mac.clock.now
        for _ in range(10):
            mac.plug(False)
            mac.run(30)
            mac.plug(True)
            mac.run(30)
        mac.run(10 * MINUTE)
        extra = self.leftovers(mac)
        if db.hold_calls:
            extra.append('a hold was asked for (%d calls)' % len(db.hold_calls))
        self.judge(mac, 'Hold: a loose cable (30 s on, 30 s off)', start, limits={'commands': 0},
                   extra=extra)

    def test_the_release_keeps_failing(self):
        """The way back is refused again and again. Nothing renews the hold any more, so
        Darkbloom's own lease ends it: the Mac is open again two minutes after the power."""
        mac = self.mac()
        db = mac.darkbloom
        real = db.addon_command

        def command(argv, args, kwargs):
            if args[:1] == ['release']:
                return db.fail(argv, kwargs, 1, 'Error: the provider is busy.')
            return real(argv, args, kwargs)

        start = mac.clock.now
        out, back = self.unplugged(mac, 15)
        db.addon_command = command
        mac.plug(True)
        mac.run(40 * MINUTE)
        self.judge(mac, 'Hold: the release keeps failing', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE + self.lease())], limits={'commands': 0},
                   extra=self.leftovers(mac))

    def test_bloomgauge_quits_while_paused(self):
        """The app is closed on battery and opened again 15 minutes after the power came back.
        The lease runs out by itself two minutes after the quit (the Mac serves again, with no
        model loaded: nobody asks for one), and the app, once open, loads what the hold unloaded."""
        mac = self.mac()
        start = mac.clock.now
        out, _ = self.unplugged(mac, 10)
        mac.app.stop.set()
        quit_at = mac.clock.time()
        mac.sleep(self.lease() + 20)
        mac.plug(True)
        mac.sleep(15 * MINUTE)
        back = mac.clock.time()
        mac.launch()
        mac.run(30 * MINUTE)
        self.judge(mac, 'Hold: BloomGauge quits while paused', start, fault_at=out, clear_at=back,
                   asked=[(out, quit_at + self.lease() + 15)], limits={'commands': 0},
                   extra=self.leftovers(mac))

    def test_the_provider_restarts_while_paused(self):
        """Darkbloom restarts under the hold (the user, an update): it comes back held while the
        lease is valid, so the pause goes on, and the way back still works."""
        mac = self.mac()
        db = mac.darkbloom
        start = mac.clock.now
        out, back = self.unplugged(mac, 10)
        extra = []
        db.user_run('restart')
        mac.run(5 * MINUTE)
        back = mac.clock.time()
        if list(db.holds) != ['operator']:
            extra.append('the hold did not survive the restart (%s)' % sorted(db.holds))
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Hold: the provider restarts while paused', start, fault_at=out,
                   clear_at=back, asked=[(out, back + self.GRACE)], limits={'commands': 0},
                   extra=extra + self.leftovers(mac))

    def test_the_provider_crashes_while_paused(self):
        """Darkbloom's watchdog relaunches a provider that died under the hold, 5 minutes later.
        By then the lease has lapsed, so it comes back open and loads its model: BloomGauge
        ends the pause (a provider that is down is not paused) and adds no command."""
        mac = self.mac()
        db = mac.darkbloom
        start = mac.clock.now
        out, _ = self.unplugged(mac, 10)
        crashed = mac.clock.time()
        db.crash(relaunch_after=300)
        mac.run(40 * MINUTE)
        self.judge(mac, 'Hold: the provider crashes while paused', start, fault_at=crashed,
                   clear_at=crashed, asked=[(out, crashed)], limits={'commands': 1},
                   extra=self.leftovers(mac))

    def test_pause_now_for_20_minutes(self):
        """Pause now on power, for 20 minutes: it ends by itself."""
        mac = self.mac()
        start = mac.clock.now
        out = mac.clock.time()
        self.assertIsNone(mac.ui_battery_pause(command='pause', minutes=20))
        back = mac.app.pause_on_battery.memory['user']['until']
        mac.run(50 * MINUTE)
        self.judge(mac, 'Hold: Pause now for 20 min', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 0},
                   extra=self.leftovers(mac))

    def test_the_manager_is_on(self):
        """The Manager waits out the pause and finds its model serving after it."""
        mac = self.mac(manager=True)
        start = mac.clock.now
        out, back = self.unplugged(mac, 30)
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Hold: the Manager is on', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 0},
                   extra=self.leftovers(mac) + self.manager_kept(mac))

    def test_a_model_pick_during_the_pause(self):
        """A model is picked while the Mac is paused on battery. The pick is refused, with the way
        out in its words, and the hold goes on being renewed. Before the refusal a pick sat
        queued, kept the pause's own commands from running, and the hold ran out unrenewed while
        the app still said paused."""
        mac = self.mac()
        db = mac.darkbloom
        start = mac.clock.now
        out, _ = self.unplugged(mac, 3)
        extra = []
        if mac.ui_select(QWEN) is None:
            extra.append('a model pick was accepted while the Mac was paused')
        mac.run(15 * MINUTE)
        if 'operator' not in db.holds:
            extra.append('the hold ran out while the Mac was still on battery')
        back = mac.clock.time()
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Hold: a model pick during the pause', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 0},
                   extra=extra + self.leftovers(mac))

    def test_an_addon_holds_the_mac_and_lets_go(self):
        """The Darkbloom Sandbox holds the Mac for 12 minutes while the switch is on. Nothing of
        BloomGauge's goes in beside its hold or ends it, and the model comes back once it lets go."""
        mac = self.mac()
        db = mac.darkbloom
        start = mac.clock.now
        out = mac.clock.time()
        mac.plug(False)
        db.hold_addon('io.darkbloom.sandbox', 1800, lock=True)
        mac.run(10 * MINUTE)
        mac.plug(True)
        mac.run(2 * MINUTE)
        let_go = mac.clock.time()
        del db.holds['io.darkbloom.sandbox']
        mac.run(30 * MINUTE)
        extra = self.leftovers(mac)
        sent = [c[1] for c in db.hold_calls if out <= c[0] < let_go]
        if sent:
            extra.append('BloomGauge touched the add-on hold (%s)' % ', '.join(sent))
        self.judge(mac, 'Hold: an add-on holds the Mac, then lets go', start, fault_at=out,
                   clear_at=let_go, asked=[(out, let_go + self.GRACE)], limits={'commands': 0},
                   extra=extra)

    def test_a_darkbloom_that_cannot_hold_is_stopped_and_started(self):
        """A Darkbloom that says it serves no holds: the pause is a stop and the way back a
        start, and the hold is not tried again."""
        mac = self.mac()
        db = mac.darkbloom
        db.addon_command = lambda argv, args, kwargs: db.fail(
            argv, kwargs, 64, 'Error: The running provider does not serve add-on holds.'
        )
        start = mac.clock.now
        out, back = self.unplugged(mac, 20)
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Hold: Darkbloom serves no holds (stop and start)', start, fault_at=out,
                   clear_at=back, asked=[(out, back + self.GRACE)], limits={'commands': 2},
                   extra=self.leftovers(mac))


class StopPauseReplay(PauseReplay):
    """Darkbloom 0.10.3 has nothing lighter than a stop: the pause stops the provider and the way
    back starts it (about 1 minute to earn-ready, 2 to a first paid request). The way back is what
    this class watches."""

    HOLD = False

    def test_30_minutes_on_battery_then_power(self):
        mac = self.mac()
        start = mac.clock.now
        out, back = self.unplugged(mac, 30)
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Stop: 30 min on battery, then power', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 2},
                   extra=self.leftovers(mac))

    def test_a_loose_cable(self):
        """100 seconds on battery, 30 on power, six times: a stop needs two full minutes of
        battery, so nothing is stopped."""
        mac = self.mac()
        start = mac.clock.now
        for _ in range(6):
            mac.plug(False)
            mac.run(100)
            mac.plug(True)
            mac.run(30)
        mac.run(10 * MINUTE)
        self.judge(mac, 'Stop: a loose cable (100 s on, 30 s off)', start, limits={'commands': 0},
                   extra=self.leftovers(mac))

    def test_the_start_fails_twice(self):
        """The first start and the restart after it are refused; the third try (a start) works."""
        mac = self.mac()
        db = mac.darkbloom
        start = mac.clock.now
        out, back = self.unplugged(mac, 20)
        starts = fail_next(db, 'start_command', 1)
        restarts = fail_next(db, 'restart_command', 1)
        mac.plug(True)
        mac.run(30 * MINUTE)
        extra = self.leftovers(mac)
        if (len(starts), len(restarts)) != (1, 1):
            extra.append('the tries that were to fail did not (%d starts, %d restarts of 1 each)' % (
                len(starts), len(restarts)))
        self.judge(mac, 'Stop: the first two starts fail', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 4}, extra=extra)

    def test_the_start_keeps_failing_for_a_while(self):
        """Every start is refused for the first 9 minutes after the power returns (a full disk, a
        broken install being repaired). Each failed try waits longer (1, 2, 4, 8 minutes), and the
        one after the cause clears starts Darkbloom, within 10 minutes of the cause clearing."""
        mac = self.mac()
        db = mac.darkbloom
        start = mac.clock.now
        out, back = self.unplugged(mac, 20)
        starts = fail_next(db, 'start_command', 99, message='Error: could not start.')
        restarts = fail_next(db, 'restart_command', 99, message='Error: could not restart.')
        mac.plug(True)
        mac.run(9 * MINUTE)
        db.start_command = type(db).start_command.__get__(db)
        db.restart_command = type(db).restart_command.__get__(db)
        cleared = mac.clock.time()
        mac.run(40 * MINUTE)
        extra = self.leftovers(mac)
        if len(starts) + len(restarts) < 3:
            extra.append('only %d starts were refused' % (len(starts) + len(restarts)))
        self.judge(mac, 'Stop: starts fail for 9 min', start, fault_at=out, clear_at=cleared,
                   asked=[(out, back + self.GRACE)], limits={'commands': 6}, extra=extra)

    def test_a_model_pick_during_the_pause(self):
        """A model is picked while Darkbloom is stopped for the pause on battery. A start on
        battery waits, so the pick is refused and Darkbloom stays stopped until the power returns."""
        mac = self.mac()
        start = mac.clock.now
        out, _ = self.unplugged(mac, 5)
        extra = []
        if mac.ui_select(QWEN) is None:
            extra.append('a model pick was accepted while the Mac was paused on battery')
        mac.run(10 * MINUTE)
        if mac.darkbloom.running():
            extra.append('Darkbloom was started on battery')
        back = mac.clock.time()
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Stop: a model pick during the pause', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 2},
                   extra=extra + self.leftovers(mac))

    def test_the_stop_never_takes(self):
        """Every stop is refused: after three tries the pause is given up and Darkbloom keeps
        serving, with not one minute lost."""
        import guardian_pause

        mac = self.mac()
        db = mac.darkbloom
        fail_next(db, 'stop_command', 99, message='Error: stop failed.')
        start = mac.clock.now
        out, _ = self.unplugged(mac, 20)
        mac.plug(True)
        mac.run(20 * MINUTE)
        extra = []
        dark = meters.dark_seconds(self.timeline.samples, start)
        if dark:
            extra.append('Darkbloom was dark for %.1f min though no stop took' % (dark / MINUTE))
        if not db.running() or not db.earning_ready():
            extra.append('Darkbloom does not earn')
        self.judge(mac, 'Stop: the stop never takes', start, asked=[(out, out + 15 * MINUTE)],
                   limits={'commands': guardian_pause.STOP_TRIES}, extra=extra)

    def test_bloomgauge_quits_while_paused(self):
        """The app is closed while Darkbloom is stopped and opened again 15 minutes after the
        power came back: nothing starts Darkbloom in between (it is the app's pause), and the
        app starts it as soon as it is open."""
        mac = self.mac()
        start = mac.clock.now
        out, _ = self.unplugged(mac, 10)
        mac.app.stop.set()
        mac.plug(True)
        mac.sleep(15 * MINUTE)
        back = mac.clock.time()
        mac.launch()
        mac.run(30 * MINUTE)
        self.judge(mac, 'Stop: BloomGauge quits while paused', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 2},
                   extra=self.leftovers(mac))

    def test_pause_now_for_20_minutes(self):
        mac = self.mac()
        start = mac.clock.now
        out = mac.clock.time()
        self.assertIsNone(mac.ui_battery_pause(command='pause', minutes=20))
        back = mac.app.pause_on_battery.memory['user']['until']
        mac.run(50 * MINUTE)
        self.judge(mac, 'Stop: Pause now for 20 min', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 2},
                   extra=self.leftovers(mac))

    def test_the_manager_is_on(self):
        mac = self.mac(manager=True)
        start = mac.clock.now
        out, back = self.unplugged(mac, 30)
        mac.plug(True)
        mac.run(30 * MINUTE)
        self.judge(mac, 'Stop: the Manager is on', start, fault_at=out, clear_at=back,
                   asked=[(out, back + self.GRACE)], limits={'commands': 2},
                   extra=self.leftovers(mac) + self.manager_kept(mac))

    def test_a_darkbloom_you_stopped_stays_stopped(self):
        """The counterpart: a stop the user typed is theirs, so the pause never starts it."""
        mac = self.mac()
        db = mac.darkbloom
        db.user_run('stop')
        start = mac.clock.now
        self.unplugged(mac, 10)
        mac.plug(True)
        mac.run(30 * MINUTE)
        extra = []
        if db.proc:
            extra.append('the provider was started after the user stopped it')
        self.judge(mac, 'Stop: a Darkbloom you stopped stays stopped', start,
                   limits={'commands': 0}, extra=extra)
