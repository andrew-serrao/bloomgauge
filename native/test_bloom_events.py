"""Event log: the guard decides every value, the report is rebuilt from it, files rotate, and a
hook can never raise or wait."""

import collections
import inspect
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import bloom_events
import bloom_log

NATIVE = Path(__file__).resolve().parent
START = 1_790_000_000.0
LINE = re.compile(
    r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d{4} [a-z]+\.[a-z]+(?: [a-z]+=[A-Za-z0-9._+/-]+)*'
)

# Each of these has one defect that makes it unfit for a log line (an address, an email, a path,
# a key, an id, a second line, a control or non-ASCII character), and carries LEAK, so any trace
# of it anywhere is found with one search.
HOSTILE_TEXT = [
    'LEAK.tail1234.ts.net',
    'LEAK.TAILNET.TS.NET',
    'LEAK@example.com',
    '/Users/LEAK/Library/Application Support/Bloom Dashboard Beta/bloom.db',
    'C:\\Users\\LEAK',
    '~/LEAK/.darkbloom/config.toml',
    'https://LEAK.example.com/pay?token=abc',
    'sk-live-LEAKaB3dE5gH7jK9mN1pQ3sT5vW7yZ9b',
    'LEAKk3Jd9Xa2Lm5Qp8Rt1Vw4Yz7Bc0Ne6Hf',
    'LEAK' + 'x' * 300,
    'LEAK two words',
    'LEAK\n2026-10-24T00:00:00-0500 mode.change from=on to=off why=user-off',
    'LEAK\rcarriage return',
    'LEAK\ttab',
    'LEAK\x00nul',
    'LEAK\x1b[31mescape',
    'LEAK caf\u00e9',
    'LEAK\u202eright-to-left',
]


class Explodes:
    """A value that raises if anything turns it into text, a number or a truth value."""

    def _boom(self, *args, **kwargs):
        raise RuntimeError('the value was used')

    __str__ = __repr__ = __format__ = __int__ = __float__ = __index__ = __bool__ = _boom
    __len__ = _boom


class EvilStr(str):
    """A str that raises if any of its own methods run."""

    def _boom(self, *args, **kwargs):
        raise RuntimeError('a str method ran')

    strip = lower = replace = split = partition = __len__ = __iter__ = __contains__ = _boom


class EvilInt(int):
    """An int that raises if any of its own methods run."""

    def _boom(self, *args, **kwargs):
        raise RuntimeError('an int method ran')

    __int__ = __index__ = __float__ = __lt__ = __gt__ = __le__ = __ge__ = __add__ = _boom


HOSTILE_OBJECTS = [
    Explodes(),
    object(),
    b'LEAK',
    ['LEAK'],
    {'LEAK': 1},
    lambda: 'LEAK',
    float('nan'),
    float('inf'),
    -5,
    10**30,
    True,
]

# The fields of the SPEC table, in line order, and which of them hold a model name.
EVENT_FIELDS = {
    'mode.change': ('from', 'to', 'why'),
    'pick.received': ('model', 'from', 'confirm', 'req'),
    'pick.done': ('model', 'req', 'status', 'why'),
    'op.step': ('step', 'status'),
    'op.wait': ('step', 'waited', 'running', 'waiting', 'admission'),
    'op.blocked': ('code', 'why', 'action'),
    'op.timeout': ('step', 'waited', 'code'),
    'darkbloom.cmd': ('kind', 'model', 'why', 'result', 'seconds'),
    'service.state': ('loaded', 'disabled', 'admission', 'model'),
    'request.watch': ('model', 'running', 'waiting', 'oldest', 'gpu', 'finished', 'admission'),
    'shadow.move': ('from', 'to', 'why', 'gain', 'cost', 'how', 'conf', 'old'),
    'shadow.home': ('model', 'conf', 'agree', 'moves'),
    'nomodel.alert': ('minutes', 'why'),
    'nomodel.clear': ('minutes',),
    'recommend.change': ('model', 'tier', 'home', 'agree'),
    'recommend.hour': ('model', 'serving', 'home', 'agree', 'gain', 'payback'),
    'recommend.follow': ('on',),
    'recommend.move': ('model', 'previous'),
    'recommend.release': ('model',),
    'standard.veto': ('model', 'home', 'why'),
    'manager.decide': ('action', 'from', 'to', 'gate', 'gain', 'weighed', 'quiet'),
    'manager.weigh': ('model', 'pay', 'ratio', 'why'),
    'setup.step': ('step', 'result', 'seconds'),
    'app.action': ('what', 'result', 'seconds'),
    'alert.sent': ('kind', 'where', 'result'),
    'stall.step': ('step', 'model', 'result'),
    'setting.change': ('name', 'result'),
    'control.request': ('what', 'model', 'on', 'from', 'why', 'result'),
    'agent.request': ('what', 'model', 'result'),
    'levels.set': ('result', 'fair', 'good', 'great'),
    'estimate.input': (
        'model',
        'source',
        'window',
        'rate',
        'in',
        'out',
        'inprice',
        'outprice',
        'realize',
        'cents',
    ),
    'estimate.band': ('model', 'low', 'high', 'hours', 'scored'),
    'estimate.shared': ('model', 'live', 'macs', 'loaded', 'hours', 'minutes', 'weight', 'factor'),
    'flag.prompt': ('model', 'ratio', 'minutes'),
    'flag.estgap': ('model', 'ratio', 'minutes'),
    'advice.call': ('kind', 'model', 'other', 'mine', 'theirs', 'chance', 'source', 'held'),
    'advice.grade': ('kind', 'model', 'other', 'result', 'mine', 'theirs', 'net', 'chance'),
    'explore.start': ('model', 'previous', 'mine', 'theirs'),
    'explore.end': ('model', 'previous', 'result', 'minutes'),
    'move.grade': ('kind', 'model', 'other', 'result', 'mine', 'theirs', 'net', 'cost', 'gain', 'source', 'minutes'),
    'manager.choice': ('choice', 'prior', 'model', 'why'),
    'manager.hold': ('model', 'kind', 'minutes', 'count'),
    'sense.shadow': ('model', 'current', 'recommended', 'agree', 'explore', 'weighed'),
    'sense.model': ('model', 'pay', 'base', 'factor', 'load', 'was'),
}
MODEL_FIELD_NAMES = {
    'pick.received': ('model',),
    'pick.done': ('model',),
    'darkbloom.cmd': ('model',),
    'service.state': ('model',),
    'request.watch': ('model',),
    'shadow.move': ('from', 'to'),
    'shadow.home': ('model',),
    'recommend.change': ('model', 'home'),
    'recommend.hour': ('model', 'serving', 'home'),
    'recommend.move': ('model', 'previous'),
    'recommend.release': ('model',),
    'standard.veto': ('model', 'home'),
    'manager.decide': ('from', 'to'),
    'manager.weigh': ('model',),
    'stall.step': ('model',),
    'control.request': ('model',),
    'agent.request': ('model',),
    'estimate.input': ('model',),
    'estimate.band': ('model',),
    'estimate.shared': ('model',),
    'flag.prompt': ('model',),
    'flag.estgap': ('model',),
    'advice.call': ('model', 'other'),
    'advice.grade': ('model', 'other'),
    'explore.start': ('model', 'previous'),
    'explore.end': ('model', 'previous'),
    'move.grade': ('model', 'other'),
    'manager.choice': ('model',),
    'manager.hold': ('model',),
    'sense.shadow': ('model', 'current', 'recommended', 'explore'),
    'sense.model': ('model',),
}
REQUIRED_WHY = (
    'user-on user-off pick pick-done recovery startup blocked auto drain-timeout no-finish-30min '
    'drain-timeout-20min runaway-gemma-20min readiness-timeout operation-interrupted'
).split()
SAMPLE = {
    'model': 'Example-7B',
    'req': '83df8202',
    'count': 2,
    'seconds': 30,
    'minutes': 5,
    'percent': 90,
    'gain': 12,
    'moves': 3,
    'cents': 412,
    'hundredths': 1300,
}


