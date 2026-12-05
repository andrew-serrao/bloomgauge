"""Switching models in one step (Andrew, Oct 2 2026, ~10:15-10:38 CT on beta 48).

He wanted Qwen 3.8 for a while. His Mac was enrolled in Darkbloom Autopilot with the Manager on.
He turned Autopilot off, then picked a model under Manual (pin): the list said "The manager is
starting. Pick a model once it is on." and never let him; only turning the Manager fully Off
did. Root cause: the page held every pick while the control status read phase 'waiting', which
it took for "the Manager is turning on". An On Manager that holds reads 'waiting' too: here it
held because Darkbloom still offered Autopilot's whole list after Turn off, and the only way out
was the very pick the page held back.

Against the fake Darkbloom (fake_darkbloom: a temporary HOME, a virtual clock), as test_bug_matrix:
- the stuck state: enrolled -> Turn off -> a pick under the Manager goes through and is held;
- one-step Switch under Autopilot (Turn off and switch), the Manager (Try for N h, or Pin), a pin
  and Off; refusals in one plain sentence;
- the trial: back home on time, across an app restart, End now (Mac and phone), and a failed
  reload ends it with the reason;
- Off: a pick that can't reload goes back, and says why (Andrew's 10:42 case);
- BK Guardian (G11 W4): the trial's switch and its return home each carry their target in
  BloomGauge's own command record (providerCommand) while their drain is BloomGauge's.
"""

import copy
import json
import pathlib
import unittest
import uuid

import manager
from fake_darkbloom import GEMMA, GPT, MODELS, QWEN, QWEN38, load_headroom_gb, user_mac

HOLD_SECONDS = 20 * 60
FIXTURE = pathlib.Path(__file__).with_name('switch_ux_fixture.json')


class Harness(unittest.TestCase):
    maxDiff = None

    def mac(self, version='0.9.16', **spec):
        mac = user_mac(version=version, **spec)
        mac.restart_budget = True  # as the collector attaches it (skipped without the module)
        self.addCleanup(mac.stop)
        mac.launch()
        mac.run(120)
        return mac

    def manager_on(self, mac):
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding), mac.app.detail)

    def select(self, mac, model, source='mac', **extra):
        """The model controls' Switch (a pick; `trialHours` for a trial): None once accepted
        and its worker finished, else the refusal's words."""
        o = mac.app
        mac.refresh_ui()
        view = o.manual_snapshot(remote=source == 'phone')
        row = next((m for m in view['models'] if m['id'] == model), {})
        body = {
            'action': 'select',
            'requestId': str(uuid.uuid4()),
            'model': model,
            'expectedProvider': view['providerControl'].get('version') or '',
            'expectedSession': view.get('session') or '',
            # As the page sends it (manualRequest): verify a runtime-gated model.
            'verifyRuntime': bool(row.get('requiresRuntimeVerification')),
            **extra,
        }
        return mac.act('select', lambda: o.manual_action(body, source))

    def state(self, mac):
        with mac.app.lock:
            return copy.deepcopy(mac.app.state)

    def trip(self, mac):
        return (self.state(mac).get('manager') or {}).get('excursion')

    def serving(self, mac):
        return mac.raw().get('advertised_models')

    def autopilot(self, mac):
        """BloomGauge's Autopilot card (the collector's AutopilotView) on this Mac."""
        from autopilot_view import AutopilotView

        view = AutopilotView(mac.history, mac.app, mac.home, clock=mac.clock.time)
        view.verify_seconds = 15
        return view

    def turn_off(self, mac, view, source='mac', **extra):
        """The card's Turn off (with `switchTo`: the picker's "Turn off Autopilot and switch")."""
        reply = view.action({'action': 'disable', 'requestId': str(uuid.uuid4()), **extra}, source)
        if view.worker:
            view.worker.join(60)
        mac.join()
        return reply

    def enroll_with_manager_on(self, mac):
        """Andrew's Mac this morning: the Manager on, then enrolled in Autopilot (shadow): the
        Manager steps back and stays on."""
        self.manager_on(mac)
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()
        mac.run(600)
        self.assertEqual(self.state(mac)['mode'], 'demand')

    def squeeze(self, mac, model, back, short=0.1):
        """Andrew's 10:42:28: other apps' memory grew (macOS loaded its own on-device model),
        Darkbloom dropped `model` and its immediate reload was refused for memory, `short` GB
        short ("Insufficient memory (24.6 GB free, need 24.7 GB)"); `back` still fits."""
        db = mac.darkbloom
        need = MODELS[model].gb + load_headroom_gb(model)
        self.assertEqual(round(need, 1), 24.7) if model == QWEN38 else None
        self.assertGreater(need - short, MODELS[back].gb + load_headroom_gb(back))
        db.unload(model)
        self.base_gb = getattr(self, 'base_gb', mac.base_used_gb)
        mac.base_used_gb = (
            mac.memory_gb - db.file_cache_gb - db.resident_gb() - db.load_reserve_gb() - (need - short)
        )
        db.begin_load(db.proc, model, mac.clock.now, 'request')
        return need

    def relieve(self, mac):
        """The other app's memory is freed again (macOS unloads its own model)."""
        mac.base_used_gb = self.base_gb

    def retry(self, mac):
        return self.state(mac).get('loadRetry') or {}

    def starts(self, mac):
        """Each `darkbloom start` (and, from 1.64, `darkbloom switch`: the Manager's way home from
        a trial) BloomGauge sends, with what it put on record first (BK Guardian, G11 W4):
        (providerCommand action, its model, the pending marker's model, the drain owner
        manager.drain_owner reads)."""
        seen = []

        def watch(argv):
            if argv[1:2] in (['start'], ['switch']):
                state = self.state(mac)
                seen.append(
                    (
                        (state.get('providerCommand') or {}).get('action'),
                        (state.get('providerCommand') or {}).get('model'),
                        (state.get('pending') or {}).get('model'),
                        manager.drain_owner(state, mac.raw(), mac.clock.now),
                    )
                )

        mac.darkbloom.on_command = watch
        return seen

    def purges(self, mac, since):
        return [argv for at, argv in mac.darkbloom.commands
                if at >= since and argv == ['/usr/bin/sudo', '-n', '/usr/sbin/purge']]  # fmt: skip

    def end_now(self, mac, source='mac', request_id=None):
        body = {'action': 'end-trial', 'requestId': request_id or str(uuid.uuid4())}
        return mac.app.automatic_control.action(body, source)


