"""Beta 59 Control › Now: preview, then ONE Confirm (mode_confirm.py; BK Guardian's checklist A–D).

Against the fake Darkbloom (fake_darkbloom, as test_switch_ux): Confirm commits the mode with its
models and options in one state change and at most one command; the same request ID again is
answered, never sent twice; a refusal changes nothing; a preview (reads only) changes nothing.
A timed Manual run ends where "Then" says, survives an app restart, and never starts a Darkbloom
you stopped or one under Autopilot."""

import copy
import subprocess
import unittest
import uuid
from unittest import mock

import fit_proof
import manager
import mode_confirm
import optimizer
import recommend
from fake_darkbloom import GPT, QWEN, FakeDarkbloom
from test_switch_ux import HOLD_SECONDS, Harness


def watched(state):
    """What a Confirm may change (Guardian diffs state.json, opt_events and the provider pid)."""
    keys = ('mode', 'modeChangedAt', 'manager', 'manualTrial', 'manualSet', 'requestedModel',
            'pending', 'modeConfirms', 'selectionRequests')  # fmt: skip
    return {k: copy.deepcopy(state.get(k)) for k in keys}


class ConfirmHarness(Harness):
    def body(self, mac, mode, request_id=None, **extra):
        """What the page sends on Confirm, from the readings it shows."""
        o = mac.app
        mac.refresh_ui()
        control = o.automatic_control.snapshot()
        body = {
            'action': 'confirm-mode',
            'requestId': request_id or str(uuid.uuid4()),
            'mode': mode,
            'expectedControl': control['controlVersion'],
        }
        if mode == 'manual':
            view = o.manual_snapshot()
            body.update(
                expectedProvider=view['providerControl'].get('version') or '',
                expectedSession=view.get('session') or '',
                verifyRuntime=False,
            )
        body.update(extra)
        return body

    def send(self, mac, body, source='mac'):
        o = mac.app
        return mac.act('confirm', lambda: o.automatic_control.action(body, source))

    def commands(self, mac, since=None):
        return [a for _, a in mac.darkbloom.bloomgauge_commands(since) if a[:1] in (['start'], ['switch'])]

    def pool_without(self, mac, model):
        """The Manager's saved models without `model`: one it doesn't keep (tried by hand)."""
        with mac.app.lock:
            mac.app.state['models'] = [m for m in mac.app.state['models'] if m != model]
            mac.app.save()

    def trial_runs(self, mac, model):
        """A timed Manual run of `model` is under way: it serves and its clock is running."""
        trial = self.state(mac).get('manualTrial') or {}
        return self.serving(mac) == [model] and bool(trial.get('startedAt'))


class ConfirmManualTests(ConfirmHarness):
    def test_manager_to_manual_is_one_request_one_change_one_start(self):
        mac = self.mac()
        self.manager_on(mac)
        starts = self.starts(mac)
        before = len(mac.events())
        body = self.body(mac, 'manual', models=[QWEN])
        self.assertIsNone(self.send(mac, body))
        state = self.state(mac)
        self.assertEqual(state['mode'], 'observe')  # the Manager went off in the same change
        changed = state['modeChangedAt']
        self.assertAlmostEqual(changed, mac.clock.now, delta=5)
        self.assertEqual([r['id'] for r in state['modeConfirms']], [body['requestId']])
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.serving()))
        # The same ID again (a lost reply): answered from its receipt, nothing sent twice.
        reply = mac.app.automatic_control.action(body, 'mac')
        self.assertEqual(reply['confirm']['id'], body['requestId'])
        mac.run(600)
        self.assertEqual(len(starts), 1)
        state = self.state(mac)
        self.assertEqual(state['modeChangedAt'], changed)  # set once
        self.assertEqual(state['mode'], 'observe')
        self.assertFalse(manager.pinned((state.get('manager') or {}).get('home')))  # not a pin
        self.assertGreater(len(mac.events()), before)
        self.assertEqual(mac.errors, [])

    def test_the_same_id_with_another_choice_is_refused(self):
        mac = self.mac()
        body = self.body(mac, 'manual', models=[QWEN])
        self.assertIsNone(self.send(mac, body))
        other = {**body, 'models': [GPT]}
        self.assertIn('already used', self.send(mac, other))

    def test_a_refusal_changes_nothing_and_sends_nothing(self):
        mac = self.mac()
        self.manager_on(mac)
        starts = self.starts(mac)
        before = watched(self.state(mac))
        events = len(mac.events())
        stale = self.body(mac, 'manual', models=[QWEN], expectedControl='old')
        self.assertIn('status changed', self.send(mac, stale))
        unknown = self.body(mac, 'manual', models=['no-such-model'])
        self.assertIsNotNone(self.send(mac, unknown))
        timed_set = self.body(mac, 'manual', models=[QWEN, GPT], runFor=1, then='previous')
        self.assertIn('one model', self.send(mac, timed_set))
        phone = self.body(mac, 'manual', models=[QWEN], runFor=1, then='autopilot')
        self.assertIn('on the Mac', self.send(mac, phone, 'phone'))
        self.assertEqual(watched(self.state(mac)), before)  # nothing half-applied
        self.assertEqual(len(mac.events()), events)
        mac.run(300)
        self.assertEqual(starts, [])
        self.assertEqual(self.state(mac)['mode'], 'demand')

    def test_a_preview_reads_only(self):
        # Tapping a mode on the page reads these and nothing else: no state, event or command.
        mac = self.mac()
        self.manager_on(mac)
        o = mac.app
        mac.refresh_ui()
        before, events = watched(self.state(mac)), len(mac.events())
        commands = len(mac.darkbloom.bloomgauge_commands())
        pid = mac.raw().get('pid')
        for _ in range(3):
            o.automatic_control.snapshot()
            o.manual_snapshot()
            o.manual_snapshot(remote=True)
        self.assertEqual(watched(self.state(mac)), before)
        self.assertEqual(len(mac.events()), events)
        self.assertEqual(len(mac.darkbloom.bloomgauge_commands()), commands)
        self.assertEqual(mac.raw().get('pid'), pid)

    def test_a_set_from_the_manager_starts_once_with_the_manager_off(self):
        mac = self.mac()
        self.manager_on(mac)
        since = mac.clock.now
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[QWEN, GPT])))
        self.assertEqual(self.state(mac)['mode'], 'observe')
        mac.run(HOLD_SECONDS)
        starts = [a for a in self.commands(mac, since) if a[:1] == ['start']]
        self.assertEqual(len(starts), 1)  # both models in one start (this Mac can't hold both)
        self.assertEqual(starts[0].count('--model'), 2)
        self.assertEqual(self.state(mac)['manualResult']['models'], [QWEN, GPT])
        self.assertEqual(self.state(mac)['mode'], 'observe')

    def test_the_model_running_now_restarts_nothing(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        since = mac.clock.now
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[home])))
        mac.run(300)
        self.assertEqual(self.commands(mac, since), [])
        self.assertEqual(self.state(mac)['mode'], 'observe')