class FakeClock:
    """Seconds since the epoch, moved by hand."""

    def __init__(self):
        self.now = START

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def stamp(seconds):
    return time.strftime('%Y-%m-%dT%H:%M:%S%z', time.localtime(seconds))


def parse_line(line):
    """(event, {field: text}) from one line of events.log."""
    parts = line.split(' ')
    return parts[1], dict(part.split('=', 1) for part in parts[2:])


def good(event):
    """A valid value for every field of `event`."""
    values = {}
    for name, field, kind in bloom_events.FIELDS:
        if name == event:
            words = bloom_events.EVENT_ENUMS[event].get(field)
            values[field] = words[0] if words else SAMPLE[kind]
    return values


class EventLogCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.clock = FakeClock()
        bloom_events.reset(log_dir=self.dir, clock=self.clock)
        self.addCleanup(bloom_events.reset)

    def log_lines(self):
        path = Path(self.dir) / 'events.log'
        return path.read_text().splitlines() if path.exists() else []

    def last(self):
        """(event, {field: text}) of the newest line in events.log."""
        return parse_line(self.log_lines()[-1])

    def everything(self):
        """All the text the module holds or has written: the ring, every log file, the report."""
        parts = list(bloom_events._ring)
        for path in sorted(Path(self.dir).glob('events.log*')):
            parts.append(path.read_text(errors='replace'))
        parts.append(json.dumps(bloom_events.report_events(1000)))
        return '\n'.join(parts)