class StuckAfterAutopilotTests(Harness):
    """The 10:15-10:38 sequence: enrolled -> Turn off Autopilot -> choose Pin / pick a model."""

    def test_after_turn_off_the_manager_is_on_and_waiting_and_a_pick_is_taken_and_held(self):
        mac = self.mac()
        self.enroll_with_manager_on(mac)
        view = self.autopilot(mac)
        reply = self.turn_off(mac, view)
        self.assertEqual(reply['command']['action'], 'disable')
        self.assertEqual(view.view()['command']['status'], 'done')
        mac.run(120)
        control = mac.control_view()
        # What the page saw: the Manager on and 'waiting', but not being turned on.
        fixture = json.loads(FIXTURE.read_text())
        seen = {
            'automatic': {k: control['automatic'][k] for k in ('mode', 'phase')},
            'operation': {'status': (control.get('operation') or {}).get('status')},
        }
        self.assertEqual(seen, {k: fixture[k] for k in ('automatic', 'operation')})
        # It says what it waits for in plain words: a pick (never "starting").
        self.assertIn('Pick one model', control['automatic']['detail'])
        self.assertNotIn('starting', control['automatic']['detail'].lower())
        self.assertEqual(len(self.serving(mac)), 4)  # Autopilot's whole list, still offered
        # Manual (pin) / a pick: accepted at once, served alone, held as the pin.
        self.assertIsNone(self.select(mac, QWEN))
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.holding())
        )
        home = self.state(mac)['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN, 'manual'))
        self.assertEqual(self.state(mac)['mode'], 'demand')
        self.assertEqual(mac.errors, [])


class OneStepSwitchTests(Harness):
    def test_enrolled_switch_turns_autopilot_off_then_switches(self):
        mac = self.mac()
        self.enroll_with_manager_on(mac)
        mac.refresh_ui()
        rows = {m['id']: m for m in mac.app.manual_snapshot()['models']}
        # Switch stays usable on the Mac: every check but Autopilot's passes.
        self.assertTrue(rows[QWEN]['afterAutopilot'])
        self.assertFalse(rows[QWEN]['canSwitch'])
        phone = {m['id']: m for m in mac.app.manual_snapshot(remote=True)['models']}
        self.assertTrue(phone[QWEN]['afterAutopilot'])  # the phone too since 1.60
        view = self.autopilot(mac)
        reply = self.turn_off(mac, view, switchTo={'model': QWEN, 'verifyRuntime': False})
        # The command runs on its own thread: on a busy Mac it can be done before the reply
        # is written, so the reply shows either the running or the finished line.
        self.assertRegex(reply['command']['detail'], 'then switching to|^Autopilot is off. Switching to ')
        command = view.view()['command']
        self.assertEqual(command['status'], 'done')
        self.assertTrue(command['detail'].startswith('Autopilot is off. Switching to '), command)
        self.assertFalse(view.view()['enrolled'])
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.holding())
        )
        home = self.state(mac)['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN, 'manual'))  # Manager on: a pin
        self.assertEqual(mac.errors, [])

    def test_enrolled_switch_in_off_mode_keeps_off(self):
        mac = self.mac()
        self.enroll_with_manager_on(mac)
        self.assertIsNone(mac.ui_off())
        view = self.autopilot(mac)
        self.turn_off(mac, view, switchTo={'model': QWEN, 'verifyRuntime': False})
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN]))
        mac.run(300)
        state = self.state(mac)
        self.assertEqual(state['mode'], 'observe')
        self.assertFalse(manager.pinned((state.get('manager') or {}).get('home')))

    def test_enrolled_switch_from_the_phone_turns_off_then_switches(self):
        # 1.60 (Andrew, Oct 14): the owner's phone has the same "Turn off Autopilot and switch".
        import autopilot_view

        mac = self.mac()
        self.enroll_with_manager_on(mac)
        view = self.autopilot(mac)
        since = len(mac.darkbloom.commands)
        with self.assertRaises(autopilot_view.Refused):
            view.action(
                {'action': 'disable', 'requestId': str(uuid.uuid4()),
                 'switchTo': {'model': QWEN, 'verifyRuntime': False}},  # fmt: skip
                'browser',
            )
        self.assertEqual(mac.darkbloom.commands[since:], [])
        reply = self.turn_off(
            mac, view, source='phone', switchTo={'model': QWEN, 'verifyRuntime': False}
        )
        # The command runs on its own thread: on a busy Mac it can be done before the reply
        # is written, so the reply shows either the running or the finished line.
        self.assertRegex(reply['command']['detail'], 'then switching to|^Autopilot is off. Switching to ')
        command = view.view()['command']
        self.assertEqual(command['status'], 'done')
        self.assertTrue(command['detail'].startswith('Autopilot is off. Switching to '), command)
        self.assertFalse(view.view()['enrolled'])

    def test_a_switch_the_checks_refuse_after_turn_off_says_why_in_one_sentence(self):
        mac = self.mac()
        self.enroll_with_manager_on(mac)
        mac.base_used_gb = 30  # other apps hold the memory Qwen 3.5 would need
        view = self.autopilot(mac)
        self.turn_off(mac, view, switchTo={'model': QWEN, 'verifyRuntime': False})
        detail = view.view()['command']['detail']
        self.assertTrue(detail.startswith('Autopilot is off, but BloomGauge couldn’t switch to '), detail)
        self.assertIn('memory', detail.lower())
        self.assertNotIn('Terminal', detail)
        self.assertNotIn('darkbloom ', detail)
        self.assertEqual(len(self.serving(mac)), 4)  # nothing was switched

    def test_manager_on_switch_without_a_trial_pins_it(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(self.select(mac, QWEN))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.holding()))
        home = self.state(mac)['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN, 'manual'))
        self.assertIsNone(self.trip(mac))

    def test_pin_switch_switches_the_pin(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(self.select(mac, QWEN))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.holding()))
        self.assertIsNone(self.select(mac, GPT))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [GPT] and mac.holding()))
        home = self.state(mac)['manager']['home']
        self.assertEqual((home['model'], home['source']), (GPT, 'manual'))

    def test_off_switch_is_unchanged(self):
        mac = self.mac()
        self.assertIsNone(self.select(mac, QWEN))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN]))
        state = self.state(mac)
        self.assertEqual(state['mode'], 'observe')
        self.assertIsNone((state.get('manager') or {}).get('excursion'))

    def test_trial_refusals_are_one_plain_sentence(self):
        mac = self.mac()
        # Off: the running model can't be tried (beta 56: a trial no longer needs the Manager).
        self.assertIn('is already running, so there is nothing to try.',
                      self.select(mac, GEMMA, trialHours=2))  # fmt: skip
        self.manager_on(mac)
        self.assertIn('is already running, so there is nothing to try.',
                      self.select(mac, GEMMA, trialHours=2))  # fmt: skip
        self.assertEqual(
            self.select(mac, QWEN, trialHours=3),
            'Choose 1, 2 or 4 hours, or until you stop the trial.',
        )
        # The safety checks stay: not enough memory is said as such, nothing is queued.
        mac.base_used_gb = 30
        mac.run(30)
        refusal = self.select(mac, QWEN, trialHours=2)
        self.assertIn('memory', refusal.lower())
        self.assertNotIn('starting', refusal.lower())
        self.assertIsNone((self.state(mac)['manager']).get('resume'))
        self.assertEqual(self.serving(mac), [GEMMA])