class ConfirmManagerTests(ConfirmHarness):
    def test_manual_to_manager_with_a_home_model_lands_in_one_commit(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(mac.ui_off())
        starts = self.starts(mac)
        body = self.body(mac, 'manager', home=QWEN)
        self.assertIsNone(self.send(mac, body))
        state = self.state(mac)
        # On is an intent: the mode and the home land together in its commit, not before.
        self.assertEqual(state['mode'], 'observe')
        self.assertNotEqual(((state.get('manager') or {}).get('home') or {}).get('source'), 'chosen')
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.holding()))
        state = self.state(mac)
        home = state['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN, manager.CHOSEN_SOURCE))
        self.assertFalse(manager.pinned(home))  # a home, never a pin
        self.assertIn('modeChangedAt', state)
        self.assertEqual(len(starts), 1)
        mac.app.automatic_control.action(body, 'mac')  # sent again: answered
        mac.run(600)
        self.assertEqual(len(starts), 1)
        self.assertEqual(self.state(mac)['manager']['home']['model'], QWEN)  # evidence keeps it
        self.assertEqual(mac.errors, [])

    def test_change_model_is_a_trip_never_a_pin(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        starts = self.starts(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', change=QWEN)))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        trip = self.trip(mac)
        self.assertEqual((trip['kind'], trip['target'], trip['from']), (manager.TRIAL_KIND, QWEN, home))
        state = self.state(mac)
        self.assertEqual(state['mode'], 'demand')
        self.assertEqual(state['manager']['home']['model'], home)
        self.assertFalse(manager.pinned(state['manager']['home']))
        self.assertEqual(len(starts), 1)

    def test_change_model_from_manual_turns_the_manager_on_once(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(mac.ui_off())
        starts = self.starts(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', change=QWEN)))
        changed = self.state(mac)['modeChangedAt']
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None))
        state = self.state(mac)
        self.assertEqual(state['mode'], 'demand')
        self.assertEqual(state['modeChangedAt'], changed)
        self.assertEqual(self.trip(mac)['from'], home)
        self.assertEqual(len(starts), 1)

    def test_only_a_new_home_with_the_manager_on(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=QWEN)))
        home = self.state(mac)['manager']['home']
        self.assertEqual((home['model'], home['source']), (QWEN, manager.CHOSEN_SOURCE))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.holding()))
        self.assertIn('Nothing to change', self.send(mac, self.body(mac, 'manager', home=QWEN)))

    def test_run_recommended_lets_go_of_your_pick_and_moves_nothing(self):
        # remove-home-model step 3: the Run select's Recommended
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=QWEN)))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.holding()))
        starts = len(self.starts(mac))
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', follow=True)))
        m = self.state(mac)['manager']
        self.assertFalse(manager.held_home(m.get('home')))
        self.assertTrue(recommend.following(m))
        mac.run(120)
        self.assertEqual(self.serving(mac), [QWEN])  # following starts from what serves
        self.assertEqual(len(self.starts(mac)), starts)
        self.assertIn('both', self.send(mac, self.body(mac, 'manager', follow=True, home=QWEN)))
        self.assertEqual(mac.errors, [])

    def test_run_recommended_turns_the_manager_on(self):
        mac = self.mac()
        self.manager_on(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[QWEN])))
        mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN])
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', follow=True)))
        mac.run(120)
        mac.refresh_ui()
        self.assertEqual(mac.app.automatic_control.snapshot()['automatic']['mode'], 'on')
        self.assertTrue(recommend.following(self.state(mac)['manager']))
        self.assertEqual(self.serving(mac), [QWEN])
        self.assertEqual(mac.errors, [])

    def test_manager_confirm_on_a_pinned_model_keeps_it_as_the_home(self):
        # TerryG, 1.62: the Manager on with the model pinned (an outside change pins it) reads as
        # Manual, so tapping Manager sent no home and got "Nothing to change". Now the pin becomes
        # the Manager's chosen home: nothing restarts and the app reads Manager.
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        with mac.app.lock:
            mac.app.state.setdefault('manager', {})['home'] = manager.pin(home, mac.clock.now, 'external')
            mac.app.save()
        mac.run(60)
        starts = self.starts(mac)
        self.assertTrue(manager.pinned(self.state(mac)['manager']['home']))
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        kept = self.state(mac)['manager']['home']
        self.assertEqual((kept['model'], kept['source']), (home, manager.CHOSEN_SOURCE))
        mac.refresh_ui()
        self.assertFalse(mac.app.automatic_control.snapshot()['manager']['pinned'])
        mac.run(600)
        self.assertEqual(self.serving(mac), [home])
        self.assertEqual(len(starts), len(self.starts(mac)))
        self.assertIn('Nothing to change', self.send(mac, self.body(mac, 'manager')))
        self.assertEqual(mac.errors, [])

    def test_manager_confirm_from_manual_drops_a_pin_left_by_earlier_manager_use(self):
        # 1.64 report (Qwen 3.5 9B): a model kept under the Manager earlier survives Manager off
        # and Manual. Confirm Manager resumed it as a pin, which the app reads as Manual, so the
        # tap looked like it flipped straight back and restarts did not help.
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[QWEN])))
        with mac.app.lock:  # a pin that outlived the Manager's last Off (Manual's own Off drops it)
            mac.app.state.setdefault('manager', {})['home'] = manager.pin(home, mac.clock.now, 'manual')
            mac.app.save()
        mac.run(60)
        self.assertEqual(self.state(mac)['mode'], 'observe')
        self.assertTrue(manager.pinned(self.state(mac)['manager']['home']))
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        mac.run(60)
        # Oct 30: On never turns the old pin into your pick by itself; the Manager runs Recommended.
        kept = self.state(mac)['manager'].get('home') or {}
        self.assertFalse(manager.held_home(kept), kept)
        mac.refresh_ui()
        control = mac.app.automatic_control.snapshot()
        self.assertEqual(control['automatic']['mode'], 'on')
        self.assertFalse(control['manager']['pinned'])
        self.assertEqual(mac.errors, [])

    def test_a_home_outside_the_managers_models_is_refused_up_front(self):
        # BK Guardian (Oct 13): the takeover holds only pool models; say so before anything runs.
        mac = self.mac()
        self.manager_on(mac)
        with mac.app.lock:
            mac.app.state['models'] = [m for m in mac.app.state['models'] if m != QWEN]
            mac.app.save()
        mac.refresh_ui()
        before, starts = watched(self.state(mac)), self.starts(mac)
        refusal = self.send(mac, self.body(mac, 'manager', home=QWEN))
        self.assertEqual(
            refusal,
            '%s isn’t in the Manager’s models. Add it in Manager Switching Rules first.'
            % manager.model_name(mac.app, QWEN),
        )
        self.assertEqual(watched(self.state(mac)), before)
        mac.run(300)
        self.assertEqual(starts, [])

    def test_manager_on_while_a_trial_model_outside_its_models_runs_takes_over_with_the_home(self):
        # Andrew, Oct 15: a timed Manual run of a model that is not in the Manager's saved models,
        # then Manager + Confirm: "The serving model is not in the saved pool" and Confirm stayed
        # off. The Manager takes over from any selection it can't keep (Oct 10): it goes home.
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.pool_without(mac, GPT)
        timed = self.body(mac, 'manual', models=[GPT], runFor=1, then='previous')
        self.assertIsNone(self.send(mac, timed))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trial_runs(mac, GPT)))
        self.assertEqual(self.state(mac)['mode'], 'observe')
        mac.refresh_ui()
        automatic = mac.app.automatic_control.snapshot()['automatic']
        self.assertTrue(automatic['canEnable'], automatic)
        self.assertNotIn('blocker', automatic)
        self.assertEqual(automatic['takeover']['target'], home)
        starts = self.starts(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))  # two clicks: Manager, Confirm
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and mac.holding())
        )
        state = self.state(mac)
        self.assertEqual(state['mode'], 'demand')
        self.assertIsNone(state.get('manualTrial'))  # the Manager is on: no stray return
        self.assertEqual(state['manager']['home']['model'], home)
        mac.run(600)
        self.assertEqual(self.serving(mac), [home])
        self.assertEqual([s[1] for s in starts], [home])  # one start, the Manager's takeover
        self.assertEqual(mac.errors, [])

    def test_the_running_model_is_never_short_of_memory_for_itself(self):
        # QA b6324f57 #7 (Oct 30): "Not enough verified available memory" showed for the model
        # already serving (33.3 GB free, 34.6 GB needed by the estimate).
        # Without a fit proof (fit_proof also lowers the estimate once it has served here).
        with mock.patch.object(fit_proof, 'cap', lambda model, required, now: (required, None)):
            mac = self.mac()
            self.manager_on(mac)
            home = self.serving(mac)[0]
            o = mac.app
            mac.refresh_ui()
            budget = o.selection_budget(home, o.live, o.read_state())
            mac.base_used_gb += budget['afterUnloadGB'] - budget['requiredGB'] + 1.3
            mac.run(30)
            mac.refresh_ui()
            rows = {m['id']: m for m in o.manual_snapshot()['models']}
        self.assertLess(rows[home]['loadBudget']['afterUnloadGB'], rows[home]['loadBudget']['requiredGB'])
        self.assertNotIn('memory', (rows[home].get('switchReason') or '').lower())
        self.assertFalse(rows[home].get('memoryShortOnly'))

    def test_manager_on_from_a_trial_model_waits_for_memory_and_is_not_refused(self):
        # Andrew, Oct 15: going home needed 28.7 GB and 27.4 GB was free once the trial model
        # unloaded (1.3 GB short). The picker says so, as Darkbloom's own load check would; Manager
        # then Confirm is not refused for it: the Manager comes on, says it waits for memory, and
        # goes home once there is room.
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.pool_without(mac, GPT)
        timed = self.body(mac, 'manual', models=[GPT], runFor=1, then='previous')
        self.assertIsNone(self.send(mac, timed))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trial_runs(mac, GPT)))
        o = mac.app
        mac.refresh_ui()
        budget = o.selection_budget(home, o.live, o.read_state())
        mac.base_used_gb += budget['afterUnloadGB'] - budget['requiredGB'] + 1.3  # other apps grew
        mac.run(30)
        mac.refresh_ui()
        row = next(m for m in o.manual_snapshot()['models'] if m['id'] == home)
        self.assertFalse(row['canSwitch'])
        self.assertIn('Not enough verified available memory', row['switchReason'])
        automatic = o.automatic_control.snapshot()['automatic']
        self.assertTrue(automatic['canEnable'], automatic)
        starts = self.starts(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        mac.run(600)
        state = self.state(mac)
        self.assertEqual(state['mode'], 'demand')
        self.assertEqual(state['manager']['takeover']['target'], home)  # still to start
        self.assertEqual(self.serving(mac), [GPT])  # what serves keeps serving meanwhile
        self.assertEqual(starts, [])
        self.assertIn('Not enough free memory', o.detail)
        mac.base_used_gb -= 5  # the memory is back
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and mac.holding())
        )
        self.assertEqual([s[1] for s in starts], [home])
        self.assertNotIn('takeover', self.state(mac)['manager'])
        self.assertEqual(mac.errors, [])

    def first_plan_body(self, mac):
        """Manager + Confirm as the page sends it: a first plan carries its models and policy."""
        control = mac.control_view()
        available = [m['id'] for m in control['models'] if m.get('available')]
        saved = [m for m in control.get('selected') or [] if m in available]
        models = list(dict.fromkeys([control['currentModel']] + (saved or available)))[:16]
        return self.body(
            mac,
            'manager',
            models=models,
            demandPolicy=dict(control['demandPolicy']),
            expectedProvider=control['providerVersion'] or '',
        )

    def test_manager_after_autopilot_is_turned_off_says_to_pick_one_model_first(self):
        # Jason, 1.61.0: Autopilot turned off, then Manager + Confirm. Darkbloom keeps offering
        # Autopilot's whole set until its next start while the launch agent names one model, and
        # the Manager holds one model or a pair. Confirm was accepted, blocked a minute later
        # ("The saved plan, provider or account changed") and Manual said nothing. The refusal now
        # comes with the Confirm, in the card's own words, before anything is saved or started.
        mac = self.mac()
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()
        mac.run(600)
        self.turn_off(mac, self.autopilot(mac))
        mac.run(120)
        self.assertEqual(len(self.serving(mac)), 4)  # Autopilot's set, still offered
        mac.refresh_ui()
        card = mac.app.automatic_control.snapshot()['automatic']
        self.assertFalse(card['canEnable'], card)
        self.assertEqual(card.get('blocker'), {'code': 'wider-list', 'action': 'controller'})
        self.assertIn('Pick one model', card['detail'])
        before, starts = watched(self.state(mac)), self.starts(mac)
        self.assertEqual(self.send(mac, self.first_plan_body(mac)), card['detail'])
        mac.run(600)
        self.assertEqual(watched(self.state(mac)), before)  # nothing half-applied
        self.assertEqual(starts, [])
        self.assertEqual(len(self.serving(mac)), 4)
        # The pick the card asks for, then the same Confirm holds.
        self.assertIsNone(self.select(mac, GPT))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [GPT]))
        mac.refresh_ui()
        self.assertTrue(mac.app.automatic_control.snapshot()['automatic']['canEnable'])
        self.assertIsNone(self.send(mac, self.first_plan_body(mac)))
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        self.assertEqual(self.state(mac)['mode'], 'demand')
        self.assertEqual(self.serving(mac), [GPT])
        self.assertEqual(mac.errors, [])

    def test_change_model_after_autopilot_is_turned_off_is_the_pick_and_goes_through(self):
        # The notice asks for a pick and Change model is one (it replaces the list and turns the
        # Manager on in the same change, as before the notice): only turning the Manager on as it
        # is waits. A reviewer found the first version of the notice refusing both.
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(mac.ui_off())
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()
        mac.run(600)
        self.turn_off(mac, self.autopilot(mac))
        mac.run(120)
        self.assertEqual(len(self.serving(mac)), 4)
        mac.refresh_ui()
        card = mac.app.automatic_control.snapshot()['automatic']
        self.assertEqual(card.get('blocker'), {'code': 'wider-list', 'action': 'controller'})
        self.assertEqual(self.send(mac, self.body(mac, 'manager')), card['detail'])
        # The model the launch agent names counts as what runs: no trip to it (the page doesn't
        # offer it either), so it gets the notice like On does.
        current = mac.app.automatic_control.snapshot()['currentModel']
        self.assertNotEqual(current, QWEN)
        self.assertEqual(self.send(mac, self.body(mac, 'manager', change=current)), card['detail'])
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', change=QWEN)))
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None and self.serving(mac) == [QWEN])
        )
        self.assertEqual(self.state(mac)['mode'], 'demand')
        trip = self.trip(mac)
        self.assertEqual((trip['kind'], trip['target'], trip['from']), (manager.TRIAL_KIND, QWEN, home))
        # Go back returns to the home it left and holds.
        end = {'action': 'end-excursion', 'requestId': str(uuid.uuid4())}
        mac.app.automatic_control.action(end, 'mac')
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is None and mac.holding()))
        self.assertEqual(self.serving(mac), [home])
        self.assertEqual(mac.errors, [])

    def test_change_model_to_the_home_while_away_on_a_trip_goes_back(self):
        # Andrew, Oct 19 (phone): returning to Gemma by picking it in Change model showed no
        # Confirm. The pick equals the home the Manager returns to, so it was dropped as no
        # change; while a trip you can end runs, it is the way back (same end as Go back now).
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', change=QWEN)))
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is not None and self.serving(mac) == [QWEN])
        )
        body = self.body(mac, 'manager', change=home)
        self.assertIsNone(self.send(mac, body))
        self.assertEqual(self.state(mac)['modeConfirms'][-1]['id'], body['requestId'])
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.trip(mac) is None and mac.holding()))
        self.assertEqual(self.serving(mac), [home])
        # The same request again (a lost reply) is answered from its receipt: no second trip end.
        mac.app.automatic_control.action(body, 'mac')
        mac.run(600)
        self.assertEqual(self.serving(mac), [home])
        # Home already runs and no trip: still nothing to change, as before.
        self.assertIn('Nothing to change', self.send(mac, self.body(mac, 'manager')))
        self.assertIn('Nothing to change', self.send(mac, self.body(mac, 'manager', change=home)))
        self.assertEqual(mac.errors, [])

    def test_autopilot_is_its_own_request(self):
        mac = self.mac()
        self.assertIn('own button', self.send(mac, self.body(mac, 'autopilot')))