class GuardTests(EventLogCase):
    def test_hostile_values_in_every_field_never_get_written(self):
        """Every field of every event is fed every hostile value. Nothing of it reaches the
        ring, events.log or the report, no forged line appears, and emit never raises: a coded
        field says 'other', any other field is left out."""
        sent = 0
        for event, field, kind in bloom_events.FIELDS:
            for bad in HOSTILE_TEXT + HOSTILE_OBJECTS:
                fields = good(event)
                fields[field] = bad
                self.assertIsNone(bloom_events.emit(event, **fields))
                sent += 1
                if isinstance(bad, str):
                    written = self.last()[1]
                    if field in bloom_events.EVENT_ENUMS[event] and kind != 'yesno':
                        self.assertEqual(written.get(field), 'other')
                    else:
                        self.assertNotIn(field, written)
        self.assertNotIn('LEAK', self.everything())
        lines = self.log_lines()
        self.assertEqual(len(lines), sent)
        for line in lines:
            self.assertIsNotNone(LINE.fullmatch(line), line)

    def test_hostile_event_names_and_keys_write_nothing(self):
        for event in ['nope', 'mode.change\nFORGED', '', None, 5, ['mode.change'], 'MODE.CHANGE']:
            bloom_events.emit(event, **{'from': 'on', 'to': 'off'})
            self.assertFalse(bloom_events.emit_throttled('k', 60, event, step='drain'))
            self.assertFalse(bloom_events.emit_changed('k', event, step='drain'))
        bloom_events.emit(Explodes(), step='drain')
        self.assertFalse(bloom_events.emit_throttled([], 60, 'op.step', step='drain'))
        self.assertFalse(bloom_events.emit_changed([], 'op.step', step='drain'))
        self.assertEqual(self.log_lines(), [])
        self.assertEqual(bloom_events.report_events(), [])

    def test_str_and_int_subclasses_are_copied_not_trusted(self):
        """A subclass can override anything, so the guard works on exact copies of it."""
        bloom_events.emit(
            EvilStr('op.wait'),
            step=EvilStr('drain'),
            waited=EvilInt(5),
            running=EvilInt(2),
            admission=EvilStr('open'),
        )
        want = {'step': 'drain', 'waited': '5', 'running': '2', 'admission': 'open'}
        self.assertEqual(self.last(), ('op.wait', want))
        bloom_events.emit('pick.received', model=EvilStr('Example-7B'), req=EvilStr('83DF8202'))
        self.assertEqual(self.last(), ('pick.received', {'model': 'Example-7B', 'req': '83df8202'}))

    def test_real_model_names_pass(self):
        names = [
            'Qwen3.5-9B',
            'Gemma-3-12B',
            'Llama-3.1-8B-Instruct',
            'mlx-community/Qwen3.5-9B-4bit',
            'Qwen2.5-1.5B-Instruct',
            'Meta-Llama-3-8B-Instruct-4bit',
            'DeepSeek-R1-Distill-Qwen-7B',
            'Skywork-o1-Open-Llama-3.1-8B',
            'Mistral-7B-Instruct-v0.3',
            'google/gemma-3-27b-it',
            'gpt-oss-20b',
            'Qwen3-Coder-30B-A3B-Instruct',
            'NVIDIA-Nemotron-Nano-9B-v2',
            ('Example-7B-' * 6)[:64],
        ]
        for name in names:
            bloom_events.emit('pick.received', model=name, **{'from': 'mac'})
            self.assertEqual(self.last()[1]['model'], name)
        report = bloom_events.report_events()
        self.assertEqual([item['fields']['model'] for item in report], names[::-1])

    def test_host_names_addresses_and_keys_are_not_model_names(self):
        names = [
            'andrews-mbp.local',
            'host.example.com',
            'my.box.lan',
            'a.b.c',
            '10.0.0.5',
            'mac.home',
            'srv.internal',
            'x.io',
            'x.net',
            'example.org',
            'Andrews-MacBook-Pro.local',
            'Andrews-MBP.localdomain',
            'node1.tail1234.ts.net',
            'NODE.TS.NET',
            'Model-1.2.3.4',
            'sk-abc',
            'sk-live-aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bD1fH',
            'ghp_abc123',
            'xoxb-1234',
            'github_pat_abc',
            'my-secret-7B',
            'password-7B',
            'a' * 20 + '-7B',
            ('Example-7B-' * 7)[:65],
            '123',
            '7-8',
            '-Example',
            '.hidden',
            '/Users/person/models',
            'org/team/Example-7B',
            'org//Example-7B',
            'Example 7B',
        ]
        for name in names:
            with self.subTest(name=name):
                bloom_events.emit('pick.received', model=name, **{'from': 'mac'})
                self.assertNotIn('model', self.last()[1])

    def test_whitespace_around_a_value_is_stripped_not_written(self):
        bloom_events.emit('pick.received', model=' Example-7B\n', **{'from': ' mac\t'})
        self.assertEqual(self.last(), ('pick.received', {'model': 'Example-7B', 'from': 'mac'}))

    def test_a_model_field_never_carries_a_number(self):
        for value in [7, 7.5, 0, True, EvilInt(3), float('inf')]:
            bloom_events.emit('pick.received', model=value, **{'from': 'mac'})
            self.assertEqual(self.last()[1], {'from': 'mac'})
            bloom_events.emit('shadow.move', to=value, why='stuck', **{'from': value})
            self.assertEqual(self.last()[1], {'why': 'stuck'})

    def test_a_coded_value_outside_its_list_becomes_other(self):
        bloom_events.emit('mode.change', **{'from': 'on', 'to': 'sideways', 'why': 'because'})
        self.assertEqual(self.last()[1], {'from': 'on', 'to': 'other', 'why': 'other'})
        bloom_events.emit('mode.change', **{'from': 'off', 'to': 'on', 'why': 'USER_ON'})
        self.assertEqual(self.last()[1]['why'], 'user-on')
        bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off', 'why': ' User-Off '})
        self.assertEqual(self.last()[1]['why'], 'user-off')
        for odd in [7, 1.5, b'on', ['on'], Explodes(), True]:
            bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off', 'why': odd})
            self.assertEqual(self.last()[1]['why'], 'other')
        for empty in [None, '', '   ']:
            bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off', 'why': empty})
            self.assertEqual(self.last()[1], {'from': 'on', 'to': 'off'})

    def test_the_raw_mode_names_count_as_on_and_off(self):
        bloom_events.emit('mode.change', **{'from': 'observe', 'to': 'demand'})
        self.assertEqual(self.last()[1], {'from': 'off', 'to': 'on'})
        bloom_events.emit('mode.change', **{'from': 'combo', 'to': 'observe'})
        self.assertEqual(self.last()[1], {'from': 'on', 'to': 'off'})

    def test_the_list_belongs_to_the_event_and_field_not_the_name(self):
        """from and to are modes in mode.change, a source in pick.received and models in
        shadow.move; why has its own list in shadow.move; a code is only a code of its group."""
        bloom_events.emit('mode.change', **{'from': 'Example-7B', 'to': 'mac'})
        self.assertEqual(self.last()[1], {'from': 'other', 'to': 'other'})
        bloom_events.emit('pick.received', model='Example-7B', **{'from': 'on'})
        self.assertEqual(self.last()[1], {'model': 'Example-7B', 'from': 'other'})
        bloom_events.emit('pick.done', model='Example-7B', status='ok', why='pay-gain')
        self.assertEqual(self.last()[1], {'model': 'Example-7B', 'status': 'other', 'why': 'other'})
        models = {'from': 'Example-7B', 'to': 'Example-9B'}
        bloom_events.emit('shadow.move', why='user-off', **models)
        self.assertEqual(self.last()[1], dict(models, why='other'))
        bloom_events.emit('shadow.move', why='stuck', **{'from': 'andrews-mbp.local', 'to': 'on@x'})
        self.assertEqual(self.last()[1], {'why': 'stuck'})

    def test_numbers_are_whole_and_never_negative(self):
        accepted = [
            (7, '7'),
            (0, '0'),
            (0.0, '0'),
            (1.4, '1'),
            (1.6, '2'),
            ('15', '15'),
            (10**12, '999999'),
            (1e30, '999999'),
            (EvilInt(5), '5'),
        ]
        for number, (value, text) in enumerate(accepted):
            with self.subTest(case=number):
                bloom_events.emit('op.wait', step='drain', waited=value)
                self.assertEqual(self.last()[1]['waited'], text)
        dropped = [
            -1,
            -0.2,
            -5.5,
            True,
            False,
            float('nan'),
            float('inf'),
            float('-inf'),
            '1.5',
            '-3',
            'abc',
            '',
            [],
            object(),
            Explodes(),
        ]
        for number, value in enumerate(dropped):
            with self.subTest(case=number):
                bloom_events.emit('op.wait', step='drain', waited=value)
                self.assertEqual(self.last()[1], {'step': 'drain'})

    def test_each_number_has_its_own_largest_value(self):
        ranges = [
            ('request.watch', 'gpu', 100),
            ('request.watch', 'oldest', 999999),
            ('shadow.move', 'gain', 1000),
            ('shadow.move', 'cost', 10000),
            ('shadow.home', 'moves', 10000),
            ('op.wait', 'running', 999999),
        ]
        for event, field, top in ranges:
            for sent, written in [(top * 3, top), (top, top), (top - 1, top - 1), (-top, None)]:
                fields = good(event)
                fields[field] = sent
                bloom_events.emit(event, **fields)
                want = None if written is None else str(written)
                self.assertEqual(self.last()[1].get(field), want)

    def test_yes_and_no(self):
        accepted = [(True, 'yes'), (False, 'no'), ('yes', 'yes'), ('NO', 'no'), (' Yes ', 'yes')]
        for value, text in accepted + [(1, 'yes'), (0, 'no')]:
            bloom_events.emit('pick.received', model='Example-7B', confirm=value)
            self.assertEqual(self.last()[1]['confirm'], text)
        for value in ['maybe', 'true', 2, -1, 1.0, '', 'LEAK', [], object(), Explodes()]:
            bloom_events.emit('pick.received', model='Example-7B', confirm=value)
            self.assertNotIn('confirm', self.last()[1])

    def test_a_request_id_is_cut_to_eight_characters(self):
        long_id = 'a1b2c3d4e5f60718293a4b5c6d7e8f9012345678'
        cases = [
            ('83DF8202-1111-2222-3333-444455556666', '83df8202'),
            (long_id, 'a1b2c3d4'),
            ('83df8202', '83df8202'),
            ('  83DF8202  ', '83df8202'),
        ]
        for value, text in cases:
            bloom_events.emit('pick.received', model='Example-7B', req=value)
            self.assertEqual(self.last()[1]['req'], text)
        self.assertNotIn(long_id, self.everything())
        dropped = [
            'abc',
            '83df820',
            '83df8202zz',
            'ghijklmn',
            '83df8202/x',
            '83df8202 83df8202',
            '12345678\n9',
            'a' * 65,
            'LEAK',
            '',
            12345678,
        ]
        for value in dropped:
            bloom_events.emit('pick.received', model='Example-7B', req=value)
            self.assertNotIn('req', self.last()[1])

    def test_unlisted_fields_are_dropped_and_the_order_is_fixed(self):
        extras = {'earnings': '12.50', 'account': 'a1', 'from': 'on'}
        bloom_events.emit('mode.change', why='user-off', to='off', **extras)
        self.assertTrue(self.log_lines()[-1].endswith(' mode.change from=on to=off why=user-off'))
        # from is a Python keyword: from_ says the same
        bloom_events.emit('pick.received', model='Example-7B', from_='phone')
        self.assertEqual(self.last()[1]['from'], 'phone')
        bloom_events.emit('pick.received', model='Example-7B', from_='phone', **{'from': 'mac'})
        self.assertEqual(self.last()[1]['from'], 'mac')
        bloom_events.emit('shadow.move', **{'from': 'Example-7B'}, to='Example-9B', price='3')
        self.assertEqual(self.last()[1], {'from': 'Example-7B', 'to': 'Example-9B'})

    def test_shadow_events(self):
        bloom_events.emit(
            'shadow.move',
            why='pay-gain',
            gain=12.6,
            cost=3.4,
            how='live',
            conf='mid',
            old='hold',
            **{'from': 'Qwen3.5-9B', 'to': 'Llama-3.1-8B-Instruct'},
        )
        want = {
            'from': 'Qwen3.5-9B',
            'to': 'Llama-3.1-8B-Instruct',
            'why': 'pay-gain',
            'gain': '13',
            'cost': '3',
            'how': 'live',
            'conf': 'mid',
            'old': 'hold',
        }
        self.assertEqual(self.last(), ('shadow.move', want))
        for why in ['stuck', 'errors', 'hint']:
            bloom_events.emit('shadow.move', why=why)
            self.assertEqual(self.last()[1], {'why': why})
        bloom_events.emit(
            'shadow.move', how='sideways', conf='sure', old='away', gain=1500, cost=20000, gain_=1
        )
        self.assertEqual(
            self.last()[1],
            {'gain': '1000', 'cost': '10000', 'how': 'other', 'conf': 'other', 'old': 'other'},
        )
        bloom_events.emit('shadow.move', how='restart', conf='high', old='same', gain=-3)
        self.assertEqual(self.last()[1], {'how': 'restart', 'conf': 'high', 'old': 'same'})
        bloom_events.emit('shadow.home', model='Gemma-3-12B', conf='high', agree=False, moves=20000)
        want = {'model': 'Gemma-3-12B', 'conf': 'high', 'agree': 'no', 'moves': '10000'}
        self.assertEqual(self.last(), ('shadow.home', want))
        bloom_events.emit('shadow.home', model='andrews-mbp.local', conf='low', agree='yes')
        self.assertEqual(self.last()[1], {'conf': 'low', 'agree': 'yes'})


