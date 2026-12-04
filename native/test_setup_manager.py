"""Setup's pre-ticked "Manager on" line (Andrew, Sep 30): on at Agree when Darkbloom runs with
a model, else the first time the Mac serves; unticked means nothing."""

import json
import tempfile
import unittest
from unittest import mock

import setup_manager
from collector import Collector
from fake_darkbloom import GEMMA, GPT, QWEN, user_mac
from history import History
from setup_manager import KEY, SetupManager, automatic_request
import test_remote

VIEW = {
    'at': 100,
    'controlVersion': 'v1',
    'providerVersion': 'p1',
    'currentModel': GEMMA,
    'firstPlan': True,
    'selected': [],
    'models': [
        {'id': GEMMA, 'available': True},
        {'id': QWEN, 'available': True},
        {'id': GPT, 'available': False},
    ],
    'demandPolicy': {'minimumRunMinutes': 60},
    'automatic': {'mode': 'manual', 'canEnable': True},
}


class FakeControl:
    """optimizer_control's snapshot()/action() and the optimizer's chosen_at."""

    def __init__(self, view=VIEW, refuse=None):
        self.view, self.refuse, self.sent = json.loads(json.dumps(view)), refuse, []
        self.o = type('Optimizer', (), {'chosen_at': None})()

    def snapshot(self):
        return json.loads(json.dumps(self.view))

    def action(self, data, source):
        if self.refuse:
            raise ValueError(self.refuse)
        self.sent.append((data, source))
        return self.snapshot()


class RequestTests(unittest.TestCase):
    def test_the_optimizers_own_manager_on_request_with_the_allowed_models(self):
        request = automatic_request(VIEW, 'id-1')
        self.assertEqual(
            request,
            {
                'action': 'set-automatic',
                'enabled': True,
                'requestId': 'id-1',
                'expectedControl': 'v1',
                'expectedProvider': 'p1',
                # Every available model, the current one first: not only the current model.
                'models': [GEMMA, QWEN],
                'demandPolicy': {'minimumRunMinutes': 60, 'managerStrategy': 1},
            },
        )
        saved = automatic_request({**VIEW, 'selected': [QWEN, GPT]}, 'id-2')
        self.assertEqual(saved['models'], [GEMMA, QWEN])  # a saved selection, if still allowed
        later = automatic_request({**VIEW, 'firstPlan': False, 'providerVersion': None}, 'id-3')
        self.assertEqual(set(later), {'action', 'enabled', 'requestId', 'expectedControl'})


class ChoiceTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.control = FakeControl()
        self.sm = SetupManager(self.h, self.control)

    def tearDown(self):
        self.h.close()

    def test_on_at_agree_when_darkbloom_runs_with_a_model(self):
        self.sm.choose(True, running=True, now=1000)
        self.assertEqual(self.sm.tick(1000, running=True, served=False), 'sent')
        [(request, source)] = self.control.sent
        self.assertEqual(
            (request['action'], request['enabled'], source), ('set-automatic', True, 'mac')
        )
        self.assertEqual(request['models'], [GEMMA, QWEN])
        self.assertEqual(self.h.cache(KEY)['status'], 'sent')
        # Sent once only.
        self.sm.tick(2000, running=True, served=True)
        self.assertEqual(len(self.control.sent), 1)

    def test_deferred_until_this_mac_first_serves(self):
        self.sm.choose(True, running=False, now=1000)
        self.assertEqual(self.h.cache(KEY)['when'], 'first-serve')
        self.assertEqual(self.sm.tick(1100, running=False, served=False), 'pending')
        # Darkbloom started but Darkbloom hasn't approved the Mac yet: still waiting.
        self.assertEqual(self.sm.tick(1200, running=True, served=False), 'pending')
        self.assertEqual(self.control.sent, [])
        self.assertEqual(self.sm.tick(1300, running=True, served=True), 'sent')
        self.assertEqual(len(self.control.sent), 1)
        # The choice survives a restart of BloomGauge before the first serve.
        other = SetupManager(self.h, FakeControl())
        self.assertEqual(other.state['status'], 'sent')

    def test_saved_across_a_restart_before_the_first_serve(self):
        self.sm.choose(True, running=False, now=1000)
        again = SetupManager(self.h, self.control)
        self.assertEqual(again.tick(2000, running=True, served=True), 'sent')

    def test_unticked_means_nothing(self):
        self.sm.choose(False, running=True, now=1000)
        for served in (False, True):
            self.assertEqual(self.sm.tick(2000, running=True, served=served), 'declined')
        self.assertEqual(self.control.sent, [])
        # A second setup (the page was reloaded) doesn't change the first answer.
        self.sm.choose(True, running=True, now=3000)
        self.assertEqual(self.sm.tick(3000, running=True, served=True), 'declined')
        self.assertEqual(self.control.sent, [])

    def test_a_choice_in_optimizer_before_then_wins(self):
        self.sm.choose(True, running=False, now=1000)
        self.control.o.chosen_at = 1500  # Manual, a pick, or On in Optimizer
        self.assertEqual(self.sm.tick(2000, running=True, served=True), 'superseded')
        self.assertEqual(self.control.sent, [])

    def test_waits_and_retries_while_it_cant_turn_on_yet(self):
        blocked = FakeControl({**VIEW, 'automatic': {'mode': 'manual', 'canEnable': False}})
        sm = SetupManager(self.h, blocked)
        sm.choose(True, running=True, now=1000)
        self.assertEqual(sm.tick(1000, running=True, served=True), 'pending')
        self.assertEqual(blocked.sent, [])
        blocked.view['automatic']['canEnable'] = True
        blocked.refuse = 'The control status changed. Refresh it before trying again.'
        self.assertEqual(sm.tick(1010, running=True, served=True), 'pending')  # retry gap
        self.assertEqual(sm.tick(1100, running=True, served=True), 'pending')  # refused
        blocked.refuse = None
        self.assertEqual(sm.tick(1200, running=True, served=True), 'sent')

    def test_already_on_counts_as_done(self):
        on = FakeControl({**VIEW, 'automatic': {'mode': 'on', 'canEnable': False}})
        sm = SetupManager(self.h, on)
        sm.choose(True, running=True, now=1000)
        self.assertEqual(sm.tick(1000, running=True, served=True), 'sent')
        self.assertEqual(on.sent, [])

    def test_running_means_online_with_a_model(self):
        self.assertTrue(setup_manager.running_with_model({'online': True, 'model': GEMMA}))
        self.assertFalse(setup_manager.running_with_model({'online': True, 'model': ''}))
        self.assertFalse(setup_manager.running_with_model({'online': False, 'model': GEMMA}))
        self.assertFalse(setup_manager.running_with_model(None))