class TrialHoldTests(Harness):
    """BK Guardian: Autopilot refusals and the update and outage holds on both trial legs."""

    def test_a_trial_pick_while_enrolled_is_refused_and_nothing_is_sent(self):
        mac = self.mac()
        self.enroll_with_manager_on(mac)
        since = len(mac.darkbloom.commands)
        refusal = self.select(mac, QWEN, trialHours=2)
        self.assertIn('Autopilot', refusal)
        self.assertEqual(
            [a for _, a in mac.darkbloom.commands[since:] if a[1:2] in (['start'], ['switch'])], []
        )
        self.assertIsNone((self.state(mac).get('manager') or {}).get('resume'))

    def test_turn_off_autopilot_and_try_a_model_starts_the_trial(self):
        mac = self.mac()
        self.enroll_with_manager_on(mac)
        home = GEMMA
        starts = self.starts(mac)
        view = self.autopilot(mac)
        self.turn_off(mac, view, switchTo={'model': QWEN, 'verifyRuntime': False, 'trialHours': 1})
        self.assertIn('Switching to', view.view()['command']['detail'])
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        trip = self.trip(mac)
        self.assertEqual((trip['kind'], trip['target'], trip['from']), (manager.TRIAL_KIND, QWEN, home))
        self.assertTrue(mac.run(2 * 3600, until=lambda: self.serving(mac) == [home] and self.trip(mac) is None))
        self.assertEqual(starts, [('start', QWEN, QWEN, 'bloomgauge'), ('switch', home, home, 'bloomgauge')])

    def test_the_return_home_waits_while_darkbloom_updates_itself(self):
        mac = self.mac()
        starts = self.starts(mac)
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=1))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        until = manager.trial_until(self.trip(mac))
        mac.run(until - mac.clock.now - 90)
        record = mac.darkbloom.self_update('0.9.17')
        updating = mac.clock.now
        mac.run(150)  # the trial's time is up during Darkbloom's own update
        self.assertTrue(self.trip(mac)['endReason'])
        held = [s for s in starts[1:]]
        self.assertEqual(held, [], 'BloomGauge switched while Darkbloom updated itself')
        self.assertTrue(mac.run(3600, until=lambda: self.serving(mac) == [home] and mac.serving()))
        budget = getattr(mac.app, 'guardian_budget', None)
        if budget is not None:
            codes = {d['code'] for d in budget.decisions(updating) if not d['allowed']}
            self.assertIn('updating', codes)
        self.assertEqual(starts[-1], ('switch', home, home, 'bloomgauge'))
        self.assertEqual(mac.darkbloom.version, '0.9.17', record)

    def test_the_return_home_waits_out_a_darkbloom_outage(self):
        mac = user_mac(version='0.9.16', traffic_seconds=10)
        mac.network.providers = 200
        mac.health_jitter = 60
        mac.restart_budget = True
        self.addCleanup(mac.stop)
        mac.launch()
        mac.run(120)
        starts = self.starts(mac)
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=1))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        until = manager.trial_until(self.trip(mac))
        mac.run(until - mac.clock.now - 600)
        mac.network.scale = 0.45  # 55% of Macs drop at once
        mac.run(900)  # the trial's time is up inside the outage
        self.assertIsNotNone(mac.app.network_health.outage(mac.clock.now))
        self.assertTrue(self.trip(mac)['endReason'])
        self.assertEqual(self.serving(mac), [QWEN], 'switched home during the outage')
        self.assertEqual(len(starts), 1)
        budget = getattr(mac.app, 'guardian_budget', None)
        if budget is not None:  # the restart budget's outage gate held it (not something else)
            codes = {d['code'] for d in budget.decisions(until - 60) if not d['allowed']}
            self.assertIn('outage', codes)
        mac.network.scale = 1.0
        self.assertTrue(mac.run(3600, until=lambda: self.serving(mac) == [home] and mac.serving()))
        self.assertEqual(starts[-1], ('switch', home, home, 'bloomgauge'))
        self.assertEqual(mac.errors, [])


class TrialInterruptTests(Harness):
    """BK Guardian (Oct 2): BloomGauge closing during the trial's switch is 'interrupted', and
    a switch that finished meanwhile goes on as the trial; Autopilot coming on ends it."""

    def queue_trial(self, mac, hours=1):
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=hours))
        resume = self.state(mac)['manager']['resume']
        return home, resume

    def close_mid_switch(self, mac, resume):
        """BloomGauge quits with the trial's switch in flight (its pending marker saved)."""
        o = mac.app
        with o.lock:
            o.state['pending'] = {'kind': 'manual', 'model': resume['model'],
                                  'requestId': resume['id'], 'at': mac.clock.now}  # fmt: skip
            o.state['manager']['resume'] = copy.deepcopy(resume)
            o.state.pop('rollbackModel', None)
            o.save()
        mac.launch()

    def test_closed_before_the_switch_landed_is_interrupted_not_a_failed_load(self):
        mac = self.mac()
        home, resume = self.queue_trial(mac)
        self.close_mid_switch(mac, resume)
        state = self.state(mac)
        last = state['manager']['lastExcursion']
        self.assertEqual((last['kind'], last['endCode']), (manager.TRIAL_KIND, 'interrupted'))
        self.assertIn('didn’t start', last['endReason'])
        self.assertIsNone(state['manager'].get('resume'))
        self.assertIsNone(state.get('requestedModel'))
        self.assertEqual(state['mode'], 'demand')
        mac.run(1200)
        self.assertEqual(self.serving(mac), [home])  # nothing replayed, home kept
        self.assertIsNone(self.trip(mac))

    def test_closed_after_the_switch_landed_the_trial_goes_on(self):
        mac = self.mac()
        home, resume = self.queue_trial(mac)
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        o = mac.app
        with o.lock:  # as if BloomGauge closed just as the switch finished
            o.state['manager'].pop('excursion')
            o.state['manualResult'] = {**o.state['manualResult'], 'status': 'working'}
        self.close_mid_switch(mac, resume)
        state = self.state(mac)
        trip = state['manager']['excursion']
        self.assertEqual((trip['kind'], trip['target'], trip['from']), (manager.TRIAL_KIND, QWEN, home))
        self.assertEqual(state['mode'], 'demand')
        self.assertIsNone(state['manager'].get('lastExcursion'))
        until = manager.trial_until(trip)
        mac.run(until - mac.clock.now - 60)
        self.assertEqual(self.serving(mac), [QWEN])
        self.assertTrue(mac.run(1800, until=lambda: self.serving(mac) == [home] and self.trip(mac) is None))
        self.assertEqual(self.state(mac)['manager']['lastExcursion']['endCode'], 'time-up')

    def test_autopilot_joined_mid_trial_ends_it(self):
        mac = self.mac()
        home, resume = self.queue_trial(mac)
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()
        self.assertTrue(mac.run(600, until=lambda: self.trip(mac) is None))
        last = self.state(mac)['manager']['lastExcursion']
        self.assertEqual((last['kind'], last['endCode']), (manager.TRIAL_KIND, 'autopilot'))
        mac.run(1800)
        since = mac.clock.now
        self.assertEqual([a for at, a in db.bloomgauge_commands(since) if a[:1] in (['start'], ['switch'])], [])
        self.assertEqual(mac.errors, [])