class TimedManualTests(ConfirmHarness):
    def timed(self, mac, then, hours=1, model=QWEN):
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[model], runFor=hours, then=then)))
        self.assertTrue(
            mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [model] and (self.trial(mac) or {}).get('startedAt'))
        )
        return self.trial(mac)

    def back_on(self, mac, home):
        """`until` for a run that waits for the Mac to serve `home` again (bound per call, so a
        loop can use it)."""
        return lambda: self.serving(mac) == [home] and mac.serving()

    def trial(self, mac):
        return self.state(mac).get('manualTrial')

    def test_back_to_what_ran_before(self):
        mac = self.mac()
        home = self.serving(mac)[0]
        starts = self.starts(mac)
        trial = self.timed(mac, 'previous')
        self.assertEqual((trial['then'], trial['from'], trial['hours']), ('previous', home, 1))
        self.assertEqual(mac.app.automatic_control.snapshot()['manualTrial']['then'], 'previous')
        mac.run(trial['until'] - mac.clock.now - 60)
        self.assertEqual(self.serving(mac), [QWEN])
        self.assertTrue(mac.run(HOLD_SECONDS + 120, until=lambda: self.serving(mac) == [home] and mac.serving()))
        self.assertIsNone(self.trial(mac))
        self.assertEqual(self.state(mac)['lastManualTrial']['endReason'], 'its 1 hour is up')
        self.assertGreaterEqual(self.state(mac)['modeChangedAt'], trial['until'])
        self.assertEqual(self.state(mac)['mode'], 'observe')
        self.assertEqual(len(starts), 2)

    def test_eight_hours_then_the_manager(self):
        mac = self.mac()
        self.manager_on(mac)
        home = self.serving(mac)[0]
        # The Home model chosen in the Manager (kept while Manual runs): where it takes over.
        self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=home)))
        starts = self.starts(mac)
        trial = self.timed(mac, 'manager', hours=8)
        self.assertAlmostEqual(trial['until'] - trial['startedAt'], 8 * 3600)
        self.assertEqual(self.state(mac)['mode'], 'observe')
        mac.run(trial['until'] - mac.clock.now + 30)
        self.assertTrue(mac.run(HOLD_SECONDS + 120, until=lambda: self.state(mac)['mode'] == 'demand'))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [home] and mac.holding()))
        state = self.state(mac)
        self.assertGreaterEqual(state['modeChangedAt'], trial['until'])
        self.assertEqual(state['lastManualTrial']['then'], 'manager')
        self.assertIsNone(self.trial(mac))
        # Two starts: the run, and its end (yours, queued as a pick is: 'manual' in the budget).
        self.assertEqual([s[1] for s in starts], [QWEN, home])
        self.assertEqual(mac.errors, [])

    def test_a_trials_end_goes_where_then_says_in_the_managers_models_or_out(self):
        # Andrew, Oct 15: "End trial" brought Gemma back with the Manager still off. What a trial's
        # end restores is its "Then": the Manager only when you chose it; "Back to what runs now"
        # is the model alone, whatever the mode was before the run. Ended early or out of time, the
        # trial model in the Manager's models or not: the return meets no saved-pool check.
        for then, mode in (('manager', 'demand'), ('previous', 'observe')):
            for outside in (False, True):
                for why in ('you ended it', 'its 1 hour is up'):
                    with self.subTest(then=then, outside=outside, why=why):
                        mac = self.mac()
                        self.manager_on(mac)
                        home = self.serving(mac)[0]
                        self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=home)))
                        if outside:
                            self.pool_without(mac, QWEN)
                        self.timed(mac, then, hours=1)
                        self.assertEqual(self.state(mac)['mode'], 'observe')  # off with the run
                        if why == 'you ended it':
                            mac.run(600)
                            self.assertEqual(self.serving(mac), [QWEN])
                            body = {'action': 'end-excursion', 'requestId': str(uuid.uuid4())}
                            mac.app.automatic_control.action(body, 'mac')
                        self.assertTrue(mac.run(3600 + HOLD_SECONDS, until=self.back_on(mac, home)))
                        mac.run(120)
                        state = self.state(mac)
                        self.assertEqual(state['lastManualTrial']['endReason'], why)
                        self.assertEqual(state['mode'], mode)
                        self.assertEqual(mac.errors, [])

    def test_a_trials_return_waits_for_memory_instead_of_failing(self):
        # The pick queue's memory check (no file-cache credit) holds the return as it holds a pick:
        # 1.3 GB short at the end (Andrew, Oct 15), the trial model keeps serving, the return stays
        # queued, and it goes once there is room. Never a failed return.
        for then, mode in (('manager', 'demand'), ('previous', 'observe')):
            with self.subTest(then=then):
                mac = self.mac()
                self.manager_on(mac)
                home = self.serving(mac)[0]
                self.assertIsNone(self.send(mac, self.body(mac, 'manager', home=home)))
                self.pool_without(mac, QWEN)
                self.timed(mac, then, hours=1)
                o = mac.app
                mac.refresh_ui()
                budget = o.selection_budget(home, o.live, o.read_state())
                mac.base_used_gb += budget['afterUnloadGB'] - budget['requiredGB'] + 1.3
                mac.run(3600 + 600)  # its time is up
                self.assertEqual(self.serving(mac), [QWEN])
                self.assertIn('Not enough available memory', o.detail)
                self.assertTrue(self.trial(mac).get('returnId'))  # its return is queued, not failed
                mac.base_used_gb -= 5
                self.assertTrue(mac.run(HOLD_SECONDS, until=self.back_on(mac, home)))
                mac.run(120)
                state = self.state(mac)
                self.assertEqual(state['lastManualTrial']['endReason'], 'its 1 hour is up')
                self.assertEqual(state['mode'], mode)
                self.assertEqual(mac.errors, [])

    def test_then_the_manager_with_nothing_to_switch_turns_it_on(self):
        mac = self.mac()
        self.manager_on(mac)
        trial = self.timed(mac, 'manager')  # no home of its own yet: it holds what runs
        since = mac.clock.now
        mac.run(trial['until'] - mac.clock.now + 60)
        state = self.state(mac)
        self.assertEqual(state['mode'], 'demand')
        self.assertGreaterEqual(state['modeChangedAt'], trial['until'])
        self.assertEqual(self.commands(mac, since), [])

    def test_the_deadline_survives_an_app_restart(self):
        mac = self.mac()
        home = self.serving(mac)[0]
        trial = self.timed(mac, 'previous', hours=4)
        mac.run(600)
        mac.launch()
        mac.run(120)
        again = self.trial(mac)
        self.assertEqual((again['until'], again['then']), (trial['until'], 'previous'))
        mac.run(trial['until'] - mac.clock.now - 60)
        self.assertEqual(self.serving(mac), [QWEN])
        self.assertTrue(mac.run(HOLD_SECONDS + 120, until=lambda: self.serving(mac) == [home]))

    def test_never_starts_a_darkbloom_you_stopped(self):
        mac = self.mac()
        trial = self.timed(mac, 'previous')
        db = mac.darkbloom
        db.run([str(db.bin), 'stop'])
        since = mac.clock.now
        mac.run(trial['until'] - mac.clock.now + 600)
        self.assertEqual(self.commands(mac, since), [])
        self.assertIsNone(self.trial(mac))
        self.assertIn('stopped', self.state(mac)['manualResult']['detail'])

    def test_never_under_autopilot(self):
        mac = self.mac()
        self.manager_on(mac)
        trial = self.timed(mac, 'manager')
        db = mac.darkbloom
        db.coordinator_autopilot = 'shadow'
        db.enroll()
        mac.run(120)
        since = mac.clock.now
        mac.run(trial['until'] - mac.clock.now + 600)
        self.assertEqual(self.commands(mac, since), [])
        self.assertIsNone(self.trial(mac))
        self.assertEqual(self.state(mac)['mode'], 'observe')  # not the Manager either
        self.assertIn('Autopilot is on', self.state(mac)['manualResult']['detail'])

    def test_then_autopilot_joins_through_its_own_request_once(self):
        mac = self.mac()
        view = self.autopilot(mac)
        action = view.action

        def join_now(*args, **kwargs):
            # The fake Darkbloom steps on this thread: its Join runs to the end here (as
            # Harness.turn_off does), never alongside the next step.
            reply = action(*args, **kwargs)
            if view.worker:
                view.worker.join(60)
            return reply

        view.action = join_now
        mac.app.autopilot_view = view
        trial = self.timed(mac, 'autopilot')
        mac.run(trial['until'] - mac.clock.now + 30)
        mac.run(120)
        joins = [r for r in view.requests if r.get('action') == 'enable']
        self.assertEqual(len(joins), 1, view.requests)
        self.assertIsNone(self.trial(mac))
        self.assertEqual(self.state(mac)['lastManualTrial']['then'], 'autopilot')

    def test_then_autopilot_without_autopilot_is_refused_up_front(self):
        mac = self.mac()
        mac.app.autopilot_view = None
        body = self.body(mac, 'manual', models=[QWEN], runFor=1, then='autopilot')
        self.assertIn('Autopilot', self.send(mac, body))


