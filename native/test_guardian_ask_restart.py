""""Restart Darkbloom" from Why not earning? (StallControl.ask_restart): the request goes through
the stall ladder's own restart path and the shared restart budget (Guardian G4), never a command
from the screen. With the Manager on (the guarded switch) and off (Keep this Mac earning's
restore)."""

import tempfile
import threading
import types
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import guardian_budget as gb
import optimizer_control
import stall_recovery as sr
from history import History
from optimizer import Optimizer
from optimizer_store import OptimizerStore
from stall_control import ASK_SECONDS, USER_RESTART_REASON, StallControl
from test_guardian_budget import ACCOUNT, DEVICE, NOW, serving

MODEL = 'gemma'
MANAGER = {'mode': 'demand', 'demandPolicy': {'managerStrategy': 1}}
SCOPE = {'scope': 'manual', 'owner': 'you', 'selection': MODEL}


class AskRestartTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.raw = serving()
        self.o = SimpleNamespace(
            lock=threading.RLock(),
            raw=self.raw,
            state={**MANAGER, 'account': ACCOUNT, 'device': DEVICE},
            store=OptimizerStore(self.h),
            home=self.tmp.name,
            network_health=None,
            detail='',
            last_demand_decision=None,
            tracking=lambda raw, now, cleared=True: {'counting': True},
            dispatch_stall_restart=Mock(return_value=True),
            manager=SimpleNamespace(dispatch=Mock(return_value=True)),
        )
        self.at = NOW  # the budget's clock: the time of the step under test
        self.budget = gb.RestartBudget(self.h, self.o, clock=lambda: self.at, rng=lambda: 1.0)
        self.budget.paid_work = lambda start, end, account: None
        self.budget.awake = lambda start, end: True
        self.budget.health = lambda at, account: None
        self.o.guardian_budget = self.budget
        self.o.guardian_check = types.MethodType(Optimizer.guardian_check, self.o)
        self.control = StallControl(self.o, keychain=lambda: None, route=Mock(), local=Mock())
        self.o.stall = self.control

    def tick(self, now, settings=MANAGER, scope=None):
        live = {'account': ACCOUNT, 'device': DEVICE}
        self.at = now
        return self.control.tick(now, settings, live, self.raw, MODEL, [], {}, scope=scope)

    def ask(self, now, model=MODEL):
        self.at = now
        return self.control.ask_restart(str(uuid.uuid4()), model, now)

    def restarts(self):
        return [a for a in self.budget.state['attempts'] if a.get('action') == 'restart']

    def preflight(self, now):
        """What the guarded switch (or the manager's restore) does before the command."""
        self.at = now
        decision = self.control.confirm_restart(ACCOUNT, DEVICE, self.raw, MODEL, {}, now)
        refused = self.o.guardian_check(
            'stall.restart', 'recovery', 'x', target=MODEL, raw=self.raw, record=True, down=False
        )
        return decision, refused

    def events(self, kind):
        with self.h.lock:
            return [
                tuple(r)
                for r in self.h.db.execute(
                    'SELECT at,detail FROM opt_events WHERE kind=? ORDER BY at', (kind,)
                )
            ]

    def test_allowed_restarts_once_through_the_budget_with_the_manager_on(self):
        self.tick(NOW)  # the ladder looks after this Mac (quiet: nothing to do)
        answer = self.ask(NOW + 5)
        self.assertEqual((answer['ok'], answer['reason']), (True, None))
        self.assertEqual(self.restarts(), [])  # a preview only: nothing counted yet
        self.assertTrue(self.tick(NOW + 15))
        self.o.dispatch_stall_restart.assert_called_once()
        result = self.o.dispatch_stall_restart.call_args[0][-1]
        self.assertEqual((result['step'], result['trigger'], result['reason']),
                         ('restart', 'user', USER_RESTART_REASON))  # fmt: skip
        decision, refused = self.preflight(NOW + 20)
        self.assertIsNone(refused)
        self.assertEqual(decision['stall']['trigger'], 'user')
        self.assertEqual(len(self.restarts()), 1)  # counted once, as an automatic repair
        self.assertEqual(self.restarts()[0]['kind'], 'recovery')
        self.assertEqual(self.events('stall-restart'), [(NOW + 20, USER_RESTART_REASON)])
        # Done: later ticks don't restart again for it.
        self.tick(NOW + 120)
        self.o.dispatch_stall_restart.assert_called_once()
        # The ladder doesn't confirm a restart nobody asked for.
        self.assertIsNone(self.control.confirm_restart(ACCOUNT, DEVICE, self.raw, MODEL, {}, NOW + 130))

    def test_the_budgets_caps_never_hold_it(self):
        # BK Guardian, Oct 5 (beta 54): the restart you ask for is yours, 'manual' in the budget:
        # three automatic restarts in the hour don't refuse it, and it doesn't count in them.
        for at in (NOW - 3000, NOW - 2000, NOW - 1000):
            self.assertTrue(
                self.budget.admit('stall.restart', 'recovery', target=MODEL, now=at)['allowed']
            )
        self.tick(NOW)
        answer = self.ask(NOW + 5)
        self.assertTrue(answer['ok'], answer)
        self.tick(NOW + 15)
        self.o.dispatch_stall_restart.assert_called_once()
        self.assertEqual(self.budget.view(NOW + 20)['hour'], 3)

    def test_the_budget_s_gates_hold_it_too(self):
        # A problem on Darkbloom's side, then a drain: the same gates as any automatic restart.
        self.tick(NOW)
        outage = {'since': NOW - 600, 'scope': 'network', 'key': '*', 'dropPct': 60, 'detail': ''}
        self.o.network_health = SimpleNamespace(outage=lambda now=None, model=None: outage)
        answer = self.ask(NOW + 5)
        self.assertFalse(answer['ok'])
        self.assertIn('doesn’t restart Darkbloom for a problem on Darkbloom’s side', answer['reason'])
        self.o.network_health = None
        self.raw['lifecycle'] = {'outcome': 'draining', 'remaining': 2}
        answer = self.ask(NOW + 10)
        self.assertEqual(
            answer['reason'],
            'Darkbloom is finishing accepted work (draining); BloomGauge waits for it.',
        )
        self.assertEqual(self.restarts(), [])

    def test_the_budget_refusing_at_the_restart_drops_the_request(self):
        self.tick(NOW)
        self.assertTrue(self.ask(NOW + 5)['ok'])
        self.o.dispatch_stall_restart.return_value = False  # its own check refused it this tick
        self.assertFalse(self.tick(NOW + 15))
        self.o.dispatch_stall_restart.return_value = True
        self.tick(NOW + 90)
        self.assertEqual(self.o.dispatch_stall_restart.call_count, 1)  # not retried later

    def test_with_the_manager_off_keep_this_mac_earning_restarts_it(self):
        self.o.state = {'mode': 'observe', 'account': ACCOUNT, 'device': DEVICE}
        manual = {'mode': 'observe'}
        self.tick(NOW, manual, SCOPE)
        self.assertTrue(self.ask(NOW + 5)['ok'])
        self.assertTrue(self.tick(NOW + 15, manual, SCOPE))
        self.o.dispatch_stall_restart.assert_not_called()
        self.o.manager.dispatch.assert_called_once()
        args = self.o.manager.dispatch.call_args[0]
        self.assertEqual((args[1], args[2], args[-1]), (MODEL, 'stall', 'You asked for a restart'))
        decision, refused = self.preflight(NOW + 20)
        self.assertIsNone(refused)
        self.assertEqual(len(self.restarts()), 1)

    def test_nothing_looks_after_the_model_or_it_changed(self):
        # Manual with Keep this Mac earning off: the ladder is inactive, so no restart from here.
        self.tick(NOW, {'mode': 'observe'})
        answer = self.ask(NOW + 5)
        self.assertFalse(answer['ok'])
        self.assertIn('Use Stop and Start in Model controls', answer['reason'])
        self.tick(NOW + 10)
        self.assertFalse(self.ask(NOW + 12, model='gpt-oss-20b')['ok'])
        self.o.state = {**self.o.state, 'pending': {'model': MODEL}}
        self.assertEqual(self.ask(NOW + 14)['reason'], 'BloomGauge is already changing the model.')

    def test_a_request_waits_only_a_few_minutes_and_answers_once_per_id(self):
        self.tick(NOW)
        request = str(uuid.uuid4())
        first = self.control.ask_restart(request, MODEL, NOW + 5)
        self.assertIs(self.control.ask_restart(request, MODEL, NOW + 6), first)
        self.assertIsNotNone(self.control.asked_for(NOW + 5 + ASK_SECONDS, MODEL))
        self.assertIsNone(self.control.asked_for(NOW + 6 + ASK_SECONDS, MODEL))
        self.assertIsNone(self.control.asked_for(NOW + 10, 'gpt-oss-20b'))

    def test_the_control_route_hands_it_to_the_ladder(self):
        import time

        self.raw.update(serving(now=time.time(), started=time.time() - 3600))
        self.tick(time.time())
        self.budget.clock = None
        control = SimpleNamespace(o=self.o, snapshot=lambda: {'mode': 'demand'})
        control.restart_action = types.MethodType(
            optimizer_control.OptimizerControl.restart_action, control
        )
        value = control.restart_action(
            {'action': 'restart-darkbloom', 'requestId': str(uuid.uuid4()), 'model': MODEL}
        )
        self.assertEqual(value['mode'], 'demand')
        self.assertTrue(value['restart']['ok'])
        for bad in (
            {'action': 'restart-darkbloom', 'requestId': 'x', 'model': MODEL},
            {'action': 'restart-darkbloom', 'requestId': str(uuid.uuid4())},
            {'action': 'restart-darkbloom', 'requestId': str(uuid.uuid4()), 'model': MODEL, 'x': 1},
        ):
            with self.assertRaises(ValueError):
                control.restart_action(bad)

    def test_the_notice_points_to_it(self):
        self.assertTrue(
            sr.starved_text('gemma-4-26b-qat-4bit', None).endswith(
                'Restarting Darkbloom often fixes this. You can restart it from Why not earning?'
            )
        )


if __name__ == '__main__':
    unittest.main()
