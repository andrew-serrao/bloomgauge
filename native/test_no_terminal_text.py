"""Users never get Terminal or darkbloom commands (Andrew, Oct 1): no text BloomGauge shows tells
anyone to open Terminal or run a command; it offers an in-app action or plain words. Checked over
the app's Python strings and the page's TypeScript. Docstrings, comments and log lines may name
commands; fake_darkbloom.py prints Darkbloom's own output for tests and isn't BloomGauge's text."""

import ast
from pathlib import Path
import re
import unittest

NATIVE = Path(__file__).resolve().parent
ROOT = NATIVE.parent
COMMAND = re.compile(
    r'\bTerminal\b|`darkbloom\b|\bsudo |curl -fsSL|install\.sh|security add-generic-password'
    r'|\bdarkbloom (?:login|logout|start|stop|status|models|restart|update|autopilot)\b'
)
# "No Terminal needed", "with no Terminal": saying it isn't needed is fine.
NO_TERMINAL = re.compile(r'\b[Nn]o Terminal\b')
SKIP = {'fake_darkbloom.py'}
# Words kept only to recognise what an older build saved (provider_control.endpoint_setup_blocked:
# an On blocked by beta 48 or earlier), never shown.
LEGACY = {('provider_control.py', 'LEGACY_ENDPOINT_FIX')}
LOG_METHODS = {'debug', 'info', 'warning', 'error', 'exception', 'critical', 'log'}


def offending(text):
    return bool(COMMAND.search(NO_TERMINAL.sub('', text)))


def python_strings(path):
    """(line, text) of every string constant in `path` except docstrings, log calls' arguments
    and LEGACY names."""
    tree = ast.parse(path.read_text())
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skip.add(id(first.value))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in LOG_METHODS
        ):
            skip.update(id(n) for arg in node.args for n in ast.walk(arg))
        elif isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and (path.name, t.id) in LEGACY for t in node.targets
        ):
            skip.update(id(n) for n in ast.walk(node.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            yield node.lineno, node.value


def without_comments(source):
    """TypeScript/TSX source without /* */ blocks (JSX's {/* */} too) and // comments."""
    source = re.sub(r'/\*.*?\*/', lambda m: '\n' * m.group().count('\n'), source, flags=re.S)
    return re.sub(r'(^|[\s;,)])//.*$', r'\1', source, flags=re.M)


class NoTerminalTextTests(unittest.TestCase):
    def test_no_python_string_asks_for_terminal_or_a_command(self):
        found = []
        for path in sorted(NATIVE.glob('*.py')):
            if path.name.startswith('test_') or path.name in SKIP:
                continue
            found += [
                '%s:%d: %s' % (path.name, line, text[:120])
                for line, text in python_strings(path)
                if offending(text)
            ]
        self.assertEqual(found, [])

    def test_no_page_text_asks_for_terminal_or_a_command(self):
        files = [
            *sorted((ROOT / 'lib').glob('*.ts')),
            *sorted((ROOT / 'components').rglob('*.tsx')),
            *sorted((ROOT / 'app').glob('*.tsx')),
        ]
        self.assertGreater(len(files), 50)
        found = []
        for path in files:
            for number, line in enumerate(without_comments(path.read_text()).splitlines(), 1):
                if offending(line):
                    found.append('%s:%d: %s' % (path.relative_to(ROOT), number, line.strip()[:120]))
        self.assertEqual(found, [])

    def test_the_check_catches_what_it_should(self):
        for text in (
            'Open Terminal: press ⌘ Space.',
            'Run `darkbloom start` in Terminal and pick one model.',
            'To set it up yourself, run darkbloom login.',
            'curl -fsSL https://api.darkbloom.dev/install.sh | bash',
            'Your manual sudo purge workaround remains available.',
        ):
            self.assertTrue(offending(text), text)
        for text in (
            'No Terminal needed.',
            'BloomGauge can install Darkbloom and sign it in for you, with no Terminal.',
            'Darkbloom restarts once and accepted requests finish first.',
            'Install Darkbloom from darkbloom.dev, then reopen BloomGauge.',
        ):
            self.assertFalse(offending(text), text)
        self.assertEqual(
            without_comments("a = 'https://x'; // run darkbloom start\n/* Terminal */ b"),
            "a = 'https://x'; \n b",
        )


if __name__ == '__main__':
    unittest.main()