class ThrottleAndHintTests(EventLogCase):
    def test_a_throttled_event_waits_for_its_interval(self):
        def watch(running):
            return bloom_events.emit_throttled(
                'watch', 300, 'request.watch', model='Example-7B', running=running
            )

        self.assertTrue(watch(1))
        self.clock.advance(299)
        self.assertFalse(watch(2))
        self.clock.advance(2)
        self.assertTrue(watch(3))
        self.assertEqual([parse_line(line)[1]['running'] for line in self.log_lines()], ['1', '3'])
        # another key has its own clock; a refused event does not start one
        self.assertTrue(
            bloom_events.emit_throttled('other', 300, 'request.watch', model='Example-7B')
        )
        self.assertFalse(bloom_events.emit_throttled('fresh', 300, 'no.such.event'))
        self.assertTrue(bloom_events.emit_throttled('fresh', 300, 'op.step', step='drain'))

    def test_a_hostile_interval_means_a_minute(self):
        for interval in ['soon', True, None, [], Explodes()]:
            key = 'k%d' % id(interval)
            self.assertTrue(bloom_events.emit_throttled(key, interval, 'op.step', step='drain'))
            self.assertFalse(bloom_events.emit_throttled(key, interval, 'op.step', step='drain'))
            self.clock.advance(59)
            self.assertFalse(bloom_events.emit_throttled(key, interval, 'op.step', step='drain'))
            self.clock.advance(2)
            self.assertTrue(bloom_events.emit_throttled(key, interval, 'op.step', step='drain'))

    def test_a_change_only_event_waits_for_a_change(self):
        def state(**fields):
            values = {'loaded': True, 'disabled': False, 'admission': 'open', 'model': 'Example-7B'}
            values.update(fields)
            return bloom_events.emit_changed('service', 'service.state', **values)

        self.assertTrue(state())
        self.assertFalse(state())
        self.assertFalse(state(loaded='YES'))  # the same once it is guarded
        self.assertTrue(state(admission='draining'))
        self.assertFalse(state(admission='draining'))
        self.assertTrue(state())  # back to what it was, still a change from the last one
        self.assertTrue(state(model='Example-9B'))
        self.assertTrue(bloom_events.emit_changed('other', 'service.state', loaded=True))
        self.assertEqual(len(self.log_lines()), 5)

    def test_the_tables_stay_bounded(self):
        for number in range(bloom_events.TABLE_MAX * 3):
            bloom_events.emit_throttled('t%d' % number, 600, 'op.step', step='drain')
            bloom_events.emit_changed('c%d' % number, 'op.step', step='drain', status='waiting')
        self.assertLessEqual(len(bloom_events._last), bloom_events.TABLE_MAX)
        self.assertLessEqual(len(bloom_events._seen), bloom_events.TABLE_MAX)
        last = bloom_events.TABLE_MAX * 3 - 1  # the newest keys are still remembered
        self.assertFalse(bloom_events.emit_throttled('t%d' % last, 600, 'op.step', step='drain'))
        self.assertFalse(
            bloom_events.emit_changed('c%d' % last, 'op.step', step='drain', status='waiting')
        )

    def test_a_hint_explains_the_next_mode_change_once(self):
        bloom_events.note_mode('on')
        bloom_events.note_mode('on')
        self.assertEqual(self.log_lines(), [])  # the first look is only recorded
        bloom_events.hint('user-off')
        bloom_events.note_mode('off')
        want = {'from': 'on', 'to': 'off', 'why': 'user-off'}
        self.assertEqual(self.last(), ('mode.change', want))
        bloom_events.note_mode('off')
        self.assertEqual(len(self.log_lines()), 1)
        bloom_events.note_mode('on')  # nobody said why: no why is written
        self.assertEqual(self.last(), ('mode.change', {'from': 'off', 'to': 'on'}))

    def test_a_hint_expires_and_can_be_replaced_or_cleared(self):
        bloom_events.note_mode('on')
        bloom_events.hint('pick')
        self.clock.advance(29)
        bloom_events.note_mode('off')
        self.assertEqual(self.last()[1]['why'], 'pick')
        bloom_events.hint('pick')
        self.clock.advance(31)
        bloom_events.note_mode('on')
        self.assertNotIn('why', self.last()[1])
        bloom_events.hint('pick')
        bloom_events.hint('user-off')
        bloom_events.note_mode('off')
        self.assertEqual(self.last()[1]['why'], 'user-off')
        bloom_events.hint('pick')
        bloom_events.hint(None)
        bloom_events.note_mode('on')
        self.assertNotIn('why', self.last()[1])
        bloom_events.hint('LEAK nonsense')
        bloom_events.note_mode('off')
        self.assertEqual(self.last()[1]['why'], 'other')
        self.assertNotIn('LEAK', self.everything())

    def test_note_mode_takes_the_raw_states_and_ignores_garbage(self):
        bloom_events.note_mode('observe')
        bloom_events.note_mode(None)
        bloom_events.note_mode(5)
        bloom_events.note_mode('')
        bloom_events.note_mode(Explodes())
        self.assertEqual(self.log_lines(), [])
        bloom_events.note_mode('demand')
        self.assertEqual(self.last()[1], {'from': 'off', 'to': 'on'})
        bloom_events.note_mode('week')  # still on
        self.assertEqual(len(self.log_lines()), 1)
        bloom_events.note_mode('LEAK')
        self.assertEqual(self.last()[1], {'from': 'on', 'to': 'other'})
        self.assertNotIn('LEAK', self.everything())

    def test_reset_forgets_events_throttles_hints_and_the_mode(self):
        bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})
        self.assertTrue(bloom_events.emit_throttled('k', 600, 'op.step', step='drain'))
        self.assertTrue(bloom_events.emit_changed('c', 'op.step', step='drain'))
        bloom_events.note_mode('on')
        bloom_events.hint('pick')
        bloom_events.reset(clock=self.clock)
        self.assertEqual(bloom_events.report_events(), [])
        self.assertTrue(bloom_events.emit_throttled('k', 600, 'op.step', step='drain'))
        self.assertTrue(bloom_events.emit_changed('c', 'op.step', step='drain'))
        bloom_events.note_mode('off')  # the first look again: nothing is written
        bloom_events.note_mode('on')
        self.assertNotIn('why', parse_line(bloom_events._ring[-1])[1])
        self.assertEqual(bloom_events.log_path(), '')