class TrialTests(Harness):
    def start_trial(self, mac, model=QWEN, hours=2):
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, model, trialHours=hours))
        resume = self.state(mac)['manager']['resume']
        self.assertEqual(resume['trial']['from'], home)
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        trip = self.trip(mac)
        self.assertEqual((trip['kind'], trip['target'], trip['from']), (manager.TRIAL_KIND, model, home))
        self.assertEqual(self.serving(mac), [model])
        self.assertFalse(manager.pinned(self.state(mac)['manager'].get('home')))
        return home, trip

    def test_trial_returns_home_on_time_and_both_switches_carry_their_target(self):
        """BK Guardian (G11 W4 restarts a stuck in-app switch once toward its own target): the
        trial's switch to X and its return home are each recorded as BloomGauge's own switch
        with a known target, as Manager and manual switches are: `providerCommand` ({'action':
        'start', 'model'}: the target W4 reads), the pending marker with that model, and a drain
        owner of 'bloomgauge' while it runs."""
        mac = self.mac()
        commands = []  # at each `darkbloom start` (or, home from the trial, `switch`) BloomGauge sends

        def watch(argv):
            if argv[1:2] in (['start'], ['switch']):
                state = self.state(mac)
                commands.append(
                    (
                        (state.get('providerCommand') or {}).get('action'),
                        (state.get('providerCommand') or {}).get('model'),
                        (state.get('pending') or {}).get('model'),
                        manager.drain_owner(state, mac.raw(), mac.clock.now),
                    )
                )

        home = None
        self.manager_on(mac)
        mac.darkbloom.on_command = watch
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=2))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        trip = self.trip(mac)
        state = self.state(mac)
        self.assertEqual(state['providerCommand']['action'], 'switch')  # a pick goes by switch (1.65)
        self.assertEqual(state['providerCommand']['model'], QWEN)
        until = manager.trial_until(trip)
        self.assertEqual(until, trip['startedAt'] + 2 * 3600)
        summary = mac.control_view()['manager']
        self.assertEqual(summary['excursion']['until'], until)
        self.assertEqual(summary['excursion']['from'], home)
        mac.run(until - mac.clock.now - 60)
        self.assertEqual(self.serving(mac), [QWEN], 'went home early')
        self.assertTrue(mac.run(1800, until=lambda: self.serving(mac) == [home]))
        state = self.state(mac)
        last = state['manager']['lastExcursion']
        self.assertEqual((last['kind'], last['endCode']), (manager.TRIAL_KIND, 'time-up'))
        self.assertEqual(last['endReason'], 'its 2 hours are up')
        self.assertLess(last['endingAt'] - until, 60, 'not back on time')
        self.assertEqual(state['providerCommand'], {**state['providerCommand'], 'action': 'switch', 'model': home})
        # Each switch was sent with its own target on record (the trial's, then home's).
        self.assertEqual(
            commands,
            [('switch', QWEN, QWEN, 'bloomgauge'), ('switch', home, home, 'bloomgauge')],
        )
        self.assertFalse(manager.pinned(state['manager'].get('home')))
        self.assertEqual(state['mode'], 'demand')
        # Booked a few minutes later: "Last trial" gets what it paid (and home's estimate).
        self.assertTrue(
            mac.run(1200, until=lambda: self.state(mac)['manager']['lastExcursion'].get('booked'))
        )
        last = self.state(mac)['manager']['lastExcursion']
        self.assertIsInstance(last['realizedUsdPerHour'], float)
        self.assertEqual(mac.errors, [])

    def test_trial_survives_an_app_restart(self):
        mac = self.mac()
        starts = self.starts(mac)
        home, trip = self.start_trial(mac, hours=1)
        until = manager.trial_until(trip)
        mac.run(600)
        mac.launch()  # BloomGauge quits and opens again
        mac.run(120)
        again = self.trip(mac)
        self.assertEqual((again['kind'], again['startedAt']), (manager.TRIAL_KIND, trip['startedAt']))
        self.assertEqual(self.serving(mac), [QWEN])
        mac.run(until - mac.clock.now - 60)
        self.assertEqual(self.serving(mac), [QWEN], 'went home early after the restart')
        self.assertTrue(mac.run(1800, until=lambda: self.serving(mac) == [home]))
        last = self.state(mac)['manager']['lastExcursion']
        self.assertEqual(last['endCode'], 'time-up')
        # Both legs with their targets on record, across the restart (BK Guardian, W4).
        self.assertEqual(starts, [('switch', QWEN, QWEN, 'bloomgauge'), ('switch', home, home, 'bloomgauge')])
        self.assertEqual(mac.errors, [])

    def test_end_now_from_the_phone_goes_home_and_a_repeat_is_answered_again(self):
        mac = self.mac()
        starts = self.starts(mac)
        home, _ = self.start_trial(mac, hours=0)  # until I stop
        self.assertIsNone(manager.trial_until(self.trip(mac)))
        mac.run(4 * 3600)
        self.assertEqual(self.serving(mac), [QWEN], 'an until-I-stop trial ended by itself')
        request = str(uuid.uuid4())
        self.end_now(mac, 'phone', request)
        self.end_now(mac, 'phone', request)  # a lost reply, sent again: answered, not repeated
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home]))
        last = self.state(mac)['manager']['lastExcursion']
        self.assertEqual((last['endCode'], last['endReason']), ('ended', 'you ended it'))
        self.assertEqual(starts, [('switch', QWEN, QWEN, 'bloomgauge'), ('switch', home, home, 'bloomgauge')])  # an early End: both legs on record
        with self.assertRaises(ValueError) as none:
            self.end_now(mac)
        self.assertEqual(str(none.exception), 'No trial is running.')

    def test_a_finished_trial_counts_in_this_macs_own_history_a_running_one_does_not(self):
        """BK Main: a trial stays out of the kill switch and lessons, but its paid jobs count
        in this Mac's per-model history (the home choice's home_rates) once it is over."""
        import excursions

        mac = self.mac()
        home, trip = self.start_trial(mac, hours=1)
        m = self.state(mac)['manager']
        running = excursions.windows(m, mac.clock.now)
        self.assertEqual([w[0] for w in running], [QWEN])  # no home flip mid-trial
        self.assertTrue(mac.run(2 * 3600, until=lambda: self.trip(mac) is None))
        m = self.state(mac)['manager']
        self.assertEqual(m['lastExcursion']['kind'], manager.TRIAL_KIND)
        self.assertEqual(excursions.windows(m, mac.clock.now), [])  # nothing kept out
        self.assertEqual(len(m['unbooked']), 1)  # still booked (Last trial's result)
        # The rule itself: an hour of trial pay counts for the home choice; an evidence
        # excursion's same hour doesn't.
        start, now = trip['startedAt'], mac.clock.now
        earned = {QWEN: {'minutes': [{'at': start + 60 * i, 'seconds': 60, 'usd': 0.001}
                                     for i in range(60)]}}  # fmt: skip
        self.assertEqual(manager.home_rates(earned, now, excursions.windows(m, now))[QWEN]['hours'], 1)
        other = {'excursion': {**trip, 'kind': None}}
        excursions.finished(other, other['excursion'], {**trip, 'kind': None, 'endedAt': now,
                                                        'endCode': 'faded'}, now)  # fmt: skip
        other.pop('excursion')
        self.assertEqual(manager.home_rates(earned, now, excursions.windows(other, now)), {})

    def test_a_trial_of_the_home_model_is_refused_in_words(self):
        mac = self.mac()
        home, _ = self.start_trial(mac, hours=1)
        refusal = self.select(mac, home, trialHours=1)
        self.assertTrue(refusal.endswith('is the model the Manager runs, so there is nothing to try. Choose it on Run instead.'), refusal)
        self.assertEqual(self.serving(mac), [QWEN])

    def test_end_now_while_the_trial_switch_runs_goes_home_when_it_lands(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=2))
        self.end_now(mac)
        self.assertTrue(mac.run(2 * HOLD_SECONDS, until=lambda: self.serving(mac) == [home]
                                and self.trip(mac) is None))  # fmt: skip
        last = self.state(mac)['manager']['lastExcursion']
        self.assertEqual(last['endCode'], 'ended')

    def test_a_trial_still_short_after_its_retry_ends_and_goes_home_never_dark_for_long(self):
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        home, trip = self.start_trial(mac, QWEN38, hours=2)
        mac.run(900)  # past the 10-minute switch watch: the Manager's own path
        failed = mac.clock.now
        need = self.squeeze(mac, QWEN38, home)
        mac.run(30)
        self.assertEqual(self.retry(mac)['status'], 'waiting')
        self.assertIn('Trying once more at', mac.app.detail)
        self.assertEqual(self.serving(mac), [QWEN38])  # nothing else happens in the minute
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and mac.serving()
                    and self.trip(mac) is None)  # fmt: skip
        )
        # Never left dark without a model: home comes back through recovery (a repair, with
        # its short grace for the failed model) minutes after the failure.
        self.assertLess(mac.clock.now - failed, 8 * 60)
        last = self.state(mac)['manager']['lastExcursion']
        self.assertEqual(last['endCode'], 'load-failed')
        self.assertRegex(
            last['endReason'],
            r'^.+ couldn’t reload \(needed %.1f GB, [\d.]+ GB free\); (BloomGauge retried once '
            r'after a minute, then|after a minute there still wasn’t enough memory, so BloomGauge) '
            r'went back to .+\.$' % need,
        )
        self.assertEqual(self.retry(mac)['status'], 'failed')
        self.assertEqual(self.purges(mac, failed), [])  # cache cleanup isn't allowed here
        self.assertNotIn('Terminal', last['endReason'])
        self.assertFalse(manager.pinned(self.state(mac)['manager'].get('home')))

    def test_a_trial_short_by_0_1_gb_is_retried_once_then_a_second_failure_goes_home(self):
        """BK Main: one gentle retry. BK Guardian: exactly one per trial; a second 0.1 GB
        failure goes home at once."""
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        home, trip = self.start_trial(mac, QWEN38, hours=4)
        mac.run(900)
        self.squeeze(mac, QWEN38, home)
        mac.run(30)
        self.relieve(mac)  # the other app's memory is back before the minute is up
        self.assertTrue(mac.run(600, until=lambda: self.retry(mac).get('status') == 'loaded'))
        self.assertTrue(mac.run(300, until=mac.holding))
        self.assertEqual(self.serving(mac), [QWEN38])
        self.assertIsNotNone(self.trip(mac), 'the trial ended although the retry loaded it')
        self.assertTrue(any('on a second try' in e[3] for e in mac.events(('manager',))))
        mac.run(600)
        second = mac.clock.now
        self.squeeze(mac, QWEN38, home)
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and mac.serving())
        )
        self.assertLess(mac.clock.now - second, 6 * 60, 'waited for a second retry')
        self.assertEqual(self.retry(mac)['status'], 'loaded')  # no new retry record
        self.assertTrue(mac.run(120, until=lambda: self.trip(mac) is None))
        last = self.state(mac)['manager']['lastExcursion']
        self.assertEqual(last['endCode'], 'load-failed')
        self.assertIn('BloomGauge retried once after a minute, then went back to', last['endReason'])
        loads = [u for u in mac.darkbloom.refusals if u[1] == QWEN38 and u[0] >= second]
        self.assertEqual(len(loads), 1, 'BloomGauge loaded it again after the cap')

    def test_a_trial_far_short_of_memory_soon_after_its_switch_goes_home_at_once(self):
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        home, _ = self.start_trial(mac, QWEN38, hours=2)
        mac.run(120)  # inside the 10-minute switch watch: the optimizer's path
        failed = mac.clock.now
        self.squeeze(mac, QWEN38, home, short=1.5)
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and mac.serving()
                    and self.trip(mac) is None)  # fmt: skip
        )
        self.assertLess(mac.clock.now - failed, 6 * 60)  # no retry; recovery's short grace
        self.assertEqual(self.retry(mac), {})
        last = self.state(mac)['manager']['lastExcursion']
        self.assertRegex(last['endReason'], r'\(needed [\d.]+ GB, [\d.]+ GB free\), so BloomGauge went back to ')
        self.assertIsNone(self.state(mac)['manager'].get('recovery'))

    def test_home_comes_back_as_a_repair_even_when_a_planned_return_would_wait(self):
        """BK Guardian: no dark-with-no-model path after a trial's load failure. 2 GB short:
        home fails BloomGauge's memory check for a planned move ("home must wait"), but the
        trial's failure is a dark Mac, so home comes back through recovery (a repair)."""
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        home, _ = self.start_trial(mac, QWEN38, hours=2)
        mac.run(900)  # past the 10-minute switch watch: the Manager's own tick
        failed = mac.clock.now
        self.squeeze(mac, QWEN38, home, short=2.0)
        mac.run(30)
        self.assertEqual(self.trip(mac)['endCode'], 'load-failed')
        self.assertEqual(self.state(mac)['manager']['recovery']['previous'], home)
        self.assertTrue(mac.run(30 * 60, until=lambda: self.serving(mac) == [home] and mac.serving()))
        self.assertLess(mac.clock.now - failed, 10 * 60)
        self.assertTrue(mac.run(120, until=lambda: self.trip(mac) is None))
        self.assertEqual(self.state(mac)['manager']['lastExcursion']['endCode'], 'load-failed')
        self.assertEqual(mac.errors, [])

    def test_with_the_hourly_restart_budget_spent_home_still_comes_back_as_a_repair(self):
        """BK Guardian's probe (Oct 2): with the restart budget's hourly limit spent, a trial
        whose model can't reload > 10 min after its switch left the Mac dark 58 min when home
        went as a planned move (hourly limit, back-off). As a repair of a dark Mac it may pass
        the hourly cap once (guardian_budget), so home is back in minutes."""
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        home, _ = self.start_trial(mac, QWEN38, hours=2)
        mac.run(900)
        budget = getattr(mac.app, 'guardian_budget', None)
        if budget is None:
            self.skipTest('the restart budget (private guardian_budget) is not in this tree')
        now = mac.clock.now
        with budget.lock:
            budget.state['attempts'] += [
                {'at': now - 600 * (i + 1), 'who': 'manager.home', 'kind': 'voluntary',
                 'action': 'restart', 'target': home, 'down': False, 'bypass': False,
                 'outcome': 'ok'}  # fmt: skip
                for i in range(4)
            ]
        failed = mac.clock.now
        self.squeeze(mac, QWEN38, home, short=2.0)
        self.assertTrue(mac.run(60 * 60, until=lambda: self.serving(mac) == [home] and mac.serving()))
        self.assertLess(mac.clock.now - failed, 15 * 60, 'dark too long with the budget spent')
        self.assertTrue(mac.run(120, until=lambda: self.trip(mac) is None))
        self.assertEqual(self.state(mac)['manager']['lastExcursion']['endCode'], 'load-failed')
        self.assertEqual(mac.errors, [])

    def test_a_trial_whose_switch_fails_records_why_and_keeps_home(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        o = mac.app
        resume_id = str(uuid.uuid4())
        with o.lock:
            o.manager.manual_queued(resume_id, QWEN, trial=2, current=home)
            o.state['mode'] = 'observe'
            self.assertTrue(o.manager.manual_finished(resume_id, QWEN, 'recovered'))
            m = o.state['manager']
        self.assertIsNone(m.get('excursion'))
        self.assertEqual(m['lastExcursion']['endCode'], 'load-failed')
        self.assertIn('so the trial didn’t start', m['lastExcursion']['endReason'])
        self.assertFalse(manager.pinned(m.get('home')))
        self.assertEqual(o.state['mode'], 'demand')


class OffModeTrialTests(Harness):
    """Beta 56 (Andrew, Oct 6: "run models for a certain period of time before switching back
    to the home model ... should be an obvious option"): with the Manager off, "Try X for N h"
    is BloomGauge's own trial: the same switch as a pick, then the same switch back once the
    time is up (optimizer.manual_trial_tick), through the normal checks and restart budget."""

    def trial(self, mac):
        return self.state(mac).get('manualTrial')

    def test_a_trial_with_the_manager_off_goes_back_on_time(self):
        mac = self.mac()
        starts = self.starts(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=1))
        queued = self.trial(mac)
        self.assertEqual((queued['model'], queued['from'], queued['hours'], queued['startedAt']), (QWEN, home, 1, None))
        self.assertIn('then back to', self.state(mac)['manualResult']['detail'])
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and self.trial(mac)['startedAt']))
        trial = self.trial(mac)
        self.assertEqual(trial['from'], home)
        self.assertAlmostEqual(trial['until'], trial['startedAt'] + 3600)
        # The page's views carry it (the countdown on Now, the model controls).
        view = mac.app.manual_snapshot()
        self.assertEqual((view['trial']['model'], view['trial']['until']), (QWEN, trial['until']))
        mac.refresh_ui()
        self.assertEqual(mac.app.automatic_control.snapshot()['manualTrial']['model'], QWEN)
        self.assertEqual(self.state(mac)['mode'], 'observe')
        self.assertIsNone(self.trip(mac))  # not the Manager's
        mac.run(trial['until'] - mac.clock.now - 60)
        self.assertEqual(self.serving(mac), [QWEN], 'went back before its hour was up')
        self.assertTrue(mac.run(HOLD_SECONDS + 120, until=lambda: self.serving(mac) == [home] and mac.serving()))
        self.assertIsNone(self.trial(mac))
        last = self.state(mac)['lastManualTrial']
        self.assertEqual((last['model'], last['endReason']), (QWEN, 'its 1 hour is up'))
        self.assertEqual(self.state(mac)['mode'], 'observe')  # automatic switching still off
        self.assertEqual(starts, [('switch', QWEN, QWEN, 'bloomgauge'), ('start', home, home, 'bloomgauge')])
        kinds = [e[1] for e in mac.events(['trial-over'])]
        self.assertEqual(kinds, ['trial-over'])
        self.assertEqual(mac.errors, [])

    def test_go_back_now_ends_an_until_i_stop_trial_with_the_manager_off(self):
        mac = self.mac()
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=0))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and self.trial(mac)['startedAt']))
        self.assertIsNone(self.trial(mac)['until'])
        mac.run(5 * 3600)
        self.assertEqual(self.serving(mac), [QWEN], 'an until-I-stop trial ended by itself')
        request = str(uuid.uuid4())
        self.end_now(mac, 'phone', request)
        self.end_now(mac, 'phone', request)  # a lost reply, sent again: answered, not repeated
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home]))
        self.assertEqual(self.state(mac)['lastManualTrial']['endReason'], 'you ended it')
        with self.assertRaises(ValueError) as none:
            self.end_now(mac)
        self.assertEqual(str(none.exception), 'No trial is running.')

    def test_go_back_now_while_the_trial_switch_runs_goes_back_when_it_lands(self):
        mac = self.mac()
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=2))
        self.end_now(mac)
        self.assertTrue(self.trial(mac)['ended'])
        self.assertTrue(mac.run(2 * HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and self.trial(mac) is None))

    def test_a_plain_switch_during_the_trial_ends_it_and_the_manager_coming_on_voids_it(self):
        mac = self.mac()
        self.assertIsNone(self.select(mac, QWEN, trialHours=4))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and self.trial(mac)['startedAt']))
        self.assertIsNone(self.select(mac, GPT))  # "Switch (stay)": no trial any more
        self.assertIsNone(self.trial(mac))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [GPT]))
        mac.run(5 * 3600)
        self.assertEqual(self.serving(mac), [GPT])
        self.assertIsNone(self.select(mac, QWEN, trialHours=1))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and self.trial(mac)['startedAt']))
        self.manager_on(mac)  # the Manager takes over: its own home and moves, no stray return
        mac.run(60)
        self.assertIsNone(self.trial(mac))


