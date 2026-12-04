"""Guardian B13: another app on a port Darkbloom uses, or another AI server beside it
(guardian_ports.py). Every lsof run and connect here is a fake: never Andrew's live processes."""

import pathlib
import subprocess
import types
import unittest

import guardian_ports as gp

T0 = 1_790_683_200


def lsof_out(*listeners):
    """lsof -Fpcn output for (pid, name, address) listeners, as lsof 4.91 writes it."""
    lines = []
    for pid, name, address in listeners:
        lines += ['p%d' % pid, 'c' + name, 'f4', 'n' + address]
    return '\n'.join(lines) + '\n'


class FakeRun:
    def __init__(self, returncode=1, stdout='', stderr='', error=None):
        self.result = (returncode, stdout, stderr)
        self.error, self.calls = error, []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return subprocess.CompletedProcess(args, *self.result)


class FakeConnect:
    def __init__(self, open_ports=()):
        self.open, self.calls, self.closed = set(open_ports), [], 0

    def __call__(self, address, timeout=None):
        self.calls.append((address, timeout))
        if address[1] not in self.open:
            raise ConnectionRefusedError(address)
        return types.SimpleNamespace(close=self.close)

    def close(self):
        self.closed += 1


class PureTests(unittest.TestCase):
    def test_parse_lsof_reads_pid_name_and_port(self):
        text = lsof_out((10, 'ollama', '127.0.0.1:11434'), (20, 'LM Studio', '*:1234'))
        text += 'p30\ncPython\nf3\nn[::1]:8000\n'
        self.assertEqual(
            gp.parse_lsof(text),
            [
                {'pid': 10, 'command': 'ollama', 'port': 11434},
                {'pid': 20, 'command': 'LM Studio', 'port': 1234},
                {'pid': 30, 'command': 'Python', 'port': 8000},
            ],
        )
        self.assertEqual(gp.parse_lsof(''), [])
        self.assertEqual(gp.parse_lsof('garbage\nnno-port\n'), [])

    def test_local_endpoint_port_from_the_launch_agent(self):
        base = ['/bin/darkbloom', 'start', '--foreground', '--model', 'm']
        self.assertIsNone(gp.local_endpoint_port(base))
        self.assertIsNone(gp.local_endpoint_port(base + ['--local']))  # this Mac only
        self.assertEqual(gp.local_endpoint_port(base + ['--local-endpoint']), 8000)
        self.assertEqual(
            gp.local_endpoint_port(base + ['--local-endpoint', '--port', '8123']), 8123
        )
        self.assertEqual(gp.local_endpoint_port(base + ['--local-endpoint', '--port=9000']), 9000)
        self.assertIsNone(gp.local_endpoint_port(base + ['--local-endpoint', '--port', 'x']))
        self.assertIsNone(gp.local_endpoint_port(None))

    def test_ports_needed_only_when_darkbloom_runs_and_is_affected(self):
        self.assertEqual(gp.ports_needed(False, 'base_only', 8000), ())
        # Earning: Ollama beside it is nobody's business; the local endpoint still is.
        self.assertEqual(gp.ports_needed(True, 'earning', None), ())
        self.assertEqual(gp.ports_needed(True, 'earning', 8000), (8000,))
        self.assertEqual(gp.ports_needed(True, 'paused', None), ())
        self.assertEqual(gp.ports_needed(True, 'base_only', None), (11434, 1234))
        self.assertEqual(gp.ports_needed(True, 'not_eligible', 8000), (8000, 11434, 1234))
        self.assertEqual(gp.ports_needed(True, None, None), (11434, 1234))  # no verdict
        self.assertEqual(gp.ports_needed(True, 'base_only', 11434), (11434, 1234))

    def test_verdict_code_only_while_fresh(self):
        verdict = types.SimpleNamespace(result={'at': T0, 'verdict': {'code': 'base_only'}})
        self.assertEqual(gp.verdict_code(verdict, T0 + 60), 'base_only')
        self.assertIsNone(gp.verdict_code(verdict, T0 + gp.VERDICT_FRESH + 1))
        self.assertIsNone(gp.verdict_code(None, T0))
        self.assertIsNone(gp.verdict_code(types.SimpleNamespace(result=None), T0))

    def test_conflicts_name_the_app_and_never_darkbloom(self):
        listeners = [
            {'pid': 10, 'command': 'ollama', 'port': 11434},
            {'pid': 20, 'command': 'nginx', 'port': 1234},  # not LM Studio: not counted
        ]
        self.assertEqual(
            gp.conflicts(listeners, [], None),
            [{'code': 'other_ai_app', 'name': 'Ollama', 'port': 11434}],
        )
        # Darkbloom itself on 11434 (a future Ollama-compatible endpoint): by name or pid.
        mine = [{'pid': 5, 'command': 'darkbloom', 'port': 11434}]
        self.assertEqual(gp.conflicts(mine, [], None), [])
        self.assertEqual(
            gp.conflicts([{'pid': 5, 'command': 'provider', 'port': 8000}], [], 8000, (5,)), []
        )
        # Another app on Darkbloom's local endpoint port.
        self.assertEqual(
            gp.conflicts([{'pid': 9, 'command': 'node', 'port': 8000}], [], 8000, (5,)),
            [{'code': 'port_in_use', 'name': 'node', 'port': 8000}],
        )
        # LM Studio on its port; an unnamed listener only lsof couldn't see (another user's).
        self.assertEqual(
            gp.conflicts([{'pid': 20, 'command': 'LM Studio', 'port': 1234}], [11434, 1234], None),
            [
                {'code': 'other_ai_app', 'name': 'LM Studio', 'port': 1234},
                {'code': 'other_ai_app', 'name': 'Ollama', 'port': 11434},
            ],
        )
        self.assertEqual(
            gp.conflicts([], [8000], 8000), [{'code': 'port_in_use', 'name': None, 'port': 8000}]
        )

    def test_app_name_is_short_and_printable(self):
        self.assertEqual(gp.app_name('ollama'), 'Ollama')
        self.assertEqual(gp.app_name('lms'), 'LM Studio')
        self.assertEqual(gp.app_name('x' * 80), 'x' * gp.NAME_LIMIT)
        self.assertEqual(gp.app_name('bad\x00name'), 'badname')
        self.assertIsNone(gp.app_name('  '))
        self.assertIsNone(gp.app_name(None))