class StorageTests(EventLogCase):
    def test_line_format(self):
        bloom_events.emit(
            'pick.received', model='Example-7B', confirm=True, req='83DF8202-1111-2222', from_='mac'
        )
        want = '%s pick.received model=Example-7B from=mac confirm=yes req=83df8202'
        self.assertEqual(self.log_lines(), [want % stamp(START)])
        self.assertEqual(bloom_events.log_path(), str(Path(self.dir) / 'events.log'))

    def test_every_event_round_trips_through_the_report(self):
        for event in bloom_events.EVENTS:
            self.clock.advance(1)
            bloom_events.emit(event, **good(event))
        report = bloom_events.report_events()
        self.assertEqual([item['event'] for item in report], list(bloom_events.EVENTS)[::-1])
        kinds = {(event, field): kind for event, field, kind in bloom_events.FIELDS}
        for item in report:
            self.assertEqual(sorted(item), ['ageSeconds', 'event', 'fields'])
            self.assertEqual(item['fields'], good(item['event']))
            self.assertEqual(list(item['fields']), list(bloom_events.EVENTS[item['event']]))
            for field, value in item['fields'].items():
                kind = kinds[(item['event'], field)]
                self.assertIs(type(value), int if kind in bloom_events.NUMBER_MAX else str)

    def test_ages_count_from_the_clock_or_from_now(self):
        bloom_events.emit('op.step', step='drain', status='waiting')
        self.clock.advance(30)
        bloom_events.emit('op.step', step='readiness', status='waiting')
        self.clock.advance(12)
        self.assertEqual([item['ageSeconds'] for item in bloom_events.report_events()], [12, 42])
        later = self.clock() + 100
        self.assertEqual(
            [item['ageSeconds'] for item in bloom_events.report_events(now=later)], [112, 142]
        )
        for odd in [None, True, float('nan'), float('inf'), 'now', [], Explodes()]:
            ages = [item['ageSeconds'] for item in bloom_events.report_events(now=odd)]
            self.assertEqual(ages, [12, 42])
        self.clock.advance(-1000)  # a clock that went backwards never gives a negative age
        self.assertEqual([item['ageSeconds'] for item in bloom_events.report_events()], [0, 0])

    def test_the_limit(self):
        for number in range(5):
            self.clock.advance(1)
            bloom_events.emit('op.wait', step='drain', waited=number)
        waited = lambda limit: [  # noqa: E731
            item['fields']['waited'] for item in bloom_events.report_events(limit)
        ]
        self.assertEqual(waited(3), [4, 3, 2])
        self.assertEqual(waited(0), [])
        self.assertEqual(waited(-1), [])
        self.assertEqual(waited(10**9), [4, 3, 2, 1, 0])
        self.assertEqual(waited('many'), [4, 3, 2, 1, 0])
        self.assertEqual(waited(True), [4, 3, 2, 1, 0])

    def test_the_ring_is_bounded(self):
        for number in range(bloom_events.RING + 50):
            self.clock.advance(1)
            bloom_events.emit('op.wait', step='drain', waited=number)
        self.assertEqual(len(bloom_events._ring), bloom_events.RING)
        self.assertEqual(len(bloom_events.report_events(1000)), bloom_events.RING + 50)
        self.assertEqual(len(bloom_events.report_events()), 200)

    def test_the_ring_and_the_files_are_merged_without_repeats(self):
        with mock.patch.object(bloom_events, '_ring', collections.deque(maxlen=5)):
            for number in range(12):
                self.clock.advance(1)
                bloom_events.emit('op.wait', step='drain', waited=number)
            waited = [item['fields']['waited'] for item in bloom_events.report_events()]
        self.assertEqual(waited, list(range(11, -1, -1)))

    def test_identical_events_in_one_second_both_count_after_a_restart_too(self):
        for _ in range(2):
            bloom_events.emit('op.step', step='drain', status='waiting')
        self.assertEqual(len(bloom_events.report_events()), 2)
        bloom_events.reset(log_dir=self.dir, clock=self.clock)  # the app restarts: no ring
        self.assertEqual(len(bloom_events.report_events()), 2)
        bloom_events.emit('op.step', step='drain', status='waiting')
        self.assertEqual(len(bloom_events.report_events()), 3)

    def test_rotation_keeps_four_files_and_the_newest_events(self):
        bloom_events.reset(log_dir=self.dir, max_bytes=400, clock=self.clock)
        for number in range(60):
            self.clock.advance(1)
            bloom_events.emit('op.wait', step='drain', waited=number, running=1, admission='open')
        names = sorted(path.name for path in Path(self.dir).glob('events.log*'))
        self.assertEqual(names, ['events.log', 'events.log.1', 'events.log.2', 'events.log.3'])
        for name in names:
            self.assertLessEqual((Path(self.dir) / name).stat().st_size, 400)

        def waits(name):
            lines = (Path(self.dir) / name).read_text().splitlines()
            return [int(parse_line(line)[1]['waited']) for line in lines]

        live, older = waits('events.log'), waits('events.log.1')
        middle, oldest = waits('events.log.2'), waits('events.log.3')
        self.assertEqual(live[-1], 59)
        self.assertLess(max(oldest), min(middle))
        self.assertLess(max(middle), min(older))
        self.assertLess(max(older), min(live))
        # the app restarts: the ring is gone and the report comes from the files alone
        bloom_events.reset(log_dir=self.dir, max_bytes=400, clock=self.clock)
        waited = [item['fields']['waited'] for item in bloom_events.report_events()]
        self.assertEqual(waited, (oldest + middle + older + live)[::-1])
        self.assertEqual(waited[0], 59)
        self.assertGreaterEqual(len(waited), 8)

    def test_a_hand_edited_log_is_rebuilt_not_copied(self):
        def at(offset):
            return stamp(START + offset)

        rows = [
            b'garbage line LEAK',
            ('%s mode.change from=on to=off why=user-off' % at(0)).encode(),
            b'\xff\xfe\x00LEAKjunk',
            ('%s mode.change from=on to=LEAK.example.com why=LEAK-reason' % at(1)).encode(),
            (
                '%s pick.received model=sk-live-LEAKaB3dE5gH7jK9mN1pQ3sT5vW7yZ9b from=mac '
                'confirm=yes req=83DF8202-aaaa-bbbb' % at(2)
            ).encode(),
            (
                '%s pick.received model=Example-7B from=mac secret=LEAKhunter2 token=LEAKabc '
                'earnings=12.50' % at(3)
            ).encode(),
            ('%s leak.event a=LEAKb' % at(4)).encode(),
            (
                '%s darkbloom.cmd kind=restart model=LEAK.example.com why=pick result=ok '
                'seconds=-5' % at(5)
            ).encode(),
            (
                '%s request.watch model=Example-7B running=5000000 waiting=1.5 oldest=LEAK '
                'gpu=250 finished=2 admission=open' % at(6)
            ).encode(),
            ('%s op.step step=drain status=waiting extra=<LEAKscript>' % at(7)).encode(),
            ('%s mode.change from=on to=off why=user-off %s' % (at(7), 'LEAK' * 500)).encode(),
            b'2026-13-45T99:99:99-0500 mode.change from=on to=off LEAK',
            at(7).encode(),
            b'',
            b'   ',
            ('%s mode.change from=on from=LEAK to=off\r' % at(8)).encode(),
        ]
        (Path(self.dir) / 'events.log').write_bytes(b'\n'.join(rows) + b'\n')
        bloom_events.reset(log_dir=self.dir, clock=self.clock)  # a fresh start: files only
        report = bloom_events.report_events()
        self.assertNotIn('LEAK', json.dumps(report))
        want = [
            ('mode.change', {'from': 'on', 'to': 'off'}),
            ('op.step', {'step': 'drain', 'status': 'waiting'}),
            (
                'request.watch',
                {
                    'model': 'Example-7B',
                    'running': 999999,
                    'gpu': 100,
                    'finished': 2,
                    'admission': 'open',
                },
            ),
            ('darkbloom.cmd', {'kind': 'restart', 'why': 'pick', 'result': 'ok'}),
            ('pick.received', {'model': 'Example-7B', 'from': 'mac'}),
            ('pick.received', {'from': 'mac', 'confirm': 'yes', 'req': '83df8202'}),
            ('mode.change', {'from': 'on', 'to': 'other', 'why': 'other'}),
            ('mode.change', {'from': 'on', 'to': 'off', 'why': 'user-off'}),
        ]
        self.assertEqual([(item['event'], item['fields']) for item in report], want)
        for item in report:
            self.assertTrue(set(item['fields']) <= set(bloom_events.EVENTS[item['event']]))

    def test_an_unwritable_folder_keeps_events_in_memory(self):
        blocker = Path(self.dir) / 'blocker'
        blocker.write_text('a file where a folder should be')
        (Path(self.dir) / 'events.log').mkdir()
        for bad in [str(blocker / 'logs'), str(blocker), self.dir + '\x00nul', self.dir, '']:
            bloom_events.reset(log_dir=bad, clock=self.clock)
            self.assertIsNone(bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'}))
            self.assertTrue(bloom_events.emit_changed('k', 'op.step', step='drain'))
            self.assertEqual(
                [item['event'] for item in bloom_events.report_events()], ['op.step', 'mode.change']
            )

    @unittest.skipIf(os.geteuid() == 0, 'root can write anywhere')
    def test_a_read_only_folder_keeps_events_in_memory(self):
        os.chmod(self.dir, 0o500)
        self.addCleanup(os.chmod, self.dir, 0o700)
        bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(len(bloom_events.report_events()), 1)

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs named pipes')
    def test_a_pipe_in_the_way_does_not_block(self):
        os.mkfifo(str(Path(self.dir) / 'events.log'))
        done = []

        def work():
            bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})
            done.append(bloom_events.report_events())

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(timeout=10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(done[0]), 1)

    def test_a_held_lock_costs_a_hook_a_fraction_of_a_second(self):
        with mock.patch.object(bloom_events, 'LOCK_WAIT', 0.02):
            began = time.monotonic()
            bloom_events._lock.acquire()
            try:
                self.assertIsNone(bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'}))
                self.assertFalse(bloom_events.emit_throttled('k', 60, 'op.step', step='drain'))
                self.assertFalse(bloom_events.emit_changed('k', 'op.step', step='drain'))
                self.assertIsNone(bloom_events.hint('pick'))
                self.assertIsNone(bloom_events.note_mode('on'))
                self.assertEqual(bloom_events.report_events(), [])
            finally:
                bloom_events._lock.release()
            self.assertLess(time.monotonic() - began, 2.0)
        self.assertEqual(self.log_lines(), [])
        bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})  # and it still works
        self.assertEqual(len(self.log_lines()), 1)

    def test_a_failing_writer_or_guard_changes_nothing_for_the_caller(self):
        """What the hook sites' own tests do: make the writer and then the guard raise. Every
        call still returns normally, the ring keeps what it can, and the lock is left free."""
        boom = RuntimeError('logging broke')
        with mock.patch.object(bloom_events, '_append', side_effect=boom):
            self.assertIsNone(bloom_events.emit('op.step', step='drain'))
            self.assertTrue(bloom_events.emit_throttled('k', 60, 'op.step', step='drain'))
            self.assertFalse(bloom_events.emit_throttled('k', 60, 'op.step', step='drain'))
            self.assertTrue(bloom_events.emit_changed('k', 'op.step', step='drain'))
            self.assertEqual(len(bloom_events.report_events()), 3)
        with mock.patch.object(bloom_events, '_guard_event', side_effect=boom):
            self.assertIsNone(bloom_events.emit('op.step', step='drain'))
            self.assertFalse(bloom_events.emit_throttled('other', 60, 'op.step', step='drain'))
            self.assertFalse(bloom_events.emit_changed('other', 'op.step', step='drain'))
            self.assertIsNone(bloom_events.hint('pick'))
            self.assertIsNone(bloom_events.note_mode('on'))
            self.assertIsNone(bloom_events.note_mode('off'))
            self.assertEqual(len(bloom_events.report_events()), 3)
        with mock.patch.object(bloom_events, '_parse', side_effect=boom):
            self.assertEqual(bloom_events.report_events(), [])
        self.assertTrue(bloom_events._lock.acquire(timeout=1))
        bloom_events._lock.release()
        self.assertEqual(self.log_lines(), [])
        bloom_events.emit('op.step', step='drain')  # and it works again afterwards
        self.assertEqual(len(self.log_lines()), 1)

    def test_threads_emitting_together_raise_nothing_and_stay_bounded(self):
        bloom_events.reset(log_dir=self.dir, max_bytes=20000, clock=self.clock)
        errors = []

        def writer(number):
            try:
                for step in range(150):
                    bloom_events.emit('op.wait', step='drain', waited=step, running=number)
                    bloom_events.emit_throttled(
                        't%d' % number, 0, 'op.step', step='drain', status='waiting'
                    )
                    bloom_events.note_mode('on' if step % 2 else 'off')
            except BaseException as error:
                errors.append(error)

        def reader():
            try:
                for _ in range(30):
                    bloom_events.report_events(50)
            except BaseException as error:
                errors.append(error)

        threads = [threading.Thread(target=writer, args=(n,)) for n in range(6)]
        threads.append(threading.Thread(target=reader))
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)
        self.assertEqual([thread for thread in threads if thread.is_alive()], [])
        self.assertEqual(errors, [])
        self.assertLessEqual(len(bloom_events._ring), bloom_events.RING)
        files = sorted(Path(self.dir).glob('events.log*'))
        self.assertLessEqual(len(files), bloom_events.FILES)
        for path in files:
            self.assertLessEqual(path.stat().st_size, 20000)
            for line in path.read_text().splitlines():
                self.assertIsNotNone(LINE.fullmatch(line), line)

    def test_the_log_lands_next_to_bloom_log(self):
        root = logging.getLogger('bloom')
        saved = (list(root.handlers), getattr(root, '_bloom_configured', False), root.propagate)
        root.handlers.clear()
        root._bloom_configured = False
        bloom_log.recent.clear()

        def restore():
            for handler in list(root.handlers):
                handler.close()
                root.removeHandler(handler)
            root.handlers.extend(saved[0])
            root._bloom_configured, root.propagate = saved[1], saved[2]
            bloom_log.recent.clear()

        self.addCleanup(restore)
        with tempfile.TemporaryDirectory() as tmp:
            bloom_log.setup(Path(tmp) / 'history.sqlite3')
            bloom_events.reset(log_dir=bloom_events.AUTO, clock=self.clock)
            want = str(Path(tmp) / 'logs' / 'events.log')
            self.assertEqual(bloom_events.log_path(), want)
            bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})
            self.assertTrue(os.path.exists(want))
            self.assertEqual(len(bloom_events.report_events()), 1)
            for handler in list(root.handlers):
                handler.close()
                root.removeHandler(handler)
        # the log folder is gone with its handler: the next event is kept in memory only
        self.assertEqual(bloom_events.log_path(), '')
        bloom_events.emit('mode.change', **{'from': 'off', 'to': 'on'})
        self.assertFalse(os.path.exists(want))
        self.assertEqual(len(bloom_events.report_events()), 2)

    def test_a_vanished_log_folder_is_never_recreated(self):
        root = logging.getLogger('bloom')
        saved = (list(root.handlers), getattr(root, '_bloom_configured', False), root.propagate)
        root.handlers.clear()
        root._bloom_configured = False
        bloom_log.recent.clear()

        def restore():
            for handler in list(root.handlers):
                handler.close()
                root.removeHandler(handler)
            root.handlers.extend(saved[0])
            root._bloom_configured, root.propagate = saved[1], saved[2]
            bloom_log.recent.clear()

        self.addCleanup(restore)
        with tempfile.TemporaryDirectory() as tmp:
            bloom_log.setup(Path(tmp) / 'history.sqlite3')
            bloom_events.reset(log_dir=bloom_events.AUTO, clock=self.clock)
            folder = Path(tmp) / 'logs'
            shutil.rmtree(folder)  # the data folder is removed while bloom.log's handler stays
            bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})
            self.assertFalse(folder.exists())
            self.assertEqual(len(bloom_events.report_events()), 1)  # still kept in memory

    def test_files_and_folder_are_private(self):
        folder = Path(self.dir) / 'nested' / 'logs'
        bloom_events.reset(log_dir=folder, clock=self.clock)  # a Path is as good as a str
        bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})
        path = folder / 'events.log'
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_without_a_folder_nothing_is_written(self):
        bloom_events.reset(clock=self.clock)
        self.assertEqual(bloom_events.log_path(), '')
        bloom_events.emit('mode.change', **{'from': 'on', 'to': 'off'})
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(len(bloom_events.report_events()), 1)