class OffModeTrialEdgeTests(Harness):
    """Adversary (engine side, Oct 6): the Manager-off trial's edges."""

    def trial(self, mac):
        return self.state(mac).get('manualTrial')

    def test_a_trial_is_refused_while_darkbloom_serves_several_models(self):
        # The replace path (a pick sent as a Start) never reaches the trial's hook: refused.
        mac = self.mac()
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()
        mac.run(600)
        view = self.autopilot(mac)
        self.turn_off(mac, view)
        self.assertEqual(len(self.serving(mac)), 4)
        self.assertEqual(
            self.select(mac, QWEN, trialHours=2),
            'A trial can’t start while Darkbloom serves several models. '
            'Pick the model without a trial to run only it, then try another.',
        )
        self.assertIsNone(self.trial(mac))
        self.assertIsNone(self.select(mac, QWEN))  # a plain switch still replaces the list
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN]))

    def test_the_trial_is_over_where_it_is_when_home_cannot_be_loaded(self):
        mac = self.mac()
        starts = self.starts(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=1))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and self.trial(mac)['startedAt']))
        until = self.trial(mac)['until']
        db = mac.darkbloom
        db.downloaded = [m for m in db.downloaded if m.id != home]  # home deleted meanwhile
        mac.refresh_ui()
        mac.run(until - mac.clock.now + 120)
        self.assertIsNone(self.trial(mac))
        state = self.state(mac)
        result = state['manualResult']
        self.assertEqual(result['status'], 'failed')
        self.assertIn('is over', result['detail'])
        self.assertIn('can’t be loaded now', result['detail'])
        self.assertIsNone(state.get('requestedModel'))
        self.assertEqual(self.serving(mac), [QWEN])
        self.assertEqual(len(starts), 1)  # nothing queued, nothing sent
        self.assertEqual([e[1] for e in mac.events(['trial-over'])], ['trial-over'])
        mac.run(600)
        self.assertEqual(mac.app.status, 'observing')
        self.assertIsNone(self.select(mac, GPT))  # picks work again

    def test_a_restart_while_the_return_is_queued_still_goes_back(self):
        import optimizer as optimizer_mod

        mac = self.mac()
        home = self.serving(mac)[0]
        self.assertIsNone(self.select(mac, QWEN, trialHours=1))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and self.trial(mac)['startedAt']))
        until = self.trial(mac)['until']
        mac.run(until - mac.clock.now - 60)
        # The tick that queues the return yields; the next one sends it: catch it queued.
        self.assertTrue(mac.run(600, until=lambda: self.state(mac).get('requestedModel') == home, step=1))
        state = self.state(mac)
        self.assertEqual(state['requestedModel'], home)
        self.assertEqual(state['requestedKind'], 'manual-trial-return')
        self.assertEqual(self.trial(mac)['returnId'], state['requestId'])
        # The return gets the pick's idle/pause logic and the Now countdown reads as ending.
        self.assertIsNotNone(optimizer_mod.manual_pause_at(state))
        self.assertTrue(mac.app.manual_snapshot()['trial']['ended'])
        mac.launch()  # BloomGauge restarts with the return queued: requestedModel is dropped
        self.assertIsNone(self.state(mac).get('requestedModel'))
        self.assertIsNotNone(self.trial(mac))
        self.assertTrue(mac.run(2 * HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and self.trial(mac) is None))
        self.assertEqual(self.state(mac)['lastManualTrial']['model'], QWEN)
        self.assertEqual([e[1] for e in mac.events(['trial-over'])], ['trial-over'])