class EndToEndTests(unittest.TestCase):
    """A field user's Mac (fake Darkbloom), BloomGauge's real Optimizer and control path."""

    def test_on_at_agree_holds_the_best_model_through_the_optimizers_own_path(self):
        from test_bug_matrix import HOLD_SECONDS

        mac = user_mac()
        self.addCleanup(mac.stop)
        mac.launch()
        mac.run(120)
        sm = SetupManager(mac.app.h, mac.app.automatic_control)
        mac.refresh_ui()
        sm.choose(True, running=True, now=mac.clock.now)
        self.assertEqual(sm.tick(mac.clock.now, running=True, served=True), 'sent')
        mac.join()
        self.assertTrue(mac.run(HOLD_SECONDS, until=mac.holding))
        with mac.app.lock:
            state = mac.app.state
            self.assertEqual(state['mode'], 'demand')
            self.assertGreater(len(state['models']), 1)  # the allowed set, not only the current


class SetupHTTPTests(unittest.TestCase):
    setUp = test_remote.RemoteHTTPTests.setUp
    tearDown = test_remote.RemoteHTTPTests.tearDown
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def complete(self, body):
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'setup'}
        with self.read(self.local, '/api/setup', headers, json.dumps(body).encode()) as response:
            return json.load(response)

    def test_agree_saves_the_manager_choice(self):
        collector = self.local.RequestHandlerClass.collector
        body = {'action': 'complete', 'understood': True, 'manager': True}
        self.assertTrue(self.complete(body)['completed'])
        self.assertEqual(collector.history.cache(KEY)['status'], 'pending')

    def test_an_older_page_without_the_line_still_completes_and_chooses_nothing(self):
        collector = self.local.RequestHandlerClass.collector
        self.assertTrue(self.complete({'action': 'complete', 'understood': True})['completed'])
        self.assertEqual(collector.history.cache(KEY)['status'], 'declined')

    def test_the_flag_must_be_a_boolean(self):
        import urllib.error

        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'setup'}
        body = json.dumps({'action': 'complete', 'understood': True, 'manager': 'yes'}).encode()
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.read(self.local, '/api/setup', headers, body)
        self.assertEqual(refused.exception.code, 400)
        collector = self.local.RequestHandlerClass.collector
        self.assertIsNone(collector.history.cache(KEY))


    def test_only_the_setup_preview_says_it_is_one(self):
        # The setup screen's "Agree and set up" then starts nothing (the preview's POST is 403).
        handler = self.local.RequestHandlerClass
        with self.read(self.local, '/api/setup') as response:
            self.assertNotIn('preview', json.load(response))
        handler.setup_preview = True
        try:
            with self.read(self.local, '/api/setup') as response:
                self.assertIs(json.load(response)['preview'], True)
        finally:
            handler.setup_preview = False


class SetupCompleteTests(unittest.TestCase):
    def test_setup_accepts_only_a_boolean_manager_flag(self):
        with tempfile.TemporaryDirectory() as home:
            c = Collector(home=home)
            try:
                for bad in ('yes', 1, None, [], {}):
                    with self.subTest(bad=bad), self.assertRaises(ValueError):
                        c.setup.complete({'action': 'complete', 'understood': True, 'manager': bad})
                self.assertTrue(
                    c.setup.complete({'action': 'complete', 'understood': True, 'manager': False})[
                        'completed'
                    ]
                )
            finally:
                c.close()
                c.history.close()

    def test_the_preview_saves_the_choice_but_never_acts(self):
        with tempfile.TemporaryDirectory() as home:
            c = Collector(home=home)
            try:
                with mock.patch.object(c.setup_manager, 'tick') as tick:
                    c.setup_manager_choice(True, act=False)
                tick.assert_not_called()
                self.assertEqual(c.history.cache(KEY)['status'], 'pending')
            finally:
                c.close()
                c.history.close()


if __name__ == '__main__':
    unittest.main()
