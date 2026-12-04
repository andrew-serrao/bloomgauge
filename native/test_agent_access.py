import http.client
import json
import os
import pathlib
import stat
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import agent_access
import agent_mcp
from collector import Collector, Handler, ThreadingHTTPServer


class LimitTests(unittest.TestCase):
    def test_key_file_and_off(self):
        with tempfile.TemporaryDirectory() as folder:
            access = agent_access.AgentAccess(folder)
            self.assertEqual(access.view()['enabled'], False)
            access.set_enabled(True)
            path = pathlib.Path(folder) / agent_access.KEY_FILE
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            key = path.read_text().strip()
            self.assertTrue(access.matches(key))
            self.assertFalse(access.matches(key[:-1] + ('a' if key[-1] != 'a' else 'b')))
            self.assertNotIn(key, json.dumps(access.view()))
            # A new launch reads the same key; turning it off forgets it at once.
            self.assertTrue(agent_access.AgentAccess(folder).matches(key))
            access.set_enabled(False)
            self.assertFalse(path.exists())
            self.assertFalse(access.matches(key))
            self.assertFalse(agent_access.AgentAccess(None).view()['enabled'])

    def test_hourly_limits(self):
        access = agent_access.AgentAccess(None)
        self.assertTrue(access.admit('change-model', 0))
        self.assertTrue(access.admit('restart', 10))
        self.assertFalse(access.admit('change-model', 20))  # 2 switches or restarts an hour
        self.assertTrue(access.admit(None, 20))  # a refresh changes nothing
        for t in range(agent_access.SETTINGS_PER_HOUR):
            self.assertTrue(access.admit('manager', 30 + t))
        self.assertFalse(access.admit('follow', 40))
        self.assertTrue(access.admit('change-model', 3601))

    def test_refund_and_reset_time(self):
        access = agent_access.AgentAccess(None)
        first = access.admit('change-model', 0)
        access.admit('restart', 600)
        self.assertIsNone(access.admit('change-model', 900))
        self.assertEqual(access.resets_in('change-model', 900), 45)  # the 0 s entry leaves at 3600
        access.refund(first)
        self.assertEqual(access.resets_in('change-model', 900), 55)  # the 600 s one at 4200
        self.assertTrue(access.admit('change-model', 900))
        self.assertEqual(access.resets_in('manager', 900), 0)

    def test_refused(self):
        self.assertTrue(agent_access.refused(400, {'error': 'x'}))
        self.assertTrue(agent_access.refused(409, None))
        self.assertTrue(agent_access.refused(200, {'restart': {'ok': False, 'reason': 'busy'}}))
        self.assertFalse(agent_access.refused(200, {'restart': {'ok': True}}))
        self.assertFalse(agent_access.refused(200, {'mode': 'manual'}))
        self.assertFalse(agent_access.refused(503, {'error': 'x'}))  # a failure still counts