class OffModeRecoveryTests(Harness):
    def picked(self, mac):
        self.assertIsNone(self.select(mac, QWEN38))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN38] and mac.serving()))
        mac.run(60)

    def test_a_pick_still_short_after_a_minute_goes_back_and_says_why(self):
        """Oct 2 10:38-10:42: Qwen 3.8 picked in Off; Darkbloom dropped it 4 minutes later and
        its reload needed 0.1 GB more than was free; BloomGauge went back to Gemma 9 s later.
        Now it tries once more after a minute (BK Main), then goes back (kept: it keeps earning)
        and says so in one sentence."""
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        self.picked(mac)
        failed = mac.clock.now
        need = self.squeeze(mac, QWEN38, GEMMA)
        mac.run(30)
        self.assertEqual(self.serving(mac), [QWEN38], 'went back before the minute was up')
        self.assertIn('Trying once more at', mac.app.detail)
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [GEMMA] and mac.serving()))
        self.assertLess(mac.clock.now - failed, 6 * 60)
        mac.run(60)
        result = mac.app.manual_snapshot()['selectionResult']
        self.assertTrue(result['recovered'], result)
        self.assertEqual(result['model'], GEMMA)
        self.assertRegex(
            result['detail'],
            r'^.+ couldn’t reload \(needed %.1f GB, [\d.]+ GB free\); (BloomGauge retried once '
            r'after a minute, then|after a minute there still wasn’t enough memory, so BloomGauge) '
            r'went back to .+\.$' % need,
        )
        self.assertEqual(self.retry(mac)['status'], 'failed')
        self.assertEqual(self.purges(mac, failed), [])  # no cleanup without the approved path
        events = [e[3] for e in mac.events(('load-failed',))]
        self.assertTrue(any('couldn’t reload' in e for e in events), events)
        self.assertEqual(self.state(mac)['mode'], 'observe')

    def test_a_pick_short_by_0_1_gb_is_retried_once_then_a_second_failure_goes_back(self):
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        self.picked(mac)
        self.squeeze(mac, QWEN38, GEMMA)
        mac.run(30)
        self.relieve(mac)
        self.assertTrue(mac.run(600, until=lambda: self.retry(mac).get('status') == 'loaded'))
        self.assertTrue(mac.run(120, until=mac.serving))
        self.assertEqual(self.serving(mac), [QWEN38])
        self.assertEqual(self.state(mac)['manualResult']['status'], 'completed')
        mac.run(60)
        second = mac.clock.now
        self.squeeze(mac, QWEN38, GEMMA)
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [GEMMA] and mac.serving()))
        self.assertLess(mac.clock.now - second, 4 * 60, 'waited for a second retry')
        self.assertEqual(self.retry(mac)['status'], 'loaded')  # the one retry; none after it
        loads = [u for u in mac.darkbloom.refusals if u[1] == QWEN38 and u[0] >= second]
        self.assertEqual(len(loads), 1, 'BloomGauge loaded it again after the cap')
        mac.run(60)
        detail = mac.app.manual_snapshot()['selectionResult']['detail']
        self.assertIn('BloomGauge retried once after a minute, then went back to', detail)

    def test_a_pick_far_short_of_memory_goes_back_at_once(self):
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        self.picked(mac)
        failed = mac.clock.now
        self.squeeze(mac, QWEN38, GEMMA, short=2.0)
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [GEMMA] and mac.serving()))
        self.assertEqual(self.retry(mac), {})
        self.assertLess(mac.clock.now - failed, 4 * 60)
        mac.run(60)
        detail = mac.app.manual_snapshot()['selectionResult']['detail']
        self.assertRegex(detail, r'\(needed [\d.]+ GB, [\d.]+ GB free\), so BloomGauge went back to ')