class PortCheckTests(unittest.TestCase):
    def check(self, run, connect=None, ports=(11434, 1234), local=None, own=(), now=T0):
        c = gp.PortCheck(run=run, connect=connect or FakeConnect())
        return c, c.check(now, ports, local, own)

    def test_finds_ollama_with_one_bounded_lsof(self):
        run = FakeRun(0, lsof_out((10, 'ollama', '127.0.0.1:11434')))
        connect = FakeConnect()
        _, value = self.check(run, connect)
        self.assertEqual(value['state'], 'found')
        self.assertEqual(
            value['conflicts'], [{'code': 'other_ai_app', 'name': 'Ollama', 'port': 11434}]
        )
        args, kwargs = run.calls[0]
        self.assertEqual(
            args,
            ['/usr/sbin/lsof', '-nP', '-w', '+c', '0', '-iTCP:11434', '-iTCP:1234',
             '-sTCP:LISTEN', '-Fpcn'],
        )  # fmt: skip
        self.assertEqual(kwargs['timeout'], gp.LSOF_TIMEOUT)
        # 1234 wasn't listed: one short loopback connect, refused.
        self.assertEqual(connect.calls, [(('127.0.0.1', 1234), gp.CONNECT_TIMEOUT)])

    def test_nothing_listening_is_clear(self):
        _, value = self.check(FakeRun(1))
        self.assertEqual((value['state'], value['conflicts']), ('clear', []))

    def test_darkbloom_on_its_own_port_is_clear(self):
        run = FakeRun(0, lsof_out((42, 'darkbloom', '127.0.0.1:8000')))
        _, value = self.check(run, ports=(8000,), local=8000, own=(42,))
        self.assertEqual(value['state'], 'clear')
        # By pid alone too (a process name lsof shows differently).
        run = FakeRun(0, lsof_out((42, 'provider', '127.0.0.1:8000')))
        _, value = self.check(run, ports=(8000,), local=8000, own=(42,))
        self.assertEqual(value['state'], 'clear')

    def test_another_users_listener_is_found_unnamed(self):
        _, value = self.check(FakeRun(1), FakeConnect({11434}))
        self.assertEqual(
            value['conflicts'], [{'code': 'other_ai_app', 'name': 'Ollama', 'port': 11434}]
        )

    def test_timeout_missing_or_refused_lsof_reads_as_unknown(self):
        failures = [
            FakeRun(error=subprocess.TimeoutExpired('lsof', gp.LSOF_TIMEOUT)),
            FakeRun(error=FileNotFoundError('lsof')),
            FakeRun(error=PermissionError('lsof')),
            FakeRun(1, '', 'lsof: status error on /dev: Operation not permitted'),
            FakeRun(2),
        ]
        for run in failures:
            connect = FakeConnect({11434})
            _, value = self.check(run, connect)
            self.assertEqual((value['state'], value['conflicts']), ('unknown', []), run.result)
            self.assertEqual(connect.calls, [])  # no guessing from a connect then

    def test_reads_at_most_every_check_seconds_per_set_of_ports(self):
        run = FakeRun(1)
        c, _ = self.check(run)
        c.check(T0 + 60, (11434, 1234))
        self.assertEqual(len(run.calls), 1)
        c.check(T0 + 61, (8000, 11434, 1234), 8000)  # other ports: read again
        self.assertEqual(len(run.calls), 2)
        c.check(T0 + 61 + gp.CHECK_SECONDS, (8000, 11434, 1234), 8000)
        self.assertEqual(len(run.calls), 3)
        self.assertIsNone(c.check(T0, ()))  # nothing needed: nothing runs
        self.assertEqual(len(run.calls), 3)

    def test_never_signals_or_changes_anything(self):
        """Read-only: the only commands are lsof's, and a connect is closed at once."""
        run = FakeRun(0, lsof_out((10, 'ollama', '127.0.0.1:11434')))
        connect = FakeConnect({1234})
        self.check(run, connect)
        self.assertTrue(all(args[0] == gp.LSOF for args, _ in run.calls))
        self.assertEqual(connect.closed, 1)
        source = pathlib.Path(gp.__file__).read_text()
        for word in ('kill', 'launchctl', 'os.remove', 'unlink', '.darkbloom/'):
            self.assertNotIn(word, source.replace('never quits, signals', ''))


if __name__ == '__main__':
    unittest.main()
