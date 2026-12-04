"""Models held at once (model_slots.py): Darkbloom's [backend] max_model_slots, set in the app.

Everything runs in temporary folders with a fake runner: no real provider.toml, no real
`darkbloom` command."""

import copy
import fcntl
import json
import os
import pathlib
import plistlib
import stat
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import uuid
from unittest.mock import Mock, patch

import autopilot
import model_slots as ms
import test_remote
from history import History
from optimizer import Optimizer
from test_autopilot import SECTION, REVISION, snapshot

# What Darkbloom's docs show for provider.toml (d-inference v0.9.17 README, Configuration), with
# its comments, a multi-line array and an array of tables.
SAMPLE = """[provider]
name = "darkbloom-mac-1"
memory_reserve_gb = 4
auto_update = true
auto_restart = true

[backend]
enabled_models = [
    "a",
    "b",  # [not a header]
    "c",
    "d",
]
idle_timeout_mins = 60     # free when idle: unload after N idle minutes (0 = always ready)
max_model_slots = 3        # max models resident at once
continuous_batching = true

[gemma_optimizations]
prefill_layer18 = true     # default ON; 18-layer prefill submissions

[coordinator]
url = "wss://api.darkbloom.dev/ws/provider"
heartbeat_interval_secs = 5
private_only = false       # true = serve only your own self-route traffic

# Optional availability windows
[schedule]
enabled = true

[[schedule.windows]]
days  = ["mon", "tue", "wed", "thu", "fri"]
start = "22:00"
end   = "08:00"
"""

LINE = 'max_model_slots = 3        # max models resident at once\n'
ENROLLED = SECTION.format(enabled='true', paused='false', revision=REVISION, private='')
ENROLLED_2 = ENROLLED.replace('idle_timeout_mins = 0', 'idle_timeout_mins = 0\nmax_model_slots = 2')


def changed_lines(old, new):
    """(removed, added) lines between two texts of the same layout."""
    a, b = old.splitlines(True), new.splitlines(True)
    return [x for x in a if x not in b], [x for x in b if x not in a]


class EditTests(unittest.TestCase):
    """with_slots: only the one value changes; anything unsafe is refused."""

    def test_an_existing_value_is_replaced_keeping_spacing_and_comment(self):
        new = ms.with_slots(SAMPLE, 4)
        self.assertEqual(
            changed_lines(SAMPLE, new),
            (
                ['max_model_slots = 3        # max models resident at once\n'],
                ['max_model_slots = 4        # max models resident at once\n'],
            ),
        )
        self.assertEqual(len(new.splitlines()), len(SAMPLE.splitlines()))
        self.assertEqual(ms.read_value(new), 4)
        before, after = ms.parse(SAMPLE), ms.parse(new)
        after['backend']['max_model_slots'] = 3
        self.assertEqual(before, after)  # every other key, table and value as it was

    def test_a_missing_value_is_one_line_under_the_backend_header(self):
        text = SAMPLE.replace(LINE, '')
        new = ms.with_slots(text, 2)
        lines = new.splitlines()
        self.assertEqual(lines[lines.index('[backend]') + 1], 'max_model_slots = 2')
        self.assertEqual(changed_lines(text, new), ([], ['max_model_slots = 2\n']))
        self.assertEqual(ms.read_value(new), 2)

    def test_top_level_dotted_keys_get_one_more(self):
        text = (
            'backend.enabled_models = ["a", "b"]\nbackend.idle_timeout_mins = 0\n\n'
            '[coordinator]\nurl = "x"\n'
        )
        new = ms.with_slots(text, 2)
        self.assertEqual(
            new,
            'backend.enabled_models = ["a", "b"]\nbackend.idle_timeout_mins = 0\n'
            'backend.max_model_slots = 2\n\n[coordinator]\nurl = "x"\n',
        )
        self.assertEqual(ms.with_slots(new, 3).count('max_model_slots'), 1)

    def test_no_backend_table_appends_one_and_keeps_a_missing_last_newline(self):
        self.assertEqual(
            ms.with_slots('[provider]\nname = "x"', 2),
            '[provider]\nname = "x"\n\n[backend]\nmax_model_slots = 2\n',
        )
        # Only a sub-table so far: [backend] after it is valid TOML.
        new = ms.with_slots('[backend.model_autopilot]\nenabled = false\n', 2)
        self.assertEqual(
            ms.parse(new)['backend'], {'model_autopilot': {'enabled': False}, 'max_model_slots': 2}
        )

    def test_windows_line_endings_and_quoted_keys_are_kept(self):
        text = '[provider]\r\nname = "x"\r\n[ "backend" ]\r\n"max_model_slots"=3 # n\r\nx = 1\r\n'
        self.assertEqual(
            ms.with_slots(text, 4),
            '[provider]\r\nname = "x"\r\n[ "backend" ]\r\n"max_model_slots"=4 # n\r\nx = 1\r\n',
        )
        inserted = ms.with_slots('[backend]\r\nx = 1\r\n', 2)
        self.assertEqual(inserted, '[backend]\r\nmax_model_slots = 2\r\nx = 1\r\n')

    def test_text_inside_strings_arrays_and_other_tables_is_never_the_target(self):
        text = (
            'note = """\n[backend]\nmax_model_slots = 9\n"""\n'
            'list = [\n  ["x", "y"],\n  "[backend]",\n]\n'
            '[backend.extra]\nmax_model_slots = 7\n'
            '[backend]\nx = 1\n'
        )
        new = ms.with_slots(text, 2)
        self.assertEqual(changed_lines(text, new), ([], ['max_model_slots = 2\n']))
        data = ms.parse(new)
        self.assertEqual(data['backend']['max_model_slots'], 2)
        self.assertEqual(data['backend']['extra']['max_model_slots'], 7)
        self.assertIn('max_model_slots = 9', data['note'])

    def test_unsafe_files_and_values_are_refused(self):
        for text in (
            'backend = { max_model_slots = 3 }\n',  # an inline table can't take another key
            '[backend]\nmax_model_slots = 3\nmax_model_slots = 4\n',  # not TOML
            '[backend\nx = 1\n',
            '[backend]\nmax_model_slots = [\n3]\n',
            'x = "open\n[backend]\n',
        ):
            with self.subTest(text=text), self.assertRaises(ms.SlotsError):
                ms.with_slots(text, 2)
        # One slot is never written: with two models Darkbloom would swap on every request.
        for value in (1, 0, 33, -1, True, 2.0, '3', None):
            with self.subTest(value=value), self.assertRaises(ms.SlotsError):
                ms.with_slots(SAMPLE, value)

    def test_read_value(self):
        self.assertEqual(ms.read_value(SAMPLE), 3)
        self.assertIsNone(ms.read_value('[provider]\nname = "x"\n'))
        self.assertIsNone(ms.read_value('[backend]\nx = 1\n'))
        self.assertEqual(ms.read_value('backend.max_model_slots = 5\n'), 5)
        for text in (
            '[backend]\nmax_model_slots = "4"\n',
            '[backend]\nmax_model_slots = -1\n',
            '[backend]\nmax_model_slots = 2.5\n',
            'backend = 3\n',
            '[backend\n',
        ):
            with self.subTest(text=text), self.assertRaises(ms.SlotsError):
                ms.read_value(text)