class WordingTests(unittest.TestCase):
    def test_load_failure_sentence(self):
        class O:
            catalog = [
                {'id': 'EigenLabs/Qwen3.8-27B-4bit-mtp', 'display_name': 'Qwen 3.8 27B'},
                {'id': 'gemma-4-26b-qat-4bit', 'display_name': 'Gemma 4 26B'},
            ]

        raw = {
            'last_model_load_error': {
                'model': 'EigenLabs/Qwen3.8-27B-4bit-mtp',
                'message': 'Insufficient memory (24.6 GB free, need 24.7 GB) to load without '
                'evicting resident models',
            }
        }
        self.assertEqual(
            manager.load_failure_text(O(), raw, 'EigenLabs/Qwen3.8-27B-4bit-mtp', 'gemma-4-26b-qat-4bit'),
            'Qwen 3.8 27B couldn’t reload (needed 24.7 GB, 24.6 GB free), so BloomGauge went '
            'back to Gemma 4 26B.',
        )
        self.assertEqual(
            manager.load_failure_text(O(), {}, 'gemma-4-26b-qat-4bit', None, again=False),
            'Gemma 4 26B couldn’t load.',
        )

    def test_a_trial_is_outside_the_kill_switch_and_lessons(self):
        import excursions

        self.assertIn(manager.TRIAL_KIND, excursions.OWN_EXITS)
        row = {'model': QWEN, 'from': GEMMA, 'kind': manager.TRIAL_KIND, 'endCode': 'time-up',
               'startedAt': 0, 'leftAt': 0, 'endedAt': 7200, 'realizedUsdPerHour': 0.001,
               'homeCounterfactualUsdPerHour': 0.05}  # fmt: skip
        self.assertEqual(excursions.lessons([row], 7300), {})
        self.assertEqual(
            excursions.lessons([{**row, 'kind': None}], 7300)[QWEN]['code'], 'time-up'
        )

    def test_trial_end_wording(self):
        trip = {'kind': manager.TRIAL_KIND, 'startedAt': 0, 'maxMinutes': 60}
        self.assertEqual(manager.excursion_end({}, trip, 3600, {}), ('time-up', 'its 1 hour is up'))
        self.assertIsNone(manager.excursion_end({}, {**trip, 'maxMinutes': None}, 10 ** 7, {}))
        self.assertEqual(
            manager.trial_reason(trip, ('time-up', 'its 1 hour is up'), None, 'q', 'g', 3600),
            'The trial of q is over: its 1 hour is up. Returning to g.',
        )