HELD = {'on': False}
DRAIN = FakeDarkbloom.drain


def held_drain(self, argv, kwargs, deadline, timeout, force=False):
    """A request accepted just before the drain closed admission outlasts it (4 h): real 0.10.0
    then leaves lifecycle timedOut with admission still closed and launchd recovery off."""
    if HELD['on'] and self.proc and not force:
        self.proc.active_until = self.mac.clock.time() + 4 * 3600
    try:
        return DRAIN(self, argv, kwargs, deadline, timeout, force)
    except subprocess.CalledProcessError:
        if self.proc:
            self.proc.lifecycle = {'outcome': 'timedOut', 'remaining': 1 if self.busy(self.proc) else 0}
            self.write_state()
        raise


class HeldRequestTests(ConfirmHarness):
    """Oct 24 (PR #100): the Manager's move to its home failed in Darkbloom's drain behind a long
    request; Manual on the model still serving then sent `start` and drained again behind the
    same request, the Manager's Confirm was refused for it, and the page said Switching at $0."""

    def setUp(self):
        super().setUp()
        # The first pick (Manual on Qwen) is the restart these replays start from; a pick goes by
        # `darkbloom switch` since 1.65 (test_manual_live_switch.py), which leaves the launch
        # settings behind and is repaired another way.
        patch = mock.patch.object(optimizer, 'MANUAL_LIVE_SWITCH', False)
        patch.start()
        self.addCleanup(patch.stop)

    def failed_move(self):
        """Manual on Qwen outside the pool, live switch off; Manager On moves home and the start
        fails in the drain: Qwen still runs one request, admission closed, launchd recovery off."""
        mac = self.mac(version='0.10.0')
        self.manager_on(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[QWEN])))
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.serving()))
        self.pool_without(mac, QWEN)
        with mac.app.lock:
            mac.app.state['liveSwitch'] = {'offUntil': mac.clock.now + 86400}
            mac.app.save()
        mac.run(30)
        patch = mock.patch.object(FakeDarkbloom, 'drain', held_drain)
        patch.start()
        self.addCleanup(patch.stop)
        HELD['on'] = True
        self.addCleanup(HELD.update, on=False)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        self.assertTrue(mac.run(1200, until=lambda: (self.state(mac).get('lastSwitchFailure') or {}).get('stage') == 'start'))
        mac.run(30)
        HELD['on'] = False
        raw = mac.raw()
        self.assertEqual((raw['lifecycle']['outcome'], raw['inference_active']), ('timedOut', True))
        self.assertEqual(self.serving(mac), [QWEN])
        self.assertTrue(mac.darkbloom.disabled)
        return mac

    def end_request(self, mac):
        mac.darkbloom.proc.active_until = mac.clock.now
        mac.darkbloom.write_state()

    def test_manual_on_the_model_serving_sends_nothing_and_reopens_once_the_request_ends(self):
        mac = self.failed_move()
        since = mac.clock.now
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[QWEN])))
        state = self.state(mac)
        self.assertEqual(state['mode'], 'observe')
        self.assertIsNone(state.get('pending'))
        self.assertIsNone(state.get('requestedModel'))
        self.assertFalse(mac.app.worker and mac.app.worker.is_alive())
        self.assertEqual(state['manualResult']['status'], 'queued')
        self.assertRegex(state['manualResult']['detail'], r'Couldn’t switch to .+; Darkbloom reopens on .+ when the current request ends\.')
        # The Manager's Confirm is not refused for an operation now.
        mac.refresh_ui()
        auto = mac.app.automatic_control.snapshot()['automatic']
        self.assertNotEqual((auto.get('blocker') or {}).get('code'), 'operation')
        mac.run(600)
        self.assertEqual(self.commands(mac, since), [])  # nothing while the request runs
        self.end_request(mac)
        self.assertTrue(mac.run(600, until=lambda: not mac.darkbloom.disabled and mac.serving()))
        self.assertEqual([(a[0], a[a.index('--model') + 1]) for a in self.commands(mac, since)], [('start', QWEN)])
        mac.run(600)
        self.assertEqual(len(self.commands(mac, since)), 1)  # once
        state = self.state(mac)
        self.assertEqual((state['mode'], state['manualResult']['status']), ('observe', 'completed'))
        self.assertIsNone(state.get('heldPick'))
        self.assertEqual(mac.raw()['lifecycle']['outcome'], 'serving')

    def test_manager_confirm_is_taken_while_a_pick_waits_on_the_request(self):
        mac = self.failed_move()
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[QWEN])))
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        mac.run(60)
        state = self.state(mac)
        self.assertIsNone(state.get('heldPick'))  # the Manager repairs it from here
        self.assertEqual(state['manualResult']['status'], 'cancelled')

    def test_manual_without_a_pick_reopens_the_model_serving_when_the_request_ends(self):
        mac = self.failed_move()
        since = mac.clock.now
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        self.assertRegex(mac.app.detail, r'^Couldn’t switch to .+; Darkbloom reopens on .+ when the current request ends\.$')
        self.assertEqual(self.commands(mac, since), [])
        self.end_request(mac)
        self.assertTrue(mac.run(900, until=lambda: not mac.darkbloom.disabled and mac.serving()))
        self.assertEqual(self.serving(mac), [QWEN])
        mac.run(600)
        self.assertEqual(len(self.commands(mac, since)), 1)
        self.assertEqual(self.state(mac)['mode'], 'observe')

    def manager_on_behind_the_request(self):
        mac = self.failed_move()
        self.assertIsNone(mac.ui_off())
        mac.run(60)
        since = mac.clock.now
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        return mac, since

    def test_the_manager_repairs_a_failed_drain_once_the_request_ends_not_before(self):
        """Oct 25 (Andrew: "repair restart waits for quiet, 30 min cap"). Before, the Manager sent
        `start` at +640 s and +1445 s behind the same request; each drained, timed out again and
        counted against the restart budget. Now: nothing while the request runs, one start after."""
        mac, since = self.manager_on_behind_the_request()
        mac.run(1500)  # 25 minutes behind the same request
        raw = mac.raw()
        self.assertEqual((raw['lifecycle']['outcome'], raw['inference_active']), ('timedOut', True))
        self.assertEqual(self.commands(mac, since), [])
        self.assertIn('A request is still running', mac.app.detail)
        self.end_request(mac)
        self.assertTrue(mac.run(900, until=lambda: not mac.darkbloom.disabled and mac.serving()))
        mac.run(1200)
        self.assertEqual(len(self.commands(mac, since)), 1)  # exactly one start, after the request

    def test_the_manager_repairs_a_failed_drain_after_30_minutes_if_the_request_runs_on(self):
        mac, since = self.manager_on_behind_the_request()
        mac.run(1500)
        self.assertEqual(self.commands(mac, since), [])
        self.assertTrue(mac.run(600, until=lambda: bool(self.commands(mac, since))))
        self.assertGreaterEqual(mac.clock.now - since, 1500)  # the cap, from the failed start

    def test_a_failure_recorded_by_1_64_0_without_by_still_reopens(self):
        # Review Oct 24: 1.64.0 wrote lastSwitchFailure with no 'by'; a Mac already stuck when
        # 1.64.1 installs is treated as the Manager's move (manager.moved_by_bloomgauge).
        mac = self.failed_move()
        with mac.app.lock:
            mac.app.state['lastSwitchFailure'].pop('by')
            mac.app.save()
        since = mac.clock.now
        self.assertIsNone(mac.ui_off())
        mac.run(120)
        self.assertRegex(mac.app.detail, r'^Couldn’t switch to .+; Darkbloom reopens on .+ when the current request ends\.$')
        self.end_request(mac)
        self.assertTrue(mac.run(900, until=lambda: not mac.darkbloom.disabled and mac.serving()))
        self.assertEqual(len(self.commands(mac, since)), 1)

    def test_the_operation_blocker_names_the_operation_and_the_next_step(self):
        mac = self.mac()
        with mac.app.lock:
            mac.app.state['pending'] = {'kind': 'manual-start', 'model': QWEN, 'requestId': 'r', 'at': mac.clock.now}
            raw = {**mac.app.raw, 'inference_active': True, 'lifecycle': {'outcome': 'draining', 'remaining': 1}}
        import optimizer_control

        text = optimizer_control.operation_text(mac.app, self.state(mac), raw)
        self.assertRegex(text, r'^Your switch to .+ is running\. Darkbloom is finishing a request first and takes no new work until it ends\. Turn the Manager on again when it finishes\.$')
        idle = optimizer_control.operation_text(mac.app, {'requestedModel': QWEN, 'requestedKind': 'manual'}, {})
        self.assertRegex(idle, r'^Your switch to .+ is running\. Turn the Manager on again when it finishes\.$')
        for kind in ('restore', 'manual-recovery'):
            restore = optimizer_control.operation_text(mac.app, {'requestedModel': QWEN, 'requestedKind': kind}, {})
            self.assertRegex(restore, r'^BloomGauge is switching to .+\. Turn the Manager on again')