class FileTests(unittest.TestCase):
    """save(): Darkbloom's lock, a backup, an atomic replace with the same permissions."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name) / '.config/darkbloom'
        self.dir.mkdir(parents=True)
        self.path = self.dir / 'provider.toml'
        self.path.write_text(SAMPLE)
        os.chmod(self.path, 0o600)

    def tearDown(self):
        self.tmp.cleanup()

    def test_atomic_write_backup_permissions_and_lock(self):
        inode = os.stat(self.path).st_ino
        ms.save(self.path, 4, 3)
        self.assertEqual(ms.read_value(self.path.read_text()), 4)
        self.assertNotEqual(os.stat(self.path).st_ino, inode)  # replaced, never rewritten in place
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        backup = self.dir / 'provider.toml.bloomgauge-backup'
        self.assertEqual(backup.read_text(), SAMPLE)
        self.assertEqual(stat.S_IMODE(os.stat(backup).st_mode), 0o600)
        self.assertEqual(
            sorted(p.name for p in self.dir.iterdir()),
            ['provider.toml', 'provider.toml.bloomgauge-backup', 'provider.toml.lock'],
        )  # no temporary file left
        ms.save(self.path, 2, 4)  # the backup stays the file from before BloomGauge's first change
        self.assertEqual(backup.read_text(), SAMPLE)
        self.assertEqual(ms.read_value(self.path.read_text()), 2)

    def test_a_read_back_that_doesnt_show_the_value_puts_the_old_file_back(self):
        real = ms.read_value
        reads = []

        def read_value(text):
            reads.append(text)
            return 9 if len(reads) == 2 else real(text)  # the read back sees something else

        with patch.object(ms, 'read_value', read_value):
            with self.assertRaises(ms.SlotsError) as caught:
                ms.save(self.path, 4, 3)
        self.assertNotIsInstance(caught.exception, ms.Unconfirmed)
        self.assertEqual(str(caught.exception), ms.RESTORED)
        self.assertEqual(self.path.read_text(), SAMPLE)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        # And when even putting it back fails: saved, but unconfirmed.
        writes = []
        replace = ms.replace_file

        def replace_file(path, data, mode):
            writes.append(path.name)
            if writes.count('provider.toml') == 2:
                raise OSError('disk full')
            replace(path, data, mode)

        reads.clear()
        with patch.object(ms, 'read_value', read_value):
            with patch.object(ms, 'replace_file', replace_file):
                with self.assertRaises(ms.Unconfirmed) as caught:
                    ms.save(self.path, 4, 3)
        self.assertEqual(str(caught.exception), ms.UNCONFIRMED_SAVE)
        self.assertNotIn('provider.toml.bloomgauge-backup', writes)  # kept from before, once

    def test_a_value_changed_meanwhile_writes_nothing(self):
        with self.assertRaises(ms.SlotsError) as caught:
            ms.save(self.path, 5, 4)
        self.assertEqual(str(caught.exception), ms.CHANGED)
        self.assertEqual(self.path.read_text(), SAMPLE)
        self.assertFalse((self.dir / 'provider.toml.bloomgauge-backup').exists())
        # Absent counts as Darkbloom's default, 3.
        self.path.write_text('[backend]\nx = 1\n')
        ms.save(self.path, 2, 3)
        self.assertEqual(ms.read_value(self.path.read_text()), 2)

    def test_missing_linked_or_unreadable_files_are_never_written(self):
        target = self.dir / 'elsewhere.toml'
        target.write_text(SAMPLE)
        link = self.dir / 'linked.toml'
        link.symlink_to(target)
        broken = self.dir / 'broken.toml'
        broken.write_text('[backend\nmax_model_slots = 3\n')
        for path in (self.dir / 'missing.toml', link, broken):
            with self.subTest(path=path.name), self.assertRaises(ms.SlotsError):
                ms.save(path, 4, 3)
        self.assertEqual(target.read_text(), SAMPLE)
        self.assertEqual(broken.read_text(), '[backend\nmax_model_slots = 3\n')
        self.assertFalse((self.dir / 'missing.toml').exists())
        self.assertFalse((self.dir / 'missing.toml.lock').exists())  # nothing made for it
        self.assertFalse((self.dir / 'linked.toml.lock').exists())

    def test_waits_for_darkbloom_holding_its_config_lock(self):
        fd = os.open(str(self.dir / 'provider.toml.lock'), os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            with patch.object(ms, 'LOCK_SECONDS', 0.3):
                with self.assertRaises(ms.Locked) as caught:
                    ms.save(self.path, 4, 3)
            self.assertEqual(str(caught.exception), ms.LOCKED)
            self.assertEqual(self.path.read_text(), SAMPLE)
            threading.Timer(0.2, lambda: fcntl.flock(fd, fcntl.LOCK_UN)).start()
            ms.save(self.path, 4, 3)  # goes ahead once Darkbloom lets go
            self.assertEqual(ms.read_value(self.path.read_text()), 4)
        finally:
            os.close(fd)


class SuggestionTests(unittest.TestCase):
    def test_selected_models(self):
        raw = {'advertised_models': ['b', 'a', 'c']}
        self.assertEqual(ms.selected_models(raw, True, ['x'], [], []), ['a', 'b', 'c'])
        # Not running: provider.toml's list, then the launch agent's picks, then all downloaded
        # models for an empty list ("advertise all downloaded models").
        self.assertEqual(ms.selected_models(raw, False, ['x', 'y', 'x'], [], []), ['x', 'y'])
        args = ['bin', 'start', '--model', 'p', '--model', 'q']
        self.assertEqual(ms.selected_models({}, False, None, args, ['d1']), ['p', 'q'])
        everything = ms.selected_models({}, False, [], ['bin', 'start'], ['d2', 'd1'])
        self.assertEqual(everything, ['d1', 'd2'])
        self.assertEqual(ms.selected_models({}, False, None, ['bin', 'start'], ['d1']), [])

    def test_fit_counts_the_largest_models_first(self):
        weights = {'a': 60, 'b': 40, 'c': 20, 'd': 20}
        # 256 GB: reserve 25.6 (10%), activation 5.5, 1 GB KV each: all four fit (175.1 GB).
        self.assertEqual(ms.fit_count(list(weights), weights, 256, 4), 4)
        # 128 GB: a+b+c = 120 + 12.8 + 5.5 + 3 > 128, a+b = 100 + 12.8 + 5.5 + 2 = 120.3.
        self.assertEqual(ms.fit_count(list(weights), weights, 128, 4), 2)
        self.assertEqual(ms.fit_count(['a'], {'a': 200}, 128, 4), 0)
        self.assertIsNone(ms.fit_count(['a', 'b'], {'a': 20}, 128, 4))  # a size unknown
        self.assertIsNone(ms.fit_count(['a', 'b'], weights, None, 4))  # memory unknown
        # gpt-oss-20b's smaller activation floor (the pair budget's).
        small = {'gpt-oss-20b': 12, 'x': 12}
        self.assertEqual(ms.fit_count(['gpt-oss-20b'], small, 21, 4), 1)  # 12 + 4 + 3.5 + 1
        self.assertEqual(ms.fit_count(['x'], small, 21, 4), 0)  # 12 + 4 + 5.5 + 1

    def test_suggestion(self):
        self.assertEqual(ms.suggestion(4, 3, 4), 4)
        self.assertEqual(ms.suggestion(4, 3, 2), 2)
        self.assertEqual(ms.suggestion(4, 3, 0), 2)  # never below 2
        self.assertEqual(ms.suggestion(4, 3, 1), 2)
        self.assertEqual(ms.suggestion(4, 3, None), 3)  # sizes unknown: never above the current
        self.assertEqual(ms.suggestion(4, 1, None), 2)
        self.assertEqual(ms.suggestion(2, 3, None), 2)
        self.assertEqual(ms.suggestion(40, 40, 40), 32)

    def test_process_start(self):
        self.assertEqual(ms.process_start({'started_at': 100}), 100)
        raw = {'started_at': 100, 'process_identity': {'start_time_micros': 99_500_000}}
        self.assertEqual(ms.process_start(raw), 99.5)
        self.assertIsNone(ms.process_start({}))


def wait_for(check, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.01)
    return False


class Fixture(unittest.TestCase):
    """A real Optimizer in a temporary home: provider.toml, a launch agent, daemon-state (as a
    mock read) and a fake runner that never runs anything."""

    models = ['a', 'b', 'c', 'd']

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)
        self.h = History(':memory:')
        self.runner = Mock(side_effect=self.run_cli)
        self.o = Optimizer(self.h, Mock(), self.home, threading.Event(), self.runner)
        self.toml = self.home / '.config/darkbloom/provider.toml'
        self.toml.parent.mkdir(parents=True)
        self.toml.write_text(SAMPLE)
        self.o.plist_path.parent.mkdir(parents=True)
        self.o.plist_path.write_bytes(
            plistlib.dumps(
                {
                    'ProgramArguments': [str(self.o.binary), 'start', '--local-endpoint'],
                    'EnvironmentVariables': {'KEPT': '1'},
                }
            )
        )
        self.now = time.time()
        self.raw = {
            'version': '0.9.17',
            'pid': 123,
            'started_at': self.now - 600,
            'written_at': self.now,
            'advertised_models': list(self.models),
            'warm_models': ['a', 'b', 'c'],
            'inference_active': False,
            'stats': {'requests_served': 10, 'tokens_generated': 50},
        }
        self.o.read_state = Mock(side_effect=self.read_raw)
        self.o.raw = self.read_raw()
        self.o.local = [{'id': m, 'estimated_memory_gb': 20} for m in self.models]
        self.o.live = {'hardware': {'memoryTotalGB': 256}}
        self.process = patch('model_slots.matching_process', return_value=True)
        self.process.start()
        self.addCleanup(self.process.stop)
        self.restarted = []
        self.slots = ms.ModelSlots(self.o)
        self.slots.poll_seconds = 0.01
        self.slots.verify_seconds = 2

    def tearDown(self):
        self.o.stop.set()
        if self.slots.worker is not None:
            self.slots.worker.join(5)
        self.h.close()
        self.tmp.cleanup()

    def read_raw(self):
        raw = copy.deepcopy(self.raw)
        raw['written_at'] = time.time()  # a daemon writing now
        return raw

    def run_cli(self, argv, **kw):
        if argv[1:] == ['restart']:
            # Darkbloom drains and comes back as a new session (the pending marker is held).
            self.restarted.append(copy.deepcopy(self.o.state.get('pending')))
            self.raw['started_at'] = time.time()
            self.raw['pid'] = 456
        return subprocess.CompletedProcess(argv, 0, stdout='', stderr=b'')

    def inspect(self):
        raw = self.read_raw()
        return {'status': 'running', 'raw': raw, 'options': ['--local-endpoint'],
                'environment': {'KEPT': '1'}}  # fmt: skip

    def request(self, slots=4, expected=3, restart=True, **over):
        return {'action': 'set', 'requestId': str(uuid.uuid4()), 'slots': slots,
                'expectedSlots': expected, 'restart': restart, **over}  # fmt: skip

    def status(self):
        return (self.slots.view()['result'] or {}).get('status')

    def finish(self):
        self.assertTrue(wait_for(lambda: not self.slots.worker.is_alive()))
        return self.slots.view()['result']


class ViewTests(Fixture):
    def test_offered_with_the_current_value_and_a_suggestion_that_fits(self):
        view = self.slots.view()
        self.assertTrue(view['available'])
        self.assertIsNone(view['reason'])
        self.assertEqual(
            (view['current'], view['configured'], view['selected'], view['max']), (3, True, 4, 4)
        )
        self.assertEqual(view['fit'], 4)  # 4 x 20 GB on 256 GB
        self.assertEqual(view['suggested'], 4)
        self.assertEqual(view['darkbloom'], 'running')
        self.assertEqual((view['mode'], view['min']), ('choose', 2))
        self.assertFalse(view['canReset'] or view['restartNeeded'] or view['canCancel'])
        self.assertIsNone(view['blocker'])
        self.assertIsNone(view['result'])
        json.dumps(view, allow_nan=False)
        self.assertEqual(set(view), set(ms.unavailable()))  # one shape for every answer

    def test_absent_reads_as_darkbloom_default_3(self):
        self.toml.write_text(SAMPLE.replace(LINE, ''))
        view = self.slots.view()
        self.assertEqual((view['current'], view['configured']), (3, False))

    def test_memory_caps_the_suggestion_and_unknown_sizes_never_suggest_more(self):
        self.o.live = {'hardware': {'memoryTotalGB': 64}}
        self.assertEqual(self.slots.view()['suggested'], 2)  # 40 + 6.4 + 5.5 + 2 = 53.9 GB
        self.o.live = {'hardware': {'memoryTotalGB': 256}}
        self.o.local = self.o.local[:3]  # d's size unknown
        view = self.slots.view()
        self.assertIsNone(view['fit'])
        self.assertEqual(view['suggested'], 3)

    def test_hidden_with_one_model_two_held_or_without_darkbloom(self):
        self.raw['advertised_models'] = ['a']
        self.assertEqual(self.slots.view()['reason'], 'one-model')
        # Two models and room for both: nothing to choose (2 is the least).
        self.raw['advertised_models'] = ['a', 'b']
        view = self.slots.view()
        self.assertEqual((view['available'], view['reason']), (False, 'all-loaded'))
        # Two models held one at a time: 2 is offered to repair it.
        self.toml.write_text(SAMPLE.replace('max_model_slots = 3 ', 'max_model_slots = 1 '))
        view = self.slots.view()
        self.assertEqual((view['mode'], view['current'], view['max'], view['suggested']),
                         ('choose', 1, 2, 2))  # fmt: skip
        self.o.plist_path.unlink()
        self.assertEqual(self.slots.view()['reason'], 'setup')

    def test_autopilot_shows_the_number_and_offers_only_reset_to_3(self):
        self.toml.write_text(ENROLLED)
        for phase, fields in (('shadow', {'observe_only': True}), ('active', {'active': True})):
            self.raw.update(autopilot_phase=phase, autopilot_state=snapshot(**fields))
            view = self.slots.view()
            shown = (view['available'], view['mode'], view['reason'])
            self.assertEqual(shown, (True, 'autopilot', None))
            self.assertEqual((view['current'], view['canReset']), (3, False))
            self.assertIsNone(view['suggested'])
        self.toml.write_text(ENROLLED_2)
        view = self.slots.view()
        self.assertEqual((view['current'], view['canReset']), (2, True))
        self.assertIsNone(self.slots.rotation())  # Autopilot plans its own rotation

    def test_autopilot_that_cant_be_read_counts_as_on(self):
        self.o.autopilot_state = Mock(side_effect=RuntimeError('unreadable'))
        with self.assertLogs('bloom.model_slots', 'ERROR'):
            view = self.slots.view()
        self.assertEqual((view['available'], view['reason']), (False, 'autopilot'))
        with self.assertLogs('bloom.model_slots', 'ERROR'), self.assertRaises(ValueError) as caught:
            self.slots.action(self.request())
        self.assertEqual(str(caught.exception), ms.AUTOPILOT_UNKNOWN)
        self.assertEqual(self.toml.read_text(), SAMPLE)

    def test_blockers_shown_with_the_setting(self):
        self.raw['version'] = '0.9.8'
        self.assertEqual(self.slots.view()['blocker'], ms.NO_DRAIN)
        self.raw['version'] = '0.9.17'
        self.process.stop()
        with patch('model_slots.matching_process', return_value=None):
            self.assertEqual(self.slots.view()['blocker'], ms.UNKNOWN)
        with patch('model_slots.matching_process', return_value=False):
            view = self.slots.view()
        self.assertEqual((view['darkbloom'], view['blocker']), ('stopped', None))
        self.process.start()


class ActionTests(Fixture):
    def refused(self, data, text=None, error=ValueError):
        with self.assertRaises(error) as caught:
            self.slots.action(data)
        if text is not None:
            self.assertEqual(str(caught.exception), text)
        self.assertIsNone(self.slots.worker)
        self.assertEqual(self.toml.read_text(), SAMPLE)
        self.runner.assert_not_called()

    def test_bad_requests(self):
        good = self.request()
        for data in (
            None,
            {**good, 'extra': 1},
            {k: v for k, v in good.items() if k != 'restart'},
            {**good, 'action': 'reset'},
            {**good, 'requestId': 'x'},
            {**good, 'slots': '4'},
            {**good, 'slots': True},
            {**good, 'expectedSlots': 3.0},
            {**good, 'restart': 1},
        ):
            with self.subTest(data=data):
                self.refused(data)

    def test_refusals_change_nothing(self):
        self.refused(self.request(slots=5), ms.RANGE % 4)
        self.refused(self.request(slots=1), ms.RANGE % 4)  # never one slot
        self.refused(self.request(slots=0), ms.RANGE % 4)
        self.refused({'action': 'restart', 'requestId': str(uuid.uuid4()), 'expectedSlots': 3},
                     ms.APPLIED)  # nothing saved and not applied  # fmt: skip
        self.refused({'action': 'cancel', 'requestId': str(uuid.uuid4())}, ms.NOTHING_TO_CANCEL)
        self.refused(self.request(slots=3), ms.SAME % 3)
        self.refused(self.request(expected=4), ms.CHANGED)
        self.refused(self.request(restart=False), ms.STATE_CHANGED)
        self.raw['version'] = '0.9.8'
        self.refused(self.request(), ms.NO_DRAIN)
        self.raw['version'] = '0.9.17'
        with patch('model_slots.matching_process', return_value=None):
            self.refused(self.request(), ms.UNKNOWN)
        self.raw['advertised_models'] = ['a']
        self.refused(self.request(slots=1), ms.ONE_MODEL)

    def test_refused_while_autopilot_owns_the_models(self):
        self.toml.write_text(ENROLLED)
        self.raw.update(autopilot_phase='shadow', autopilot_state=snapshot(observe_only=True))
        for slots in (2, 4):
            with self.assertRaises(ms.SlotsError) as caught:
                self.slots.action(self.request(slots=slots))
            self.assertEqual(str(caught.exception), ms.AUTOPILOT)
        with self.assertRaises(ms.SlotsError):  # already 3 (the default): no reset either
            self.slots.action(self.request(slots=3, expected=3))
        self.assertIn('enabled = true', self.toml.read_text())
        self.assertNotIn('max_model_slots', self.toml.read_text())
        self.runner.assert_not_called()
        # 0.9.15 takes no commands from other apps at all.
        self.toml.write_text(SAMPLE)
        self.raw = {**self.raw, 'version': '0.9.15'}
        self.raw.pop('autopilot_state')
        self.raw['autopilot_phase'] = 'off'
        with self.assertRaises(autopilot.DarkbloomCantTakeCommands):
            self.slots.action(self.request())
        self.assertEqual(self.toml.read_text(), SAMPLE)

    def test_running_darkbloom_restarts_once_with_a_plain_restart(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        data = self.request()
        view = self.slots.action(data)
        self.assertEqual(view['result']['id'], data['requestId'])
        self.assertIn(view['result']['status'], ('working', 'waiting', 'done'))
        result = self.finish()
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['detail'], ms.DONE % 4)
        self.assertEqual(ms.read_value(self.toml.read_text()), 4)
        argvs = [c.args[0] for c in self.runner.call_args_list]
        self.assertEqual(argvs, [[str(self.o.binary), 'restart']])  # no --model, no --force
        call = self.runner.call_args
        self.assertEqual(call.kwargs['env']['KEPT'], '1')  # the launch agent's environment
        # The pending marker kept the Manager and Guardian out during the restart, then went.
        self.assertEqual(self.restarted[0]['requestId'], data['requestId'])
        self.assertNotIn('pending', self.o.state)
        self.assertEqual(self.o.state['providerCommand']['action'], 'restart')
        # A retried request is answered again, never applied twice.
        again = self.slots.action(data)
        self.assertEqual(again['result']['status'], 'done')
        self.assertEqual(self.runner.call_count, 1)
        with self.assertRaises(ValueError):
            self.slots.action({**data, 'slots': 2})

    def test_waits_for_the_request_in_flight_then_restarts(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        self.raw['inference_active'] = True
        spell = {'basis': 'exact', 'since': time.time() - 300, 'progressAt': time.time() - 2}
        self.o.serving_now = Mock(latest=Mock(return_value=spell))
        self.slots.action(self.request())
        self.assertTrue(wait_for(lambda: self.status() == 'waiting'))
        result = self.slots.view()['result']
        self.assertIn('working on a request', result['detail'])
        time.sleep(0.1)
        self.runner.assert_not_called()
        self.assertEqual(self.toml.read_text(), SAMPLE)  # written only right before the restart
        self.raw['inference_active'] = False
        self.o.serving_now.latest.return_value = None
        self.assertEqual(self.finish()['status'], 'done')
        self.assertEqual(self.runner.call_count, 1)
        self.assertEqual(ms.read_value(self.toml.read_text()), 4)

    def test_waits_for_another_change_and_checks_again(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        self.o.state['pending'] = {'kind': 'manual', 'model': 'a', 'requestId': 'x', 'at': 1}
        self.slots.action(self.request())
        self.assertTrue(wait_for(lambda: self.status() == 'waiting'))
        # Meanwhile the selection became one model: the change is dropped, nothing written.
        self.raw['advertised_models'] = ['a']
        self.o.state.pop('pending')
        result = self.finish()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['detail'], ms.ONE_MODEL + ' Nothing was changed.')
        self.assertEqual(self.toml.read_text(), SAMPLE)
        self.runner.assert_not_called()

    def test_closing_while_waiting_writes_nothing(self):
        self.o.state['pending'] = {'kind': 'manual', 'model': 'a', 'requestId': 'x', 'at': 1}
        self.slots.action(self.request())
        self.assertTrue(wait_for(lambda: self.status() == 'waiting'))
        self.o.stop.set()
        result = self.finish()
        self.assertEqual(result['status'], 'failed')
        self.assertIn('Nothing was changed', result['detail'])
        self.assertEqual(self.toml.read_text(), SAMPLE)
        self.runner.assert_not_called()

    def test_a_failed_restart_keeps_the_saved_value_and_says_so(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        self.runner.side_effect = subprocess.CalledProcessError(1, ['x'], stderr=b'drain timed out')
        self.slots.action(self.request(slots=2))
        result = self.finish()
        self.assertEqual((result['status'], result['detail']), ('failed', ms.SAVED_NO_RESTART % 2))
        self.assertEqual(ms.read_value(self.toml.read_text()), 2)
        self.assertNotIn('pending', self.o.state)

    def test_stopped_darkbloom_is_saved_and_left_stopped(self):
        with patch('model_slots.matching_process', return_value=False):
            view = self.slots.view()
            self.assertEqual(view['darkbloom'], 'stopped')
            self.slots.action(self.request(slots=2, restart=False))
            result = self.finish()
        self.assertEqual((result['status'], result['detail']), ('done', ms.SAVED_STOPPED % 2))
        self.assertEqual(ms.read_value(self.toml.read_text()), 2)
        self.runner.assert_not_called()
        self.assertNotIn('pending', self.o.state)

    def test_one_change_at_a_time(self):
        self.o.state['pending'] = {'kind': 'manual', 'model': 'a', 'requestId': 'x', 'at': 1}
        self.slots.action(self.request())
        self.assertEqual(self.slots.view()['blocker'], ms.RUNNING)
        with self.assertRaises(ValueError) as caught:
            self.slots.action(self.request(slots=2))
        self.assertEqual(getattr(caught.exception, 'code', None), 'busy')
        self.o.stop.set()


class FollowUpTests(Fixture):
    """BK Guardian's review (Oct 2): Reset to 3 under Autopilot, Restart for a number saved but
    not applied, Cancel and the 30-minute cap while waiting, a busy lock tries again, its own
    pending kind."""

    def test_reset_to_3_under_autopilot_restarts_with_enrollment_kept(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        self.toml.write_text(ENROLLED_2)
        self.raw.update(autopilot_phase='shadow', autopilot_state=snapshot(observe_only=True))
        self.slots.action(self.request(slots=3, expected=2))
        self.assertEqual(self.finish()['status'], 'done')
        text = self.toml.read_text()
        self.assertEqual(ms.read_value(text), 3)
        self.assertIn('consent_recorded = true', text)  # the enrollment as it was
        argvs = [c.args[0] for c in self.runner.call_args_list]
        self.assertEqual(argvs, [[str(self.o.binary), 'restart']])

    def test_no_reset_while_autopilot_changes_models(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        self.toml.write_text(ENROLLED_2)
        for phase, fields in (
            ('transitioning', {'active': True, 'active_command_id': 'c'}),
            ('recovering', {'active_command_id': 'c'}),
        ):
            with self.subTest(phase=phase):
                self.raw.update(autopilot_phase=phase, autopilot_state=snapshot(**fields))
                text = autopilot.refusal_text(phase, running=True)
                self.assertIn('waits until it finishes', text)
                view = self.slots.view()
                self.assertEqual((view['mode'], view['canReset']), ('autopilot', True))
                self.assertEqual(view['blocker'], text)
                with self.assertRaises(autopilot.AutopilotOwns) as caught:
                    self.slots.action(self.request(slots=3, expected=2))
                self.assertEqual(str(caught.exception), text)
                self.assertEqual(caught.exception.payload()['choices'], [])
                # Even a phase the snapshot doesn't mark as a running command.
                st = {'phase': phase, 'enrolled': True, 'commandRunning': False}
                self.assertEqual(str(ms.autopilot_refusal(st)), text)
        self.assertEqual(ms.read_value(self.toml.read_text()), 2)
        self.runner.assert_not_called()
        # Autopilot starts changing models while a Reset waits: it waits too, then goes on.
        self.raw.update(autopilot_phase='shadow', autopilot_state=snapshot(observe_only=True))
        self.o.state['pending'] = {'kind': 'manual', 'model': 'a', 'requestId': 'x', 'at': 1}
        self.slots.action(self.request(slots=3, expected=2))
        self.assertTrue(wait_for(lambda: self.status() == 'waiting'))
        self.raw.update(
            autopilot_phase='transitioning',
            autopilot_state=snapshot(active=True, active_command_id='c'),
        )
        self.o.state.pop('pending')
        moving = autopilot.refusal_text('transitioning', running=True)
        detail = lambda: (self.slots.view()['result'] or {}).get('detail')  # noqa: E731
        self.assertTrue(wait_for(lambda: detail() == moving))
        self.runner.assert_not_called()
        self.raw.update(autopilot_phase='shadow', autopilot_state=snapshot(observe_only=True))
        self.assertEqual(self.finish()['status'], 'done')
        self.assertEqual(ms.read_value(self.toml.read_text()), 3)
        self.assertEqual(self.runner.call_count, 1)

    def test_a_saved_number_whose_restart_failed_offers_restart(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        fail = subprocess.CalledProcessError(1, ['x'], stderr=b'drain timed out')
        self.runner.side_effect = fail
        self.slots.action(self.request(slots=4))
        self.assertEqual(self.finish()['detail'], ms.SAVED_NO_RESTART % 4)
        view = self.slots.view()
        self.assertTrue(view['restartNeeded'])
        self.assertEqual(view['current'], 4)
        with self.assertRaises(ms.SlotsError) as caught:  # not "already holds 4": Restart instead
            self.slots.action(self.request(slots=4, expected=4))
        self.assertEqual(str(caught.exception), ms.SAME % 4)
        restart = {'action': 'restart', 'requestId': str(uuid.uuid4()), 'expectedSlots': 4}
        self.slots.action(restart)
        self.assertEqual(self.finish()['detail'], ms.RESTART_FAILED)  # still failing: says so
        self.assertTrue(self.slots.view()['restartNeeded'])
        self.runner.side_effect = self.run_cli
        self.slots.action({**restart, 'requestId': str(uuid.uuid4())})
        result = self.finish()
        self.assertEqual((result['status'], result['detail']), ('done', ms.DONE % 4))
        self.assertFalse(self.slots.view()['restartNeeded'])  # the new session read it
        argvs = [c.args[0] for c in self.runner.call_args_list]
        self.assertEqual(argvs, [[str(self.o.binary), 'restart']] * 3)
        self.assertEqual(ms.read_value(self.toml.read_text()), 4)  # written once, never again

    def test_cancel_while_waiting_and_never_once_applying(self):
        self.o.state['pending'] = {'kind': 'manual', 'model': 'a', 'requestId': 'x', 'at': 1}
        data = self.request()
        self.slots.action(data)
        self.assertTrue(wait_for(lambda: self.status() == 'waiting'))
        self.assertTrue(self.slots.view()['canCancel'])
        cancel = {'action': 'cancel', 'requestId': data['requestId']}
        view = self.slots.action(cancel, 'phone')
        result = view['result']
        self.assertEqual((result['status'], result['detail']), ('cancelled', ms.CANCELLED))
        result = self.finish()
        self.assertEqual(result['status'], 'cancelled')
        self.assertEqual(self.slots.action(cancel)['result']['status'], 'cancelled')  # again: same
        self.o.state.pop('pending')
        time.sleep(0.05)
        self.assertEqual(self.toml.read_text(), SAMPLE)
        self.runner.assert_not_called()
        # Once it applies, Cancel can't stop it.
        self.slots.record = {**result, 'status': 'working'}
        self.slots.applying = True
        with self.assertRaises(ValueError) as caught:
            self.slots.action(cancel)
        self.assertEqual(str(caught.exception), ms.TOO_LATE)
        self.slots.applying = False

    def test_waits_at_most_30_minutes(self):
        self.assertEqual(ms.WAIT_SECONDS, 30 * 60)
        self.slots.wait_seconds = 0.1
        self.o.state['pending'] = {'kind': 'manual', 'model': 'a', 'requestId': 'x', 'at': 1}
        self.slots.action(self.request())
        result = self.finish()
        self.assertEqual((result['status'], result['detail']), ('failed', ms.WAITED))
        self.assertEqual(self.toml.read_text(), SAMPLE)
        self.runner.assert_not_called()

    def test_darkbloom_holding_its_config_lock_means_try_again(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        fd = os.open(str(self.toml.with_name('provider.toml.lock')), os.O_RDWR | os.O_CREAT, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            with patch.object(ms, 'LOCK_SECONDS', 0.05):
                self.slots.action(self.request())
                detail = lambda: (self.slots.view()['result'] or {}).get('detail')  # noqa: E731
                self.assertTrue(wait_for(lambda: detail() == ms.LOCK_WAIT))
                time.sleep(0.2)  # several tries meanwhile
                self.runner.assert_not_called()
                self.assertEqual(self.toml.read_text(), SAMPLE)
                fcntl.flock(fd, fcntl.LOCK_UN)
                self.assertEqual(self.finish()['status'], 'done')
        finally:
            os.close(fd)
        self.assertNotIn('pending', self.o.state)
        self.assertEqual(ms.read_value(self.toml.read_text()), 4)
        self.assertEqual(self.runner.call_count, 1)

    def test_its_own_pending_kind_is_dropped_when_bloomgauge_reopens(self):
        self.o.provider_control.inspect = Mock(side_effect=self.inspect)
        self.slots.action(self.request())
        self.finish()
        self.assertEqual(self.restarted[0]['kind'], ms.PENDING_KIND)
        for kind, kept in (('model-slots', True), ('provider', False)):
            with self.subTest(kind=kind):
                h = History(':memory:')
                try:
                    h.cache('optimizer-settings', {
                        'mode': 'observe', 'models': [], 'blockHours': 2, 'startedAt': None,
                        'endsAt': None, 'lastSwitchAt': 0, 'originalModel': None,
                        'expectedModel': None,
                        'pending': {'kind': kind, 'model': None, 'requestId': 'r', 'at': 1},
                    })  # fmt: skip
                    reopened = Optimizer(h, Mock(), self.home, threading.Event(), Mock())
                    self.assertNotIn('pending', reopened.state)
                    self.assertEqual('closed during a switch' not in reopened.detail, kept)
                finally:
                    h.close()

    def test_busy_words_in_the_model_controls(self):
        self.o.state['pending'] = {'kind': ms.PENDING_KIND, 'requestId': 'r', 'at': 1}
        with self.o.lock:
            kind, words = self.o.manual_selection.busy_state(self.o.state)
        self.assertEqual(kind, 'switch')
        self.assertIn('Models held at once', words)

    def test_rotation_for_the_guardian_card_and_why_not_earning(self):
        import guardian_report

        self.assertEqual(self.slots.rotation(), {'slots': 3, 'selected': 4})
        self.slots.rotation_cache = None
        self.toml.write_text(SAMPLE.replace('max_model_slots = 3 ', 'max_model_slots = 4 '))
        self.assertIsNone(self.slots.rotation())
        self.assertEqual(self.slots.rotation(), None)  # reused for ROTATION_SECONDS
        self.o.model_slots = self.slots
        self.slots.rotation_cache = None
        self.toml.write_text(SAMPLE)
        fact = guardian_report.model_slots_view(self.o, time.time())
        self.assertEqual(fact, {'slots': 3, 'selected': 4})
        self.slots.rotation = Mock(side_effect=RuntimeError('x'))
        self.assertIsNone(guardian_report.model_slots_view(self.o, time.time()))


class HTTPTests(test_remote.RemoteHTTPBase):
    """The Mac window and the owner's phone, with the same checks as the model controls."""

    def setUp(self):
        super().setUp()
        self.collector = self.local.RequestHandlerClass.collector
        self.fake = Mock()
        self.fake.view.side_effect = lambda remote=False: {
            **ms.unavailable(remote),
            'reason': 'one-model',
        }
        self.fake.action.side_effect = lambda data, source: {'source': source}
        self.original = self.collector.model_slots
        self.collector.model_slots = self.fake
        self.write = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'model-slots',
            'Origin': 'https://' + test_remote.HOST + ':8443',
        }
        self.body = json.dumps({'action': 'set'}).encode()

    def tearDown(self):
        self.collector.model_slots = self.original
        self.collector.close()
        self.collector.history.close()
        super().tearDown()

    def test_get_on_the_mac_and_the_owners_phone(self):
        for server, headers, remote in ((self.local, {}, False), (self.phone, self.headers, True)):
            with self.read(server, ms.PATH, headers) as response:
                view = json.load(response)
            self.assertEqual((view['reason'], view['remote']), ('one-model', remote))
        other = {**self.headers, 'Tailscale-User-Login': 'other@example.com'}
        self.denied(self.phone, ms.PATH, other)

    def test_the_real_view_without_darkbloom(self):
        self.collector.model_slots = self.original
        with self.read(self.local, ms.PATH) as response:
            view = json.load(response)
        self.assertEqual((view['available'], view['reason']), (False, 'setup'))

    def test_phone_post_needs_owner_origin_and_action_header(self):
        for change in (
            {'Origin': 'null'},
            {'Origin': 'https://foreign.example'},
            {'Tailscale-User-Login': 'foreign@example.com'},
            {'X-Bloom-Action': 'manual-model'},
        ):
            with self.subTest(change=change):
                self.denied(self.phone, ms.PATH, {**self.write, **change}, self.body)
        no_origin = {k: v for k, v in self.write.items() if k != 'Origin'}
        self.denied(self.phone, ms.PATH, no_origin, self.body)
        self.fake.action.assert_not_called()
        with self.read(self.phone, ms.PATH, self.write, self.body) as response:
            self.assertEqual(json.load(response), {'source': 'phone'})

    def test_mac_post_needs_the_window_session_and_action_header(self):
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'model-slots'}
        self.denied(self.local, ms.PATH, {**headers, 'X-Bloom-Action': 'optimizer'}, self.body)
        handler = self.local.RequestHandlerClass
        handler.session_token = 'secret'
        try:
            self.denied(self.local, ms.PATH, headers, self.body)
            cookie = {**headers, 'Cookie': 'bloom_session=secret'}
            with self.read(self.local, ms.PATH, cookie, self.body) as response:
                self.assertEqual(json.load(response), {'source': 'mac'})
        finally:
            handler.session_token = ''
        self.assertEqual(self.fake.action.call_count, 1)

    def test_refusals_are_plain_words(self):
        self.fake.action.side_effect = ms.SlotsError(ms.CHANGED)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.read(self.phone, ms.PATH, self.write, self.body)
        self.assertEqual(caught.exception.code, 400)
        self.assertEqual(json.load(caught.exception), {'error': ms.CHANGED})
        self.fake.action.side_effect = ms.manager.Busy(ms.RUNNING)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            mac = {k: v for k, v in self.write.items() if k in ('Content-Type', 'X-Bloom-Action')}
            self.read(self.local, ms.PATH, mac, self.body)
        self.assertEqual(caught.exception.code, 409)
        self.assertEqual(json.load(caught.exception)['code'], 'busy')

    def test_setup_preview_offers_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        try:
            with self.read(self.local, ms.PATH) as response:
                self.assertFalse(json.load(response)['available'])
            mac = {'Content-Type': 'application/json', 'X-Bloom-Action': 'model-slots'}
            self.denied(self.local, ms.PATH, mac, self.body)
        finally:
            handler.setup_preview = False
        self.fake.view.assert_not_called()
        self.fake.action.assert_not_called()


if __name__ == '__main__':
    unittest.main()
