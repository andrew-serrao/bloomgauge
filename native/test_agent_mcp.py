import io
import json
import os
import pathlib
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import agent_mcp
from collector import Collector, Handler, ThreadingHTTPServer


def rpc(*messages):
    out = io.StringIO()
    agent_mcp.main(io.StringIO(''.join(json.dumps(m) + '\n' for m in messages)), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


class ProtocolTests(unittest.TestCase):
    def test_handshake_and_tool_list(self):
        init, listed = rpc(
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'initialize',
                'params': {'protocolVersion': '2025-03-26', 'capabilities': {}},
            },
            {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
        )
        self.assertEqual(init['result']['protocolVersion'], '2025-03-26')
        self.assertEqual(init['result']['serverInfo']['name'], 'bloomgauge')
        tools = listed['result']['tools']
        self.assertEqual(len(tools), len(agent_mcp.TOOLS) + len(agent_mcp.CHANGES))
        reads = {name for name, *_ in agent_mcp.TOOLS}
        for t in tools:
            self.assertEqual(t['annotations']['readOnlyHint'], t['name'] in reads, t['name'])

    def test_the_sandbox_is_read_only_for_the_agent(self):
        reads = {name for name, *_ in agent_mcp.TOOLS}
        self.assertIn('get_sandbox', reads)
        changes = {name for name, *_ in agent_mcp.CHANGES}
        self.assertFalse([n for n in changes if 'sandbox' in n or 'repair' in n])

    def test_unknown_protocol_gets_latest(self):
        (init,) = rpc(
            {
                'jsonrpc': '2.0',
                'id': 1,
                'method': 'initialize',
                'params': {'protocolVersion': '1999-01-01'},
            }
        )
        self.assertEqual(init['result']['protocolVersion'], agent_mcp.PROTOCOLS[0])

    def test_errors(self):
        out = io.StringIO()
        agent_mcp.main(io.StringIO('not json\n\n'), out)
        self.assertEqual(json.loads(out.getvalue())['error']['code'], -32700)
        (missing,) = rpc({'jsonrpc': '2.0', 'id': 3, 'method': 'resources/list'})
        self.assertEqual(missing['error']['code'], -32601)
        (bad,) = rpc(
            {
                'jsonrpc': '2.0',
                'id': 4,
                'method': 'tools/call',
                'params': {'name': 'switch_model', 'arguments': {}},
            }
        )
        self.assertTrue(bad['result']['isError'])

    def test_bad_arguments_are_tool_errors(self):
        for name, args in (
            ('get_earnings', {'days': 0}),
            ('get_earnings', {'days': True}),
            ('get_activity_log', {'limit': 500}),
            ('get_expected_pay', {'models': 'gemma'}),
        ):
            result = agent_mcp.call({'name': name, 'arguments': args})
            self.assertTrue(result['isError'], name)

    def test_only_listed_routes_and_only_get(self):
        with self.assertRaises(ValueError):
            agent_mcp.get('/api/optimizer')
        self.assertNotIn('/api/credits', agent_mcp.ROUTES)
        seen = []

        class Fake:
            def open(self, request, timeout):
                seen.append(request)
                raise OSError('closed')

        with patch.object(agent_mcp.urllib.request, 'build_opener', return_value=Fake()):
            result = agent_mcp.call({'name': 'get_status', 'arguments': {}})
        self.assertTrue(result['isError'])
        self.assertIn('Open the BloomGauge app', result['content'][0]['text'])
        self.assertEqual([r.get_method() for r in seen], ['GET'])
        self.assertTrue(seen[0].full_url.startswith('http://127.0.0.1:'))

    def test_long_answers_are_cut(self):
        body = agent_mcp.text({'x': 'y' * (agent_mcp.MAX_TEXT * 2)})
        self.assertLess(len(body), agent_mcp.MAX_TEXT + 100)
        self.assertTrue(body.endswith('characters]'))

    def test_port_override(self):
        with patch.dict(os.environ, {'BLOOMGAUGE_PORT': '9999'}):
            self.assertEqual(agent_mcp.port(), 9999)
        with patch.dict(os.environ, {'BLOOMGAUGE_PORT': 'nope'}):
            self.assertEqual(agent_mcp.port(), 8765)


class AgainstTheAppTests(unittest.TestCase):
    """Every tool against a real collector: the server must accept each read (no 403)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / 'index.html').write_text('dashboard')
        Handler.collector = Collector(self.root)
        Handler.collector.collect(time.time())
        Handler.static_root = self.root
        Handler.dev = False
        # As in the app: changes need the window's cookie; reads must not.
        Handler.session_token = 'window-only'
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(
            target=self.server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True
        ).start()
        self.env = patch.dict(os.environ, {'BLOOMGAUGE_PORT': str(self.server.server_port)})
        self.env.start()

    def tearDown(self):
        Handler.session_token = ''
        self.env.stop()
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_every_tool_is_answered(self):
        for name, *_ in agent_mcp.TOOLS:
            args = {'models': ['gemma-4-26b']} if name == 'get_expected_pay' else {}
            with patch.object(agent_mcp.time, 'sleep'):
                result = agent_mcp.call({'name': name, 'arguments': args})
            message = result['content'][0]['text']
            if result.get('isError'):
                # A fresh history may have nothing to report; refusals and outages are bugs.
                self.assertNotIn('403', message, name)
                self.assertNotIn('not answering', message, name)
                self.assertNotIn('404', message, name)
            else:
                json.loads(message.split('… [cut')[0]) if '… [cut' not in message else None


if __name__ == '__main__':
    unittest.main()