class SwitchAnywayTests(Harness):
    """Andrew, Oct 4 ~17:00: gemma held on BloomGauge's memory estimate, no way past it. "Switch
    anyway" lets Darkbloom's own load check decide; a refusal lands back on the model that was
    serving, once, with no loop (BK Guardian's gate check)."""

    def test_switch_anyway_then_a_darkbloom_refusal_goes_back_once(self):
        mac = self.mac(downloaded=(GEMMA, QWEN, GPT, QWEN38))
        self.assertEqual(self.serving(mac), [GEMMA])
        db = mac.darkbloom
        # Other apps grow until QWEN38 can't load at all (Darkbloom would refuse it too).
        need = MODELS[QWEN38].gb + load_headroom_gb(QWEN38)
        mac.base_used_gb = mac.memory_gb - db.file_cache_gb - db.load_reserve_gb() - (need - 2.0)
        mac.run(60)
        # A plain pick is refused as before; the row says only the estimate holds it.
        self.assertIn('Not enough verified available memory', self.select(mac, QWEN38))
        mac.refresh_ui()
        row = next(m for m in mac.app.manual_snapshot()['models'] if m['id'] == QWEN38)
        self.assertEqual((row['canSwitch'], row['memoryShortOnly']), (False, True))
        self.assertEqual(self.serving(mac), [GEMMA])  # nothing sent
        self.assertIsNone(self.select(mac, QWEN38, memoryOverride=True))
        self.assertEqual(self.state(mac).get('requestedMemoryOverride'), self.state(mac).get('requestId'))
        started = mac.clock.now
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [GEMMA] and mac.serving()
                    and not self.state(mac).get('requestedModel')),
            mac.app.detail,
        )  # fmt: skip
        mac.run(10 * 60)
        self.assertEqual(self.serving(mac), [GEMMA])
        starts = [argv for at, argv in db.commands if at >= started and argv[1:2] == ['start']]
        # The pick was tried (Darkbloom refused it), then one restore, then nothing more.
        self.assertTrue(any(QWEN38 in argv for argv in starts), starts)
        self.assertLessEqual(len(starts), 3, starts)
        self.assertEqual(mac.errors, [])

if __name__ == '__main__':
    unittest.main()