class AgentHTTPTests(unittest.TestCase):
    """Against a real collector with the window's cookie enforced, as in the app."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / 'index.html').write_text('dashboard')
        Handler.collector = Collector(self.root, data_path=self.root / 'history.db')
        Handler.collector.collect(time.time())
        Handler.static_root = self.root
        Handler.dev = False
        Handler.session_token = 'window-only'
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        ).start()
        self.port = self.server.server_port
        self.env = patch.dict(os.environ, {'BLOOMGAUGE_PORT': str(self.port)})
        self.env.start()
        self.events = Mock()
        self.emit = patch.object(agent_access.bloom_events, 'emit', self.events)
        self.emit.start()

    def tearDown(self):
        self.emit.stop()
        Handler.session_token = ''
        self.env.stop()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def send(self, path, body, headers):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=20)
        data = json.dumps(body).encode()
        connection.request(
            'POST',
            path,
            body=data,
            headers={
                'Host': f'127.0.0.1:{self.port}',
                'Content-Type': 'application/json',
                'Content-Length': str(len(data)),
                **headers,
            },
        )
        response = connection.getresponse()
        answer = response.status, json.loads(response.read() or b'{}')
        connection.close()
        return answer

    def turn_on(self, enabled=True):
        return self.send(
            agent_access.PATH,
            {'enabled': enabled},
            {'X-Bloom-Action': 'agent-access', 'Cookie': 'bloom_session=window-only'},
        )

    def agent_calls(self):
        return [c for c in self.events.call_args_list if c.args == ('agent.request',)]

    def key(self):
        return (self.root / agent_access.KEY_FILE).read_text().strip()

    def refresh(self, key, **extra):
        return self.send(
            '/api/optimizer/control',
            {
                'action': 'refresh',
                'requestId': '6f1c1e1e-7f6b-4d1e-9a51-0d5b8a2b9c11',
                'expectedControl': '',
            },
            {'X-Bloom-Action': 'optimizer', 'X-Bloom-Agent': key, **extra},
        )

    def test_off_by_default_and_only_the_window_turns_it_on(self):
        self.assertEqual(agent_mcp.get(agent_access.PATH)['enabled'], False)
        status, answer = self.send(
            agent_access.PATH, {'enabled': True}, {'X-Bloom-Action': 'agent-access'}
        )
        self.assertEqual((status, answer.get('status')), (403, 'session'))
        self.assertEqual(self.turn_on()[0], 200)
        key = self.key()
        # The agent's own key can't turn agents on or off, or reach any other change.
        status, _ = self.send(
            agent_access.PATH,
            {'enabled': False},
            {'X-Bloom-Action': 'agent-access', 'X-Bloom-Agent': key},
        )
        self.assertEqual(status, 403)
        status, _ = self.send(
            '/api/switch-rules', {}, {'X-Bloom-Action': 'switch-rules', 'X-Bloom-Agent': key}
        )
        self.assertEqual(status, 403)
        status, _ = self.send(
            '/api/optimizer/control',
            {'action': 'force-restart-darkbloom', 'requestId': 'x'},
            {'X-Bloom-Action': 'optimizer', 'X-Bloom-Agent': key},
        )
        self.assertEqual(status, 403)
        self.assertEqual(self.agent_calls(), [])

    def test_key_stands_in_for_the_cookie_for_allowed_changes(self):
        self.turn_on()
        key = self.key()
        self.assertNotEqual(self.refresh(key)[0], 403)
        self.assertEqual(self.refresh('wrong' * 10)[0], 403)
        # A browser page always sends Origin; a key never works with one, or with a cookie.
        self.assertEqual(self.refresh(key, Origin=f'http://127.0.0.1:{self.port}')[0], 403)
        self.assertEqual(self.refresh(key, Cookie='bloom_session=nope')[0], 403)
        self.turn_on(False)
        self.assertEqual(self.refresh(key)[0], 403)

    def restart(self, key, n):
        return self.send(
            '/api/optimizer/control',
            {
                'action': 'restart-darkbloom',
                'model': 'gemma-4-26b',
                'requestId': f'6f1c1e1e-7f6b-4d1e-9a51-0d5b8a2b9c2{n}',
            },
            {'X-Bloom-Action': 'optimizer', 'X-Bloom-Agent': key},
        )

    def test_declined_changes_do_not_use_the_limit(self):
        # A bare test Mac declines every restart (restart.ok false): nothing happened, so the
        # hourly limit is given back each time and a third, fourth... ask is still answered (#9).
        self.turn_on()
        key = self.key()
        for n in range(agent_access.CHANGES_PER_HOUR + 2):
            status, answer = self.restart(key, n)
            self.assertEqual(status, 200)
            self.assertIs(answer['restart']['ok'], False)
        self.assertEqual(Handler.collector.agent_access.recent, [])
        self.assertTrue(all(c.kwargs['result'] == 'ok' for c in self.agent_calls()))

    def test_changes_are_logged_and_limited(self):
        self.turn_on()
        key = self.key()
        headers = {'X-Bloom-Action': 'optimizer', 'X-Bloom-Agent': key}
        body = {'action': 'restart-darkbloom', 'model': 'gemma-4-26b'}
        taken = patch.object(agent_access, 'refused', return_value=False)  # as if each was taken
        taken.start()
        self.addCleanup(taken.stop)
        for n in range(agent_access.CHANGES_PER_HOUR):
            status, _ = self.send(
                '/api/optimizer/control',
                {**body, 'requestId': f'6f1c1e1e-7f6b-4d1e-9a51-0d5b8a2b9c1{n}'},
                headers,
            )
            self.assertNotEqual(status, 403)
        status, answer = self.send(
            '/api/optimizer/control',
            {**body, 'requestId': '6f1c1e1e-7f6b-4d1e-9a51-0d5b8a2b9c19'},
            headers,
        )
        self.assertEqual(status, 429)
        self.assertIn('2 times an hour', answer['error'])
        self.assertIn('Try again in about 60 min', answer['error'])
        self.assertEqual(answer['retryAfterMinutes'], 60)
        calls = self.agent_calls()
        self.assertEqual(len(calls), agent_access.CHANGES_PER_HOUR + 1)
        self.assertEqual(calls[0].kwargs['what'], 'restart')
        self.assertEqual(calls[0].kwargs['model'], 'gemma-4-26b')
        self.assertEqual(calls[-1].kwargs['result'], 'refused')

    def test_window_cookie_path_is_unchanged(self):
        status, _ = self.send(
            '/api/optimizer/control',
            {
                'action': 'refresh',
                'requestId': '6f1c1e1e-7f6b-4d1e-9a51-0d5b8a2b9c11',
                'expectedControl': '',
            },
            {'X-Bloom-Action': 'optimizer', 'Cookie': 'bloom_session=window-only'},
        )
        self.assertNotEqual(status, 403)
        self.assertEqual(self.agent_calls(), [])

    def test_mcp_change_tools(self):
        with patch.object(agent_mcp.time, 'sleep'):
            off = agent_mcp.call({'name': 'set_manager', 'arguments': {'on': False}})
        self.assertTrue(off['isError'])
        self.assertIn('Let your agent make changes', off['content'][0]['text'])
        self.turn_on()
        for name, args in (
            ('set_manager', {'on': False}),
            ('run_recommended', {}),
            ('pick_model', {'model': 'not-a-model'}),
            ('restart_darkbloom', {}),
        ):
            result = agent_mcp.call({'name': name, 'arguments': args})
            text = result['content'][0]['text']
            # A bare test Mac may refuse the change itself; the key must never be refused.
            self.assertNotIn('Let your agent make changes', text, name)
            self.assertNotIn('not answering', text, name)
        self.assertTrue(
            agent_mcp.call({'name': 'pick_model', 'arguments': {'model': 'x', 'trial_hours': 3}})[
                'isError'
            ]
        )
        status = json.loads(
            agent_mcp.call({'name': 'get_status', 'arguments': {}})['content'][0]['text']
        )
        self.assertIs(status['agentChanges'], True)

    def test_pick_model_trial_zero_is_a_plain_pick(self):
        # Schema: "0 or leave out to keep it". Sent as trialHours 0 it was a trial until stopped,
        # refused while Darkbloom serves several models with the Manager off (#9).
        sent = []
        state = {'models': [{'id': 'm1'}], 'providerControl': {'version': 'v'}, 'session': 's'}
        with (
            patch.object(agent_mcp, 'get', return_value=state),
            patch.object(agent_mcp, 'post', side_effect=lambda path, body: sent.append(body) or {}),
        ):
            agent_mcp.pick_model({'model': 'm1', 'trial_hours': 0})
            agent_mcp.pick_model({'model': 'm1'})
            agent_mcp.pick_model({'model': 'm1', 'trial_hours': 2})
        self.assertEqual(['trialHours' in b for b in sent], [False, False, True])
        self.assertEqual(sent[2]['trialHours'], 2)

    def test_mcp_only_posts_its_own_changes(self):
        with self.assertRaises(ValueError):
            agent_mcp.post('/api/optimizer/control', {'action': 'force-restart-darkbloom'})
        with self.assertRaises(ValueError):
            agent_mcp.post('/api/model-control', {'action': 'provider-stop'})
        with self.assertRaises(ValueError):
            agent_mcp.post('/api/switch-rules', {'action': 'save'})


class PhoneTests(unittest.TestCase):
    def test_never_on_the_phone_listener(self):
        handler = Mock()
        handler.collector.agent_access = agent_access.AgentAccess(None)
        handler.collector.agent_access.key = 'k' * 40
        handler.remote_view = True
        handler.setup_preview = False
        handler.path = '/api/optimizer/control'
        handler.headers.get_all.side_effect = lambda name, default=None: (
            ['k' * 40] if name == agent_access.HEADER else ['optimizer']
        )
        self.assertIsNone(agent_access.request(handler))
        handler.remote_view = False
        handler.setup_preview = True
        self.assertIsNone(agent_access.request(handler))


if __name__ == '__main__':
    unittest.main()