class ActivityReadTests(EventLogCase):
    """What the Activity log reads: a larger cap, the time of each event, and the model check."""

    def test_the_cap_can_be_raised_and_stays_bounded_by_default(self):
        for i in range(2100):
            bloom_events.emit('op.wait', step='drain', waited=i)
        self.assertEqual(len(bloom_events.report_events(5000)), 2000)
        self.assertGreater(len(bloom_events.report_events(5000, cap=20000)), 2000)

    def test_stamped_events_carry_their_time(self):
        bloom_events.emit('op.step', step='drain')
        plain = bloom_events.report_events()[0]
        stamped = bloom_events.report_events(stamped=True)[0]
        self.assertNotIn('at', plain)
        self.assertIsInstance(stamped['at'], int)
        self.assertEqual(stamped['ageSeconds'], plain['ageSeconds'])

    def test_safe_model_is_the_log_guards_rule(self):
        self.assertEqual(bloom_events.safe_model('Example-7B'), 'Example-7B')
        self.assertEqual(bloom_events.safe_model('org/name-3B'), 'org/name-3B')
        for bad in ('LEAK@example.com', 'a.b.c', '', None, 5, '/Users/x', 'x' * 65):
            self.assertIsNone(bloom_events.safe_model(bad), bad)


class ContractTests(unittest.TestCase):
    def test_events_and_model_fields_match_the_spec(self):
        self.assertEqual(bloom_events.EVENTS, EVENT_FIELDS)
        self.assertEqual(
            bloom_events.MODEL_FIELDS,
            {event: MODEL_FIELD_NAMES.get(event, ()) for event in EVENT_FIELDS},
        )

    def test_every_field_has_exactly_one_kind(self):
        self.assertEqual(
            [(event, field) for event, field, _ in bloom_events.FIELDS],
            [(event, field) for event, fields in EVENT_FIELDS.items() for field in fields],
        )
        for event, field, kind in bloom_events.FIELDS:
            in_model = field in bloom_events.MODEL_FIELDS[event]
            in_enum = field in bloom_events.EVENT_ENUMS[event]
            in_number = kind in bloom_events.NUMBER_MAX
            kinds = [in_model, in_enum, in_number, kind == 'req']
            self.assertEqual(sum(kinds), 1, (event, field, kind))
            self.assertEqual(in_model, kind == 'model')

    def test_the_enumerations(self):
        enums = bloom_events.ENUMS
        for field, words in enums.items():
            self.assertIsInstance(words, frozenset, field)
        self.assertEqual(enums['to'], {'on', 'off', 'other'})
        self.assertEqual(enums['from'], {'on', 'off', 'mac', 'phone', 'other'})
        self.assertEqual(enums['how'], {'live', 'restart', 'other'})
        self.assertEqual(enums['conf'], {'low', 'mid', 'high', 'other'})
        self.assertEqual(enums['old'], {'hold', 'same', 'other'})
        self.assertEqual(enums['tier'], {'own', 'class', 'network', 'other'})
        for field in ['confirm', 'loaded', 'disabled', 'agree']:
            self.assertEqual(enums[field], {'yes', 'no'})
        self.assertTrue(set(REQUIRED_WHY) <= enums['why'])
        self.assertTrue({'pay-gain', 'stuck', 'errors', 'hint'} <= enums['why'])
        # the names ENUMS has are exactly the fields that hold a coded word
        coded = {field for fields in bloom_events.EVENT_ENUMS.values() for field in fields}
        self.assertEqual(set(enums), coded)
        # per event: the exact lists
        per_event = bloom_events.EVENT_ENUMS
        self.assertEqual(per_event['mode.change']['from'], ('on', 'off', 'other'))
        self.assertEqual(per_event['pick.received']['from'], ('mac', 'phone', 'other'))
        move_why = ('pay-gain', 'stuck', 'errors', 'hint', 'other')
        self.assertEqual(per_event['shadow.move']['why'], move_why)
        self.assertNotIn('from', per_event['shadow.move'])
        for event, fields in per_event.items():
            for field, words in fields.items():
                self.assertTrue(set(words) <= enums[field], (event, field))
                self.assertEqual(len(set(words)), len(words), (event, field))
                if words != ('yes', 'no'):
                    self.assertEqual(words[-1], 'other', (event, field))

    def test_every_word_is_one_the_report_accepts(self):
        """The dashboard's word rule (lib/support-report.ts): letters, digits and . _ + -,
        starting with a letter or digit, no ts.net, no run of 20 letters and digits."""
        for field, words in bloom_events.ENUMS.items():
            for word in words:
                self.assertIsNotNone(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._+-]*', word), word)
                self.assertLessEqual(len(word), 64)
                self.assertNotIn('ts.net', word.lower())
                self.assertIsNone(re.search(r'[A-Za-z0-9]{20}', word), word)
                self.assertEqual(word, word.lower())

    def test_the_public_api(self):
        def shape(function):
            parameters = inspect.signature(function).parameters.values()
            return [
                (p.name, None if p.default is p.empty else p.default, p.kind.name)
                for p in parameters
            ]

        self.assertEqual(
            shape(bloom_events.emit),
            [('event', None, 'POSITIONAL_OR_KEYWORD'), ('fields', None, 'VAR_KEYWORD')],
        )
        self.assertEqual(
            [name for name, _, _ in shape(bloom_events.emit_throttled)],
            ['key', 'interval_s', 'event', 'fields'],
        )
        self.assertEqual(
            [name for name, _, _ in shape(bloom_events.emit_changed)], ['key', 'event', 'fields']
        )
        self.assertEqual([name for name, _, _ in shape(bloom_events.hint)], ['why'])
        self.assertEqual([name for name, _, _ in shape(bloom_events.note_mode)], ['mode'])
        self.assertEqual(
            shape(bloom_events.report_events),
            [
                ('limit', 200, 'POSITIONAL_OR_KEYWORD'),
                ('now', None, 'POSITIONAL_OR_KEYWORD'),
                ('cap', 2000, 'POSITIONAL_OR_KEYWORD'),
                ('stamped', False, 'POSITIONAL_OR_KEYWORD'),
            ],
        )
        self.assertEqual([name for name, _, _ in shape(bloom_events.safe_model)], ['text'])
        self.assertEqual(
            [name for name, _, _ in shape(bloom_events.reset)], ['log_dir', 'max_bytes', 'clock']
        )
        self.assertEqual(shape(bloom_events.log_path), [])

    def test_the_return_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            bloom_events.reset(log_dir=tmp)
            self.addCleanup(bloom_events.reset)
            self.assertIsNone(bloom_events.emit('op.step', step='drain'))
            self.assertIs(bloom_events.emit_throttled('k', 60, 'op.step', step='drain'), True)
            self.assertIs(bloom_events.emit_throttled('k', 60, 'op.step', step='drain'), False)
            self.assertIs(bloom_events.emit_changed('k', 'op.step', step='drain'), True)
            self.assertIs(bloom_events.emit_changed('k', 'op.step', step='drain'), False)
            self.assertIsNone(bloom_events.hint('pick'))
            self.assertIsNone(bloom_events.note_mode('on'))
            self.assertIsInstance(bloom_events.report_events(), list)
            self.assertIsInstance(bloom_events.log_path(), str)
            self.assertIsNone(bloom_events.reset())

    def test_importing_it_does_not_pull_in_bloom_log(self):
        code = (
            'import sys; sys.path.insert(0, %r); import bloom_events; '
            "print('bloom_log' in sys.modules)"
        ) % str(NATIVE)
        done = subprocess.run(
            [sys.executable, '-B', '-I', '-c', code], capture_output=True, text=True, timeout=60
        )
        self.assertEqual((done.returncode, done.stdout.strip()), (0, 'False'), done.stderr)


if __name__ == '__main__':
    unittest.main()