class OnReadinessTests(ConfirmHarness):
    """Oct 24 (Andrew's Mac, 1.64): Manual on a model in the Manager's pool, Darkbloom online,
    serving and busy; Manager + Confirm was accepted, then waited on a readiness refusal until the
    600 s On limit blocked it with 'timeout' and the mode read Manual again. Online and serving,
    the Manager turns on now; a readiness wait never sets the mode back to Manual."""

    failed_move, end_request = HeldRequestTests.failed_move, HeldRequestTests.end_request

    def manual_then_confirm_manager(self, before_confirm):
        mac = self.mac(version='0.10.0')
        self.manager_on(mac)
        self.assertIsNone(self.send(mac, self.body(mac, 'manual', models=[QWEN])))  # in the pool
        self.assertTrue(mac.run(HOLD_SECONDS, until=lambda: self.serving(mac) == [QWEN] and mac.serving()))
        mac.run(120)
        before_confirm(mac)
        mac.darkbloom.proc.active_until = mac.clock.time() + 3600  # a request in flight throughout
        mac.refresh_ui()
        auto = mac.app.automatic_control.snapshot()['automatic']
        self.assertTrue(auto['canEnable'], auto)
        self.assertNotIn('blocker', auto)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        mac.run(660)
        self.assertTrue(mac.raw().get('inference_active'))
        self.assertEqual(self.serving(mac), [QWEN])
        mac.refresh_ui()
        auto = mac.app.automatic_control.snapshot()['automatic']
        op = mac.app.automatic_control.operation or {}
        self.assertNotEqual((auto.get('blocker') or {}).get('code'), 'timeout', op.get('detail'))
        self.assertEqual(auto['mode'], 'on', auto)
        self.assertEqual(self.state(mac)['mode'], 'demand')
        return mac

    def test_launch_agent_disabled_while_serving(self):
        def disable(mac):
            mac.darkbloom.disabled = True

        mac = self.manual_then_confirm_manager(disable)
        self.end_request(mac)
        mac.run(1800)
        self.assertEqual(self.serving(mac), [QWEN])
        self.assertFalse(mac.darkbloom.disabled)  # launchd restarts it on a crash again
        self.assertEqual(self.state(mac)['mode'], 'demand')

    def test_roster_identity_stale_while_serving(self):
        def roster_down(mac):
            real = mac.network.fetch

            def fetch(path):
                if path == '/v1/providers/attestation':
                    raise OSError('roster unavailable')
                return real(path)

            mac.network.fetch = fetch
            mac.run(200)  # past the roster's 180 s freshness

        self.manual_then_confirm_manager(roster_down)

    def test_the_manager_turns_on_after_a_failed_move_and_restarts_darkbloom_on_crash_again(self):
        mac = self.failed_move()
        self.assertIsNone(mac.ui_off())  # Manual, as on Andrew's Mac
        mac.run(60)
        self.assertIsNone(self.send(mac, self.body(mac, 'manager')))
        self.assertTrue(mac.run(120, until=lambda: self.state(mac)['mode'] == 'demand'))
        self.end_request(mac)
        self.assertTrue(mac.run(1800, until=lambda: not mac.darkbloom.disabled and mac.serving()))
        self.assertEqual(self.state(mac)['mode'], 'demand')

class ShapeTests(unittest.TestCase):
    def base(self, **extra):
        return {
            'action': 'confirm-mode',
            'requestId': str(uuid.uuid4()),
            'mode': 'manual',
            'expectedControl': 'v',
            'expectedProvider': 'p',
            'expectedSession': 's',
            'verifyRuntime': False,
            'models': ['a'],
            **extra,
        }

    def test_shapes(self):
        mode_confirm.validate(self.base())
        mode_confirm.validate(self.base(runFor=8, then='manager'))
        for bad in (
            self.base(runFor=2, then='previous'),
            self.base(runFor=1),
            self.base(then='previous'),
            self.base(models=[]),
            self.base(models=['a', 'a']),
            self.base(extra=1),
            self.base(requestId='x'),
            {**self.base(), 'mode': 'manager', 'change': 7},
            {k: v for k, v in self.base(mode='manager', follow='yes').items() if k in mode_confirm.MANAGER_KEYS},
        ):
            with self.assertRaises(ValueError):
                mode_confirm.validate(bad)


if __name__ == '__main__':
    unittest.main()
