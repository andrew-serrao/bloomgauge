"""Darkbloom Sandbox (sandbox_control.py): the parser, the status watch, the confirmed commands.

Everything runs against fake_darkbloom's Sandbox in temporary folders: no real `darkbloom`
command, no real add-on. Names, hosts and paths in the fake's documents are placeholders."""

import copy
import itertools
import json
import logging
import subprocess
import threading
import types
import unittest
import urllib.error
import uuid
from unittest import mock

import bloom_events
import sandbox_control as sc
import test_remote
from fake_darkbloom import Mac, sandbox_scenario
from history import History

SECRET = 'SECRET-'


def rid():
    return str(uuid.uuid4())


class Guard:
    held = False

    def active(self):
        return self.held


class Base(unittest.TestCase):
    def setUp(self):
        self.mac = Mac()
        self.addCleanup(self.mac.stop)
        self.db = self.mac.darkbloom
        self.history = History(self.mac.home / 'sandbox-test.sqlite3')
        self.addCleanup(self.history.close)
        self.guard = Guard()
        self.o = types.SimpleNamespace(
            home=self.mac.home,
            binary=self.db.bin,
            runner=self.db.run,
            h=self.history,
            update_guard=self.guard,
            lock=threading.RLock(),
            state={},
            save=lambda: None,
        )
        self.clock = [1_800_000_000.0]
        self.waits = []
        (self.mac.home / sc.FOLDER).mkdir()
        patcher = mock.patch.object(bloom_events, 'emit')
        self.emit = patcher.start()
        self.addCleanup(patcher.stop)

    def control(self, scenario='ready', **over):
        self.db.sandbox = sandbox_scenario(scenario, **over)
        return self.again()

    def again(self):
        """A new SandboxControl on the same store, as after BloomGauge restarts."""
        return sc.SandboxControl(
            self.o,
            clock=lambda: self.clock[0],
            identity=lambda: ('owner', 'device'),
            rng=lambda: 1.0,  # the longest back-off
            wait=self.waits.append,
        )

    def sent(self):
        """The `sandbox` arguments sent so far, the status reads left out."""
        return [c for c in self.db.sandbox.get('calls', []) if c[0] != 'status']

    def reads(self):
        return [c for c in self.db.sandbox.get('calls', []) if c[0] == 'status']

    def act(self, control, source='mac', **data):
        data.setdefault('requestId', rid())
        control.action(data, source)
        if control.worker is not None:
            control.worker.join(10)
        return control.view(source != 'mac')

    def result(self, view):
        return view['result']['status'], view['result']['detail']


class ParseTests(unittest.TestCase):
    def doc(self, **changes):
        return {'schema': 1, 'state': 'ready', **changes}

    def test_image_progress_is_a_share_from_0_to_1(self):
        for sent, kept in ((0.42, 42), (0, 0), (1, 100), (None, None), (42, None), (True, None)):
            image = {'platform': 'macos', 'state': 'downloading', 'progress': sent}
            self.assertEqual(sc.parse(self.doc(images=[image]))['images'][0]['progress'], kept)

    def test_unknown_schema_or_missing_state_is_nothing(self):
        for document in (
            None,
            [],
            {},
            {'state': 'ready'},
            self.doc(schema=2),
            self.doc(state=None),
        ):
            self.assertIsNone(sc.parse(document), document)

    def test_detail_never_carries_a_link_or_a_path(self):
        link = 'Approve at https://console.example/device?code=ABCD-1234'
        for state in sc.QUIET:
            self.assertIsNone(sc.parse(self.doc(state=state, detail=link))['detail'], state)
        for state in ('ready', 'error', 'some_new_state'):
            reading = sc.parse(self.doc(state=state, detail=link))
            self.assertEqual(reading['detail'], 'Approve at …', state)
        for said, shown in (
            ('No room in /Users/someone/vm, 3 GB left', 'No room in … 3 GB left'),
            ('The agent stopped answering', 'The agent stopped answering'),
        ):
            reading = sc.parse(self.doc(state='error', detail=said))
            self.assertEqual(reading['detail'], shown)

    def test_an_unknown_state_is_read_but_not_known(self):
        reading = sc.parse(self.doc(state='hibernating'))
        self.assertEqual((reading['state'], reading['known']), ('hibernating', False))

    def test_slots(self):
        full = sc.parse(self.doc(slots={'linux': {'total': 3, 'free': 1}, 'macos': {'total': 2}}))
        self.assertEqual(full['totals'], {'linux': 3, 'macos': 2})
        self.assertEqual(full['slots']['macos']['free'], None)
        only = sc.parse(self.doc(slots={'macos': {'total': 2, 'free': 2}}))  # linux: none
        self.assertEqual(only['totals'], {'linux': 0, 'macos': 2})
        self.assertIsNone(sc.parse(self.doc())['totals'])  # absent: unknown
        for bad in (
            {'linux': {'total': True}},
            {'linux': {'total': -1}},
            {'linux': {'total': 2, 'free': 3}},
            {'linux': {'total': 2, 'free': False}},
            {'linux': {'total': '2'}},
            {'linux': 3},
            [],
        ):
            self.assertIsNone(sc.parse(self.doc(slots=bad))['totals'], bad)

    def test_undocumented_fields_are_used_only_when_well_formed(self):
        good = sc.parse(self.doc(workspaces={'count': 2}, cache={'used_bytes': 5, 'max_bytes': 10}))
        self.assertEqual((good['workspaces'], good['cache']), (2, {'usedBytes': 5, 'maxBytes': 10}))
        bad = sc.parse(
            self.doc(workspaces={'count': True}, cache={'used_bytes': 11, 'max_bytes': 10})
        )
        self.assertEqual((bad['workspaces'], bad['cache']), (None, None))
        self.assertIsNone(sc.parse(self.doc(workspaces=3, cache='big'))['cache'])

    def test_with_no_slot_reported_at_all_nothing_says_a_slot_is_taken_or_free(self):
        for slots in ({}, {n: {'total': 0, 'free': 0} for n in sc.PLATFORMS}):
            reading = sc.parse(self.doc(slots=slots, jobs_running=0))
            self.assertIsNone(sc.extra_taken(reading), slots)
        one = sc.parse(self.doc(slots={'macos': {'total': 1, 'free': 1}}, jobs_running=0))
        self.assertIs(sc.extra_taken(one), False)


class ViewTests(Base):
    def test_the_view_drops_the_host_id_the_console_link_and_paths(self):
        control = self.control('ready', workspaces=1, cache=(5, 10))
        raw = self.db.sandbox_status()[0]
        for hidden in ('host-0000', 'console.example', '/Volumes', '/Example', 'disk-a'):
            self.assertIn(hidden, raw)  # the fake does send them
        wire = json.dumps(control.view())
        for hidden in ('host-0000', 'console', '/Volumes', '/Example', 'disk-a', 'host_id'):
            self.assertNotIn(hidden, wire)
        view = control.view()
        self.assertEqual((view['state'], view['totals']), ('ready', {'linux': 3, 'macos': 2}))
        self.assertEqual((view['workspaces'], view['cache']), (1, {'usedBytes': 5, 'maxBytes': 10}))

    def test_every_answer_has_the_same_keys(self):
        keys = set(sc.unavailable())
        self.assertEqual(set(self.control().view()), keys)
        self.assertEqual(set(self.control().view(remote=True)), keys)
        shutil_target = self.mac.home / sc.FOLDER
        shutil_target.rmdir()
        self.assertEqual(set(self.control().view()), keys)

    def test_no_folder_no_card_and_no_command(self):
        (self.mac.home / sc.FOLDER).rmdir()
        view = self.control().view()
        self.assertEqual((view['available'], view['reason']), (False, 'absent'))
        self.assertEqual(self.db.sandbox.get('calls', []), [])

    def test_exit_1_with_a_valid_document_is_not_installed(self):
        control = self.control('not_installed')
        view = control.view()
        self.assertEqual(
            (view['state'], view['canPause'], view['blocker']),
            ('not_installed', False, sc.NOT_INSTALLED),
        )

    def test_unreadable_status_sends_nothing(self):
        for raw in ('not json', '{"schema": 2, "state": "ready"}', '', '[]'):
            control = self.control('ready', raw=raw, status_exit=0)
            view = control.view()
            self.assertEqual(
                (view['available'], view['reason'], view['blocker']),
                (True, 'unreadable', sc.NOT_READ),
                raw,
            )
            with self.assertRaises(sc.SandboxError):
                control.action({'action': 'pause', 'requestId': rid()})
            self.assertEqual(self.sent(), [])

    def test_an_unknown_state_sends_nothing(self):
        control = self.control('ready', state='hibernating')
        self.assertEqual(control.view()['blocker'], sc.UNKNOWN_STATE)
        with self.assertRaises(sc.SandboxError):
            control.action({'action': 'pause', 'requestId': rid()})
        self.assertEqual(self.sent(), [])

    def test_an_old_reading_shows_but_offers_nothing(self):
        control = self.control('ready')
        self.assertTrue(control.view()['canPause'])
        self.db.sandbox['raw'] = 'not json'
        self.clock[0] += sc.STALE_SECONDS + 1
        view = control.view()
        self.assertEqual((view['stale'], view['canPause'], view['state']), (True, False, 'ready'))

    def test_the_gates_by_state(self):
        for scenario, can in (
            ('ready', dict(canPause=True, canResume=False, canSlots=True, canRepair=False)),
            ('running', dict(canPause=True, canResume=False, canSlots=False, canRepair=False)),
            ('paused', dict(canPause=False, canResume=True, canSlots=True, canRepair=False)),
            ('stopped', dict(canPause=False, canResume=False, canSlots=False, canRepair=False)),
            ('error', dict(canPause=False, canResume=False, canSlots=False, canRepair=False)),
            (
                'not_enrolled',
                dict(canPause=False, canResume=False, canSlots=False, canRepair=False),
            ),
        ):
            self.history.cache(sc.KEY, {'requests': [], 'totals': None, 'running': None})
            view = self.control(scenario).view()
            self.assertEqual({k: view[k] for k in can}, can, scenario)
        # Repair needs saved or reported totals: a first look at a stopped Sandbox has none.
        self.assertIsNone(self.control('stopped').view()['totals'])

    def test_phone_view_offers_no_installer(self):
        view = self.control('ready').view(remote=True)
        self.assertEqual(
            (view['canPause'], view['canSlots'], view['canRepair']), (True, False, False)
        )


class PauseResumeTests(Base):
    def test_pause_reads_first_sends_one_command_and_reads_again(self):
        control = self.control('ready')
        view = self.act(control, action='pause')
        self.assertEqual(self.result(view), ('done', sc.DONE['pause']))
        self.assertEqual(
            self.db.sandbox['calls'][-3:], [['status', '--json'], ['pause'], ['status', '--json']]
        )
        self.assertEqual(self.db.sandbox['state'], 'paused')

    def test_resume(self):
        control = self.control('paused')
        self.assertEqual(self.result(self.act(control, action='resume'))[0], 'done')
        self.assertEqual(self.sent(), [['resume']])

    def test_a_pause_logs_one_command_event_and_no_setting_change(self):
        control = self.control('ready')
        self.act(control, action='pause')
        self.assertEqual([c.args[0] for c in self.emit.call_args_list], ['darkbloom.cmd'])
        call = self.emit.call_args
        self.assertEqual(
            (call.kwargs['kind'], call.kwargs['why'], call.kwargs['result']),
            ('sandbox-pause', 'user', 'ok'),
        )

    def test_the_route_is_not_a_setting_route(self):
        import collector

        self.assertNotIn(sc.PATH, collector.SETTING_ROUTES)

    def test_the_wrong_state_sends_nothing(self):
        for scenario, action in (('paused', 'pause'), ('ready', 'resume'), ('stopped', 'pause')):
            control = self.control(scenario)
            with self.assertRaises(sc.SandboxError):
                control.action({'action': action, 'requestId': rid()})
            self.assertEqual(self.sent(), [], scenario)

    def test_not_installed_and_not_enrolled_get_no_command(self):
        for scenario in ('not_installed', 'not_enrolled'):
            control = self.control(scenario)
            for action in ('pause', 'resume', 'repair'):
                with self.assertRaises(sc.SandboxError):
                    control.action({'action': action, 'requestId': rid()})
            with self.assertRaises(sc.SandboxError):
                control.action(self.slots(1, 1, 3, 2))
            self.assertEqual(self.sent(), [], scenario)

    def slots(self, linux, macos, was_linux, was_macos):
        return {
            'action': 'slots',
            'requestId': rid(),
            'linux': linux,
            'macos': macos,
            'expected': {'linux': was_linux, 'macos': was_macos},
        }

    def test_too_old_add_on_says_so(self):
        control = self.control('too_old')
        view = self.act(control, action='pause')
        self.assertEqual(self.result(view), ('failed', sc.EXIT_WORDS[64]))

    def test_exit_codes_and_their_sentences(self):
        for code in (64, 130):
            control = self.control('ready', exit=code)
            view = self.act(control, action='pause')
            self.assertEqual(self.result(view), ('failed', sc.EXIT_WORDS[code]), code)
        control = self.control('ready', exit=1)
        self.assertEqual(
            self.result(self.act(control, action='pause')),
            ('failed', 'Darkbloom couldn’t do this.'),
        )

    def test_a_timeout_is_outcome_unknown_and_logged_as_one(self):
        control = self.control('ready', hang=True)
        view = self.act(control, action='pause')
        self.assertEqual(self.result(view), ('unknown', sc.TIMED_OUT))
        self.assertEqual(self.emit.call_args.kwargs['result'], 'timeout')

    def test_an_unreadable_status_afterwards_is_outcome_unknown(self):
        control = self.control('ready')
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['pause']:
                self.db.sandbox['raw'] = 'not json'
            return done

        self.o.runner = runner
        view = self.act(control, action='pause')
        self.assertEqual(self.result(view), ('unknown', sc.UNREAD_AFTER))

    def test_the_status_decides_not_the_exit_code(self):
        # Exit 0 but the Sandbox did not pause: not reported as done.
        control = self.control('ready')
        run = self.db.run
        self.o.runner = lambda argv, **kw: (
            self.db.done(argv, kw) if argv[2:3] == ['pause'] else run(argv, **kw)
        )
        self.assertEqual(self.result(self.act(control, action='pause')), ('failed', sc.NOT_REACHED))

    def test_a_missing_command_is_reported(self):
        control = self.control('ready')
        run = self.db.run

        def runner(argv, **kwargs):
            if argv[2:3] == ['pause']:
                raise FileNotFoundError()
            return run(argv, **kwargs)

        self.o.runner = runner
        view = self.act(control, action='pause')
        self.assertEqual(self.result(view), ('failed', sc.MISSING))
        self.assertEqual(self.emit.call_args.kwargs['result'], 'failed')

    def test_stderr_and_stdout_are_never_logged(self):
        control = self.control('ready', exit=2)
        records = []
        handler = logging.Handler()
        handler.emit = records.append
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        old = logging.getLogger().level
        logging.getLogger().setLevel(logging.DEBUG)
        self.addCleanup(logging.getLogger().setLevel, old)
        self.act(control, action='pause')
        for record in records:
            self.assertNotIn(SECRET, record.getMessage())
        self.assertNotIn(SECRET, repr(self.emit.call_args_list))
        self.assertNotIn(SECRET, json.dumps(control.view()))

    def test_the_same_request_id_is_answered_again_and_never_sent_twice(self):
        control = self.control('ready')
        data = {'action': 'pause', 'requestId': rid()}
        control.action(dict(data))
        control.worker.join(10)
        first = control.view()['result']
        again = control.action(dict(data))
        self.assertEqual((again['result'], self.sent()), (first, [['pause']]))
        with self.assertRaises(sc.SandboxError):
            control.action({'action': 'resume', 'requestId': data['requestId']})

    def test_a_second_command_while_one_runs_is_busy(self):
        control = self.control('ready')
        release = threading.Event()
        run = self.db.run

        def runner(argv, **kwargs):
            if argv[2:3] == ['pause']:
                release.wait(10)
            return run(argv, **kwargs)

        self.o.runner = runner
        control.action({'action': 'pause', 'requestId': rid()})
        self.addCleanup(release.set)
        with self.assertRaises(sc.manager.Busy):
            control.action({'action': 'pause', 'requestId': rid()})
        self.assertFalse(control.view()['canPause'])
        release.set()
        control.worker.join(10)

    def test_an_update_in_progress_sends_nothing(self):
        control = self.control('ready')
        self.guard.held = True
        with self.assertRaises(sc.SandboxError):
            control.action({'action': 'pause', 'requestId': rid()})
        self.assertEqual(self.sent(), [])

    def test_bad_requests(self):
        control = self.control('ready')
        for data in (
            None,
            {},
            {'action': 'pause'},
            {'action': 'pause', 'requestId': 'nope'},
            {'action': 'pause', 'requestId': rid(), 'extra': 1},
            {'action': 'stop', 'requestId': rid()},
            {'action': 'slots', 'requestId': rid(), 'linux': 1, 'macos': 1},
        ):
            with self.assertRaises(sc.SandboxError, msg=data):
                control.action(data)
        self.assertEqual(self.sent(), [])


class SlotsTests(Base):
    def slots(self, linux, macos, was=(3, 2)):
        return {
            'action': 'slots',
            'linux': linux,
            'macos': macos,
            'expected': {'linux': was[0], 'macos': was[1]},
        }

    def test_setup_carries_both_counts_yes_and_no_browser(self):
        control = self.control('ready')
        view = self.act(control, **self.slots(5, 1))
        self.assertEqual(self.result(view), ('done', sc.DONE['slots']))
        self.assertEqual(
            self.sent(),
            [['setup', '--yes', '--no-browser', '--linux-slots', '5', '--macos-slots', '1']],
        )
        self.assertEqual(view['totals'], {'linux': 5, 'macos': 1})
        self.assertEqual(self.emit.call_args.kwargs['kind'], 'sandbox-setup')

    def test_a_status_naming_only_macos_still_sends_both_counts(self):
        control = self.control('ready', report_slots=['macos'])
        self.assertEqual(control.view()['totals'], {'linux': 0, 'macos': 2})
        self.act(control, **self.slots(0, 1, was=(0, 2)))
        self.assertEqual(self.sent()[0][-4:], ['--linux-slots', '0', '--macos-slots', '1'])

    def test_expected_that_differs_is_turned_away(self):
        control = self.control('ready')
        with self.assertRaises(sc.SandboxError) as caught:
            control.action({'requestId': rid(), **self.slots(5, 1, was=(4, 2))})
        self.assertEqual(
            str(caught.exception), 'The Sandbox changed. Look at it again before sending this.'
        )
        self.assertEqual(self.sent(), [])

    def test_counts_outside_the_range_or_not_numbers(self):
        control = self.control('ready')
        for linux, macos in ((17, 0), (0, 3), (-1, 1), (0, 0)):
            with self.assertRaises(sc.SandboxError, msg=(linux, macos)):
                control.action({'requestId': rid(), **self.slots(linux, macos)})
        for linux in (True, 1.5, '1', None):
            with self.assertRaises(sc.SandboxError, msg=linux):
                control.action({'requestId': rid(), **self.slots(linux, 1)})
        self.assertEqual(self.sent(), [])

    def test_the_argv_never_goes_out_without_both_counts(self):
        control = self.control('ready')
        for counts in (None, {'linux': 1}, {'linux': 0, 'macos': 0}, {'linux': 17, 'macos': 0}):
            with self.assertRaises((sc.SandboxError, KeyError), msg=counts):
                control.argv('slots', counts)
        # The fake is as strict: a setup missing a count is a usage error.
        self.db.sandbox = sandbox_scenario('ready')
        done = self.db.run(
            [str(self.db.bin), 'sandbox', 'setup', '--yes', '--no-browser', '--macos-slots', '1']
        )
        self.assertEqual(done.returncode, 64)

    def test_not_while_a_job_runs(self):
        control = self.control('paused', jobs_running=1)
        with self.assertRaises(sc.SandboxError) as caught:
            control.action({'requestId': rid(), **self.slots(5, 1)})
        self.assertEqual(str(caught.exception), sc.JOBS)
        self.assertEqual(self.sent(), [])

    def test_a_job_that_starts_during_setup_changes_nothing(self):
        control = self.control('job_starts')
        view = self.act(control, **self.slots(5, 1))
        self.assertEqual(self.result(view), ('failed', sc.EXIT_WORDS[4]))
        self.assertEqual(self.emit.call_args.kwargs['result'], 'busy')

    def test_setup_exit_codes(self):
        cases = (('not_enrolled_exit', 3), ('cant_host', 2), ('exit', 130))
        for name, code in cases:
            over = (
                {'exit': code} if name == 'exit' else {'enrolled': code != 3, 'can_host': code != 2}
            )
            control = self.control('ready', **over)
            view = self.act(control, **self.slots(5, 1))
            self.assertEqual(self.result(view), ('failed', sc.EXIT_WORDS[code]), name)

    def test_setup_timeout_is_unknown_and_nothing_more_is_sent(self):
        control = self.control('ready', hang=True)
        view = self.act(control, **self.slots(5, 1))
        self.assertEqual(self.result(view), ('unknown', sc.TIMED_OUT))
        self.assertEqual(len(self.sent()), 1)

    def test_a_sandbox_that_never_reports_its_counts_leaves_the_outcome_unknown(self):
        control = self.control('ready')
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['setup']:
                self.db.sandbox['report_slots'] = []
            return done

        self.o.runner = runner
        self.assertEqual(self.result(self.act(control, **self.slots(5, 1)))[0], 'unknown')

    def test_setup_has_the_long_timeout_and_pause_the_short_one(self):
        control = self.control('ready')
        self.assertEqual(control.argv('pause', None)[1], 60)
        self.assertEqual(control.argv('slots', {'linux': 1, 'macos': 0})[1], 15 * 60)


class RepairTests(Base):
    def test_repair_in_stopped_without_slots_uses_the_saved_totals(self):
        self.control('ready').view()  # reads and saves 3 and 2
        self.db.sandbox.update(state='stopped', report_slots=[], jobs_running=None, accepting=False)
        control = self.again()
        view = self.act(control, action='repair')
        self.assertEqual(self.result(view), ('done', sc.DONE['repair']))
        self.assertEqual(
            self.sent(),
            [['setup', '--yes', '--no-browser', '--linux-slots', '3', '--macos-slots', '2']],
        )
        self.assertEqual(self.db.sandbox['state'], 'ready')

    def test_repair_without_any_totals_is_refused(self):
        control = self.control('stopped')
        self.assertFalse(control.view()['canRepair'])
        with self.assertRaises(sc.SandboxError) as caught:
            control.action({'action': 'repair', 'requestId': rid()})
        self.assertEqual(str(caught.exception), sc.NO_TOTALS)
        self.assertEqual(self.sent(), [])

    def test_repair_in_error_uses_this_readings_totals(self):
        control = self.control('error', report_slots=['linux', 'macos'])
        self.assertTrue(control.view()['canRepair'])
        self.act(control, action='repair')
        self.assertEqual(self.sent()[0][-4:], ['--linux-slots', '3', '--macos-slots', '2'])

    def test_repair_only_when_stopped_or_in_error(self):
        control = self.control('ready')
        with self.assertRaises(sc.SandboxError):
            control.action({'action': 'repair', 'requestId': rid()})
        self.assertEqual(self.sent(), [])

    def test_a_repair_that_does_not_take_is_not_done(self):
        control = self.control('error', report_slots=['linux', 'macos'], repairs=False)
        view = self.act(control, action='repair')
        self.assertEqual(view['result']['status'], 'failed')

    def test_a_saved_zero_total_is_refused_too(self):
        self.history.cache(
            sc.KEY, {'requests': [], 'totals': {'linux': 0, 'macos': 0}, 'running': None}
        )
        control = self.control('stopped')
        with self.assertRaises(sc.SandboxError):
            control.action({'action': 'repair', 'requestId': rid()})


class PhoneTests(Base):
    def test_pause_and_resume_work_from_the_phone(self):
        control = self.control('ready')
        self.assertEqual(self.result(self.act(control, 'phone', action='pause'))[0], 'done')
        self.assertEqual(self.result(self.act(control, 'phone', action='resume'))[0], 'done')
        self.assertEqual(self.sent(), [['pause'], ['resume']])

    def test_slots_and_repair_from_the_phone_send_no_command(self):
        for scenario, data in (
            (
                'ready',
                {'action': 'slots', 'linux': 1, 'macos': 1, 'expected': {'linux': 3, 'macos': 2}},
            ),
            ('stopped', {'action': 'repair'}),
        ):
            control = self.control(scenario, report_slots=['linux', 'macos'])
            with self.assertRaises(sc.SandboxError) as caught:
                control.action({'requestId': rid(), **data}, 'phone')
            self.assertEqual(str(caught.exception), sc.PHONE)
            self.assertEqual(self.sent(), [])


class RestartTests(Base):
    def test_request_ids_and_totals_survive_a_restart(self):
        control = self.control('ready')
        data = {'action': 'pause', 'requestId': rid()}
        control.action(dict(data))
        control.worker.join(10)
        later = self.again()
        self.assertEqual(later.totals, {'linux': 3, 'macos': 2})
        answer = later.action(dict(data))
        self.assertEqual(answer['result']['status'], 'done')
        self.assertEqual(self.sent(), [['pause']])  # answered again, not sent again

    def test_a_command_running_at_start_is_outcome_unknown_and_nothing_is_sent(self):
        self.db.sandbox = sandbox_scenario('ready')
        record = {'id': rid(), 'kind': 'slots', 'at': self.clock[0]}
        self.history.cache(sc.KEY, {'requests': [], 'totals': None, 'running': record})
        self.db.sandbox['raw'] = 'not json'  # the status does not answer yet
        control = self.again()
        view = control.view()
        self.assertEqual((view['checking'], view['result']['status']), (True, 'unknown'))
        self.assertEqual(view['result']['detail'], sc.INTERRUPTED)
        self.assertEqual(sc.INTERRUPTED, 'Interrupted · checking…')
        with self.assertRaises(sc.SandboxError):  # nothing goes out until a fresh status
            control.action({'action': 'pause', 'requestId': rid()})
        self.assertEqual(self.sent(), [])
        self.db.sandbox['raw'] = None
        self.clock[0] += sc.CHECK_SECONDS + 1
        view = control.view()
        self.assertFalse(view['checking'])
        self.assertIn('ready', view['result']['detail'])
        self.assertEqual(view['result']['status'], 'unknown')

    def test_a_request_interrupted_by_a_restart_is_answered_again_with_its_own_id(self):
        control = self.control('ready')
        data = {'action': 'pause', 'requestId': rid()}
        saved = []
        run = self.db.run

        def runner(argv, **kwargs):
            if argv[2:3] == ['pause']:
                saved.append(self.history.cache(sc.KEY))
            return run(argv, **kwargs)

        self.o.runner = runner
        control.action(dict(data))
        control.worker.join(10)
        self.history.cache(sc.KEY, saved[0])  # BloomGauge closed while the pause ran
        later = self.again()
        self.assertEqual(later.action(dict(data))['result']['status'], 'unknown')
        with self.assertRaises(sc.SandboxError):  # the same ID for another change is still refused
            later.action({**data, 'action': 'resume'})
        self.assertEqual(self.sent(), [['pause']])

    def test_a_restart_with_nothing_running_keeps_the_last_result(self):
        control = self.control('ready')
        self.act(control, action='pause')
        view = self.again().view()
        self.assertEqual((view['result']['status'], view['checking']), ('done', False))

    def test_a_damaged_record_is_ignored(self):
        for saved in (
            'x',
            [],
            {'requests': 'x', 'totals': 'x', 'running': 3},
            {'requests': [{'id': 1}], 'totals': {'linux': True, 'macos': 1}},
        ):
            self.history.cache(sc.KEY, saved)
            control = self.control('ready')
            self.assertEqual((control.requests, control.totals), ([], None), saved)


class HTTPTests(test_remote.RemoteHTTPBase):
    """The same checks as the model controls; the phone may pause and resume only."""

    def setUp(self):
        super().setUp()
        self.mac = Mac()
        self.addCleanup(self.mac.stop)
        self.db = self.mac.darkbloom
        self.db.sandbox = sandbox_scenario('ready')
        (self.mac.home / sc.FOLDER).mkdir()
        self.history = History(self.mac.home / 'http.sqlite3')
        self.addCleanup(self.history.close)
        o = types.SimpleNamespace(
            home=self.mac.home,
            binary=self.db.bin,
            runner=self.db.run,
            h=self.history,
            update_guard=Guard(),
            lock=threading.RLock(),
            state={},
            save=lambda: None,
        )
        self.control = sc.SandboxControl(o)
        self.collector = self.local.RequestHandlerClass.collector
        self.original = self.collector.sandbox_control
        self.collector.sandbox_control = self.control
        patcher = mock.patch.object(bloom_events, 'emit')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.write = {
            **self.headers,
            'Content-Type': 'application/json',
            'X-Bloom-Action': sc.ACTION,
            'Origin': 'https://' + test_remote.HOST + ':8443',
        }
        self.mac_headers = {'Content-Type': 'application/json', 'X-Bloom-Action': sc.ACTION}

    def tearDown(self):
        self.collector.sandbox_control = self.original
        self.collector.close()
        self.collector.history.close()
        super().tearDown()

    def post(self, server, headers, **data):
        return self.read(
            server, sc.PATH, headers, json.dumps({'requestId': rid(), **data}).encode()
        )

    def sent(self):
        return [c for c in self.db.sandbox.get('calls', []) if c[0] != 'status']

    def test_get_on_the_mac_and_the_owners_phone(self):
        for server, headers, remote in ((self.local, {}, False), (self.phone, self.headers, True)):
            with self.read(server, sc.PATH, headers) as response:
                view = json.load(response)
            self.assertEqual((view['state'], view['remote']), ('ready', remote))
        self.denied(
            self.phone, sc.PATH, {**self.headers, 'Tailscale-User-Login': 'other@example.com'}
        )

    def test_the_phone_pauses_and_the_answer_is_the_new_status(self):
        with self.post(self.phone, self.write, action='pause') as response:
            self.assertEqual(response.status, 200)
        self.control.worker.join(10)
        with self.read(self.phone, sc.PATH, self.headers) as response:
            view = json.load(response)
        self.assertEqual((view['state'], view['result']['status']), ('paused', 'done'))

    def test_the_phone_cannot_change_counts_or_repair(self):
        for data in (
            {'action': 'slots', 'linux': 1, 'macos': 1, 'expected': {'linux': 3, 'macos': 2}},
            {'action': 'repair'},
        ):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.post(self.phone, self.write, **data)
            self.assertEqual(caught.exception.code, 400)
            self.assertEqual(json.load(caught.exception), {'error': sc.PHONE})
        self.assertEqual(self.sent(), [])

    def test_403s(self):
        body = json.dumps({'requestId': rid(), 'action': 'pause'}).encode()
        for change in (
            {'Origin': 'null'},
            {'Origin': 'https://foreign.example'},
            {'Tailscale-User-Login': 'foreign@example.com'},
            {'X-Bloom-Action': 'model-slots'},
        ):
            self.denied(self.phone, sc.PATH, {**self.write, **change}, body)
        self.denied(
            self.phone, sc.PATH, {k: v for k, v in self.write.items() if k != 'Origin'}, body
        )
        self.denied(self.local, sc.PATH, {**self.mac_headers, 'X-Bloom-Action': 'optimizer'}, body)
        handler = self.local.RequestHandlerClass
        handler.session_token = 'secret'
        try:
            self.denied(self.local, sc.PATH, self.mac_headers, body)
        finally:
            handler.session_token = ''
        self.assertEqual(self.sent(), [])

    def test_a_bad_body_is_400(self):
        for body in (b'not json', json.dumps({'action': 'pause'}).encode(), b'x' * 2000):
            with self.assertRaises(urllib.error.HTTPError, msg=body[:20]) as caught:
                self.read(self.local, sc.PATH, self.mac_headers, body)
            self.assertEqual(caught.exception.code, 400)

    def test_409_while_another_command_runs_and_503_when_it_cannot_be_confirmed(self):
        fake = mock.Mock()
        self.collector.sandbox_control = fake
        fake.action.side_effect = sc.manager.Busy(sc.RUNNING)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(self.local, self.mac_headers, action='pause')
        self.assertEqual(caught.exception.code, 409)
        self.assertEqual(json.load(caught.exception)['code'], 'busy')
        fake.action.side_effect = RuntimeError('secret detail')
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(self.local, self.mac_headers, action='pause')
        self.assertEqual(caught.exception.code, 503)
        self.assertNotIn('secret detail', json.dumps(json.load(caught.exception)))

    def test_the_mac_turns_the_switch_on_and_the_phone_cannot(self):
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.post(self.phone, self.write, action='auto', on=True)
        body = json.load(caught.exception)
        self.assertEqual((caught.exception.code, body['error']), (400, sc.PHONE))
        with self.post(self.local, self.mac_headers, action='auto', on=True) as response:
            self.assertTrue(json.load(response)['autoRepair'])

    def test_setup_preview_offers_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        try:
            with self.read(self.local, sc.PATH) as response:
                self.assertFalse(json.load(response)['available'])
            self.denied(self.local, sc.PATH, self.mac_headers, b'{}')
        finally:
            handler.setup_preview = False
        self.assertEqual(self.db.sandbox.get('calls', []), [])


class StuckTests(Base):
    """A slot taken with no job (plan 3b): the rule, the switch, the back-off, the one notice."""

    def switch(self, on=True):
        self.o.state[sc.SETTING] = {'enabled': on, 'at': 1, 'source': 'mac'}

    def step(self, control, n=1, seconds=61):
        for _ in range(n):
            self.clock[0] += seconds
            control.tick()
            if control.worker is not None:
                control.worker.join(10)

    def repairs(self):
        return [c for c in self.sent() if c[:2] == ['setup', '--yes']]

    def test_five_minutes_of_readings_make_it_stuck_and_less_does_not(self):
        control = self.control('stuck')
        self.step(control, 5)  # readings over 244 s
        self.assertFalse(control.view()['stuck'])
        self.step(control)  # 305 s, six readings
        self.assertTrue(control.view()['stuck'])
        self.assertTrue(control.view()['canRepair'])

    def test_agent_sessions_true_with_no_workspace_is_stuck_but_a_workspace_is_not(self):
        control = self.control('stuck', agent_sessions=True, workspaces=0)
        self.step(control, 6)
        self.assertTrue(control.view()['stuck'])
        busy = self.control('stuck', workspaces=1)
        self.step(busy, 8)
        self.assertFalse(busy.view()['stuck'])

    def test_a_job_running_for_the_taken_slot_is_not_stuck(self):
        control = self.control('running')
        self.step(control, 8)
        self.assertFalse(control.view()['stuck'])

    def test_one_healthy_reading_resets_the_run(self):
        control = self.control('stuck')
        self.step(control, 4)
        self.db.sandbox['used'] = {'linux': 0, 'macos': 0}
        self.step(control)
        self.db.sandbox['used'] = {'linux': 0, 'macos': 1}
        self.step(control, 5)
        self.assertFalse(control.view()['stuck'])
        self.step(control)
        self.assertTrue(control.view()['stuck'])

    def test_a_gap_between_readings_restarts_the_run(self):
        control = self.control('stuck')
        self.step(control, 5)
        self.step(control, 1, seconds=sc.GAP_SECONDS + 60)
        self.assertFalse(control.view()['stuck'])

    def test_switch_off_sends_nothing(self):
        control = self.control('stuck', repairs=False)
        self.step(control, 12)
        self.assertEqual(self.sent(), [])
        self.assertFalse(control.view()['autoRepair'])
        self.o.state[sc.SETTING] = 'garbage'  # an unreadable setting is off
        self.step(control, 2)
        self.assertEqual(self.sent(), [])

    def test_switch_on_repairs_with_unchanged_counts_and_says_recovery(self):
        self.switch()
        control = self.control('stuck')
        self.step(control, 6)
        self.assertEqual(len(self.repairs()), 1)
        self.assertIn('--linux-slots', self.repairs()[0])
        self.assertEqual(self.repairs()[0][-4:], ['--linux-slots', '3', '--macos-slots', '2'])
        events = [c for c in self.cmd_events() if c['kind'] == 'sandbox-setup']
        self.assertEqual([e['why'] for e in events], ['recovery'])
        self.assertFalse(control.view()['stuck'])  # the slot was freed

    def cmd_events(self):
        return [c.kwargs for c in self.emit.call_args_list if c.args[0] == 'darkbloom.cmd']

    def test_the_button_says_user(self):
        control = self.control('stuck')
        self.step(control, 6)
        self.act(control, action='repair')
        events = [c for c in self.cmd_events() if c['kind'] == 'sandbox-setup']
        self.assertEqual([e['why'] for e in events], ['user'])

    def next_attempt(self, control):
        """Tick a minute at a time until one more repair has been sent; the back-off it set."""
        before = control.episode['tries']
        for _ in range(60):
            self.step(control)
            if control.episode['tries'] > before:
                return control.episode['next'] - self.clock[0]
        self.fail('no repair was sent')

    def test_backoff_grows_and_one_hour_of_health_resets_it(self):
        self.switch()
        control = self.control('stuck', exit=4)  # refused each time, so no repair has failed
        self.assertAlmostEqual(self.next_attempt(control), 60, delta=2)
        # the slot stays taken for good; each try waits at most the ceiling (rng is 1.0 here)
        for want in (120, 240, 480, 960, 1800, 1800):
            self.assertAlmostEqual(self.next_attempt(control), want, delta=2)
        self.db.sandbox['used'] = {'linux': 0, 'macos': 0}
        self.step(control)
        self.step(control, 1, seconds=sc.HEALTHY_RESET_SECONDS)
        self.assertEqual(control.episode['tries'], 0)

    def test_the_numbers_equal_the_guardians(self):
        try:
            import guardian_budget
        except ImportError:  # the public build
            self.skipTest('no guardian modules')
        self.assertEqual(sc.BACKOFF_BASE_SECONDS, guardian_budget.BACKOFF_BASE_SECONDS)
        self.assertEqual(sc.BACKOFF_CAP_SECONDS, guardian_budget.BACKOFF_CAP_SECONDS)
        self.assertEqual(sc.HEALTHY_RESET_SECONDS, guardian_budget.HEALTHY_RESET_SECONDS)
        import stall_recovery

        self.assertEqual(sc.STUCK_SECONDS, stall_recovery.SILENCE_SECONDS)

    def test_exit_4_is_not_an_attempt(self):
        self.switch()
        control = self.control('stuck', repairs=False, exit=4)
        self.step(control, 6)
        self.assertEqual(len(self.repairs()), 1)
        self.assertEqual(control.episode['attempts'], 0)
        # Ten more minutes of passes: the installer waits 1, 2, then 4 minutes, not 15 seconds.
        self.step(control, 40, seconds=15)
        self.assertEqual(len(self.repairs()), 4)
        self.assertEqual((control.episode['attempts'], control.notices), (0, []))

    def test_a_missing_command_or_an_unsaved_record_backs_off_too(self):
        self.switch()
        run, tried = self.db.run, []

        def runner(argv, **kwargs):
            if argv[2:3] == ['setup']:
                tried.append(argv)
                raise FileNotFoundError(argv[0])
            return run(argv, **kwargs)

        control = self.control('stuck')
        self.o.runner = runner
        self.step(control, 6)
        self.step(control, 40, seconds=15)
        self.assertEqual(len(tried), 4)
        self.assertEqual((control.episode['attempts'], control.notices), (0, []))
        self.o.runner = run
        self.history.cache(sc.KEY, {})
        control = self.control('stuck')
        with mock.patch.object(self.history, 'cache', side_effect=OSError('disk')):
            self.step(control, 6)
            self.step(control, 40, seconds=15)
        self.assertEqual([r['detail'] for r in control.requests], [sc.NOT_SAVED] * 4)
        self.assertEqual((self.repairs(), control.episode['attempts']), ([], 0))

    def test_a_timeout_blocks_sends_until_a_fresh_status(self):
        self.switch()
        control = self.control('stuck', repairs=False)
        self.step(control, 5)
        with mock.patch.object(sc, 'SETUP_TIMEOUT', 1):
            self.db.sandbox['hang'] = True
            self.step(control)
        self.assertIsNotNone(control.unsure_at)
        self.assertEqual(len(self.repairs()), 1)
        self.db.sandbox['hang'] = False
        self.clock[0] = control.episode['next'] + 1
        control.unsure_at = self.clock[0] + 1000  # no status has answered since
        self.step(control, 1, seconds=0)
        self.assertEqual(len(self.repairs()), 1)
        control.unsure_at = None
        self.step(control, 1, seconds=0)
        self.assertEqual(len(self.repairs()), 2)

    def test_a_slot_that_never_frees_gets_two_repairs_until_a_new_episode(self):
        self.switch()
        control = self.control('stuck', repairs=False)
        self.step(control, 24 * 60, seconds=60)
        self.assertEqual((len(self.repairs()), len(control.notices)), (2, 1))
        control = self.again()  # a restart is no new episode
        self.step(control, 10)
        self.assertEqual(len(self.repairs()), 2)
        self.db.sandbox['state'] = 'paused'
        self.step(control)
        self.db.sandbox['state'] = 'ready'
        self.step(control, 6)
        self.assertEqual(len(self.repairs()), 3)

    def test_a_repair_that_cannot_be_sent_reads_the_status_once_a_minute(self):
        self.switch()
        for over in ({'jobs_running': 1, 'used': {'linux': 1, 'macos': 1}}, {'linux': 17}):
            control = self.control('stuck', **over)
            self.step(control, 240, seconds=15)
            self.assertTrue(control.view()['stuck'], over)
            self.assertEqual((len(self.reads()), self.sent()), (60, []), over)
        self.o.state.clear()
        control = self.control('stuck')
        self.step(control, 6)  # stuck, switch off
        self.switch()
        self.db.sandbox['raw'] = 'not json'
        before = len(self.reads())
        self.step(control, 36, seconds=15)  # nine minutes: the last reading isn't stale yet
        self.assertLessEqual(len(self.reads()) - before, 10)

    def test_one_notice_per_episode_after_the_second_failed_repair(self):
        self.switch()
        control = self.control('stuck', repairs=False)
        self.step(control, 6)
        self.assertEqual(control.notices, [])
        self.clock[0] = control.episode['next'] + 1
        self.step(control, 1, seconds=0)
        self.step(control, 1)
        self.assertEqual(len(control.notices), 1)
        self.clock[0] = control.episode['next'] + 1
        self.step(control, 3, seconds=0)
        self.step(control, 3)
        self.assertEqual(len(control.notices), 1)
        push = mock.Mock()
        push.enqueue_notice.return_value = True
        control.send_pending('owner', 'device', push, self.clock[0])
        self.assertEqual(push.enqueue_notice.call_count, 1)
        self.assertEqual(control.notices, [])
        self.assertEqual(push.enqueue_notice.call_args.args[2], sc.NOTICE_TITLE)

    def test_a_pause_ends_the_episode(self):
        control = self.control('stuck', repairs=False)
        self.step(control, 6)
        self.assertIsNotNone(control.episode['id'])
        send = control.send

        def later(*a, **k):
            code = send(*a, **k)
            self.clock[0] += 1  # the next reading is a moment after the one before
            return code

        control.send = later
        self.act(control, action='pause')
        self.assertIsNone(control.episode['id'])
        self.assertEqual(control.episode['attempts'], 0)

    def test_after_a_restart_the_switch_attempts_and_next_try_are_the_same(self):
        saved = {}
        self.o.save = lambda: saved.update(copy.deepcopy(self.o.state))
        control = self.control('stuck', repairs=False)
        self.act(control, action='auto', on=True)
        self.step(control, 6)
        later = self.again()
        self.o.state = saved
        self.assertTrue(sc.enabled(self.o.state))
        self.assertEqual(
            [later.episode[k] for k in ('tries', 'attempts', 'next')],
            [control.episode[k] for k in ('tries', 'attempts', 'next')],
        )
        self.assertGreaterEqual(later.episode['attempts'], 1)

    def test_a_failed_save_leaves_the_switch_as_it_was(self):
        def boom():
            raise OSError('disk')

        self.o.save = boom
        control = self.control('stuck')
        with self.assertRaises(OSError):
            control.action({'action': 'auto', 'requestId': rid(), 'on': True})
        self.assertFalse(sc.enabled(self.o.state))
        self.assertEqual(self.emit.call_args.kwargs, {'name': 'sandbox', 'result': 'failed'})

    def test_only_auto_logs_a_setting_change(self):
        control = self.control('ready')
        self.act(control, action='pause')
        self.assertEqual([c for c in self.emit.call_args_list if c.args[0] == 'setting.change'], [])
        view = self.act(control, action='auto', on=True)
        self.assertTrue(view['autoRepair'])
        self.assertEqual(
            self.emit.call_args_list[-1], mock.call('setting.change', name='sandbox', result='ok')
        )
        self.assertEqual(self.result(view), ('done', sc.AUTO_DONE[True]))

    def test_auto_is_the_macs_and_idempotent(self):
        control = self.control('ready')
        with self.assertRaises(sc.SandboxError) as caught:
            control.action({'action': 'auto', 'requestId': rid(), 'on': True}, 'phone')
        self.assertEqual(str(caught.exception), sc.PHONE)
        self.assertFalse(sc.enabled(self.o.state))
        data = {'action': 'auto', 'requestId': rid(), 'on': True}
        control.action(dict(data))
        self.o.state.clear()
        control.action(dict(data))  # a retry: answered again, not applied again
        self.assertFalse(sc.enabled(self.o.state))
        with self.assertRaises(sc.SandboxError):
            control.action({**data, 'on': False})
        for bad in ({'on': 1}, {'on': None}, {'extra': 1}):
            with self.assertRaises(sc.SandboxError):
                control.action({'action': 'auto', 'requestId': rid(), 'on': True, **bad})

    def test_repair_is_refused_when_nothing_is_wrong(self):
        control = self.control('ready')
        with self.assertRaises(sc.SandboxError) as caught:
            control.action({'action': 'repair', 'requestId': rid()})
        self.assertIn('doesn’t need', str(caught.exception))
        self.assertEqual(self.sent(), [])

    def test_no_repair_by_itself_during_an_app_update(self):
        self.switch()
        control = self.control('stuck', repairs=False)
        self.guard.held = True
        self.step(control, 8)
        self.assertEqual(self.sent(), [])


EPISODE = {
    'id': 5, 'tries': 3, 'attempts': 2, 'next': 9.0, 'noticed': False, 'healthyAt': 7.0,
}  # fmt: skip


def pause_and_lose_the_status(test, control):
    """Another device's Pause, whose own status read afterwards is unreadable."""
    run, before = test.db.run, test.o.runner

    def runner(argv, **kwargs):
        done = run(argv, **kwargs)
        if argv[2:3] == ['status'] and test.sent()[-1:] == [['pause']]:
            return subprocess.CompletedProcess(argv, 0, 'not json', '')
        return done

    test.o.runner = runner
    test.act(control, 'phone', action='pause')
    test.o.runner = before


class ReviewTests(Base):
    """What the review found: repair's answers, the gates of the automatic repair, the episode."""

    switch, step, repairs = StuckTests.switch, StuckTests.step, StuckTests.repairs

    def test_repair_of_a_stuck_slot_says_done_only_when_the_slot_is_free(self):
        for code in (4, 2, 3, 1, 130, 64):
            control = self.control('stuck', exit=code)
            self.step(control, 6)
            view = self.act(control, action='repair')
            self.assertEqual(
                self.result(view), ('failed', sc.EXIT_WORDS.get(code, sc.OTHER_EXIT)), code
            )
        control = self.control('stuck', repairs=False)  # exit 0, the slot still taken
        self.step(control, 6)
        self.assertEqual(
            self.result(self.act(control, action='repair')), ('failed', sc.STILL_TAKEN)
        )
        control = self.control('stuck')
        self.step(control, 6)
        self.assertEqual(
            self.result(self.act(control, action='repair')), ('done', sc.DONE['repair'])
        )

    def test_a_repair_that_ends_paused_is_not_running_again(self):
        control = self.control('stuck')
        self.step(control, 6)
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['setup']:
                self.db.sandbox['state'] = 'paused'
            return done

        self.o.runner = runner
        self.assertEqual(
            self.result(self.act(control, action='repair')), ('failed', sc.NOT_REACHED)
        )

    def test_slots_with_a_failing_installer_is_failed_even_when_the_status_looks_well(self):
        control = self.control('ready', exit=1)
        view = self.act(
            control, action='slots', linux=5, macos=1, expected={'linux': 3, 'macos': 2}
        )
        self.assertEqual(self.result(view), ('failed', sc.OTHER_EXIT))

    def test_a_resume_that_lands_in_downloading_images_took(self):
        control = self.control('paused')
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['resume']:
                self.db.sandbox['state'] = 'downloading_images'
            return done

        self.o.runner = runner
        self.assertEqual(
            self.result(self.act(control, action='resume')), ('done', sc.DONE['resume'])
        )

    def test_a_status_that_lags_a_finished_resume_is_read_again(self):
        control = self.control('paused')
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['resume']:
                self.db.sandbox['state'] = 'paused'
            return done

        def wait(seconds):
            self.waits.append(seconds)
            self.db.sandbox['state'] = 'ready'

        self.o.runner, control.wait = runner, wait
        self.assertEqual(
            self.result(self.act(control, action='resume')), ('done', sc.DONE['resume'])
        )
        self.assertEqual(self.waits, [1])

    def unsettled(self, code=0):
        """A resume that leaves the status paused: the result and how many reads followed it."""
        control = self.control('paused')
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['resume']:
                self.db.sandbox.update(state='paused', calls=[])
                done.returncode = code
            return done

        self.o.runner = runner
        return self.result(self.act(control, action='resume')), len(self.reads())

    def test_a_resume_that_never_shows_stops_after_ten_reads(self):
        self.assertEqual(self.unsettled(), (('failed', sc.NOT_REACHED), 10))
        self.assertEqual(self.waits, [1] * 9)

    def test_slow_reads_stop_after_ten_seconds(self):
        with mock.patch.object(sc.time, 'monotonic', side_effect=itertools.count(0, 6).__next__):
            self.assertEqual(self.unsettled()[0], ('failed', sc.NOT_REACHED))
        self.assertLess(len(self.waits), 3)

    def test_a_failed_command_is_read_once(self):
        (status, _), reads = self.unsettled(code=1)
        self.assertEqual((status, reads, self.waits), ('failed', 1, []))

    def test_the_switch_or_an_update_changing_during_the_forced_read_sends_nothing(self):
        for change in (
            lambda: self.o.state.update({sc.SETTING: {'enabled': False}}),
            lambda: setattr(self.guard, 'held', True),
        ):
            self.guard.held = False
            self.o.state.clear()
            control = self.control('stuck', repairs=False)
            self.step(control, 6)  # stuck, switch off
            self.switch()
            real = control.look

            def look(force=False, real=real, change=change):
                reading = real(force)
                if force:
                    change()
                return reading

            control.look = look
            self.step(control)
            self.assertEqual(self.repairs(), [])

    def test_a_command_during_the_forced_read_sends_no_repair(self):
        def pause(control):
            self.act(control, action='pause')

        def pause_with_no_status_after(control):
            pause_and_lose_the_status(self, control)

        def pause_that_times_out(control):
            self.db.sandbox['hang'] = True
            pause(control)
            self.db.sandbox['hang'] = False

        def unknown_outcome(control):
            control.unsure_at = self.clock[0]

        run = self.db.run
        for change in (
            pause,
            pause_with_no_status_after,
            pause_that_times_out,
            unknown_outcome,
        ):
            self.o.runner = run
            self.o.state.clear()
            control = self.control('stuck')
            self.step(control, 6)  # stuck, switch off
            self.switch()
            todo = [change]

            def runner(argv, control=control, todo=todo, **kwargs):
                done = run(argv, **kwargs)  # the status from before the change, answered after it
                if argv[2:3] == ['status'] and todo:
                    todo.pop()(control)
                return done

            self.o.runner = runner
            self.step(control, 1, seconds=15)  # not due: the only read is the forced one
            self.assertEqual((todo, self.repairs()), ([], []), change.__name__)
            if change is not unknown_outcome:
                self.assertEqual(self.sent(), [['pause']], change.__name__)

    def test_a_pause_during_the_read_of_a_pressed_repair_sends_no_installer(self):
        control = self.control('stuck')
        self.step(control, 6)
        run, todo = self.db.run, [True]

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)  # the status from before the pause, answered after it
            if argv[2:3] == ['status'] and todo:
                todo.pop()
                pause_and_lose_the_status(self, control)
            return done

        self.o.runner = runner
        with self.assertRaises(sc.manager.Busy) as caught:
            control.action({'action': 'repair', 'requestId': rid()})
        self.assertEqual(str(caught.exception), sc.CHANGED)
        self.assertEqual((todo, self.sent()), ([], [['pause']]))

    def test_a_slow_older_status_does_not_replace_a_newer_one(self):
        control = self.control('stuck')
        run, todo = self.db.run, [True]

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['status'] and todo:
                todo.pop()
                self.db.sandbox['state'] = 'paused'
                self.clock[0] += 5
                control.look(force=True)  # started later, answers first
            return done

        self.o.runner = runner
        slow = control.look(force=True)
        self.assertEqual((slow['state'], slow['readAt']), ('paused', self.clock[0]))
        self.assertEqual(control.watch.current()[0], slow)
        self.assertEqual(control.view()['state'], 'paused')
        self.clock[0] -= 3600  # the clock was set back: a new answer still counts
        self.db.sandbox['state'] = 'ready'
        self.assertEqual(control.look(force=True)['state'], 'ready')

    def test_a_repair_that_freed_the_slot_is_not_one_that_failed(self):
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['setup']:
                self.db.sandbox['raw'] = 'not json'  # the status right after can't tell
            elif self.db.sandbox['raw']:
                self.db.sandbox['raw'] = None
            return done

        self.switch()
        # 6: taken again before another reading; blind: only a later reading shows the slot free.
        for blind, passes in ((False, 8), (False, 6), (True, 8)):
            self.history.cache(sc.KEY, {})
            control = self.control('stuck')
            self.o.runner = runner if blind else run
            for _ in range(3):  # three stuck spells, each freed by its repair
                self.db.sandbox['used'] = {'linux': 0, 'macos': 1}
                self.step(control, passes)
            self.assertEqual((len(self.repairs()), control.notices), (3, []), (blind, passes))
            self.assertEqual(control.episode['attempts'], 0)

    def test_repair_of_a_stuck_slot_is_unknown_when_the_status_cannot_show_it_free(self):
        run = self.db.run
        for after in ({'report_slots': []}, {'accepting': False}, {'jobs_running': None}):
            self.o.runner = run
            control = self.control('stuck')
            self.step(control, 6)

            def runner(argv, after=after, **kwargs):
                done = run(argv, **kwargs)
                if argv[2:3] == ['setup']:
                    self.db.sandbox.update(after)
                return done

            self.o.runner = runner
            view = self.act(control, action='repair')
            self.assertEqual(self.result(view), ('unknown', sc.NOT_SHOWN), after)
        self.assertNotIn('answer', sc.NOT_SHOWN)  # the Sandbox did answer

    def test_slots_that_did_not_take_are_not_done(self):
        control = self.control('ready')
        run = self.db.run

        def runner(argv, **kwargs):
            done = run(argv, **kwargs)
            if argv[2:3] == ['setup']:
                self.db.sandbox['linux'] = 3  # exit 0, the old count still there
            return done

        self.o.runner = runner
        view = self.act(
            control, action='slots', linux=5, macos=1, expected={'linux': 3, 'macos': 2}
        )
        self.assertEqual(self.result(view), ('failed', sc.NOT_REACHED))

    def test_a_repair_of_a_stopped_sandbox_is_no_try_at_a_stuck_slot(self):
        control = self.control('ready')
        control.view()  # the totals are known
        self.db.sandbox.update(state='stopped', report_slots=[], jobs_running=None, accepting=False)
        self.act(control, action='repair')
        self.assertEqual(len(self.repairs()), 1)
        self.assertEqual((control.episode['tries'], control.episode['next']), (0, 0))

    def test_the_switch_turned_on_starts_without_an_old_back_off(self):
        control = self.control('stuck', repairs=False)
        self.step(control, 6)
        self.act(control, action='repair')
        self.assertGreater(control.episode['next'], self.clock[0])
        self.act(control, action='auto', on=True)
        self.step(control, 1, seconds=1)
        self.assertEqual(len(self.repairs()), 2)

    def test_the_switch_needs_the_add_on(self):
        control = self.control('ready')
        (self.mac.home / sc.FOLDER).rmdir()
        with self.assertRaises(sc.SandboxError) as caught:
            control.action({'action': 'auto', 'requestId': rid(), 'on': True})
        self.assertEqual(str(caught.exception), sc.NOT_INSTALLED)
        self.assertFalse(sc.enabled(self.o.state))

    def test_an_action_that_is_not_text_is_a_bad_request(self):
        control = self.control('ready')
        for action in (['pause'], {'pause': 1}, None, 3):
            with self.assertRaises(sc.SandboxError) as caught:
                control.action({'action': action, 'requestId': rid()})
            self.assertEqual(str(caught.exception), sc.BAD_REQUEST)

    def test_two_short_stuck_spells_are_not_one_long_episode(self):
        control = self.control('stuck')
        self.step(control, 6)
        control.episode['tries'] = 1  # a repair freed it
        self.db.sandbox['used'] = {'linux': 0, 'macos': 0}
        self.step(control)  # well: the hour starts
        self.db.sandbox['used'] = {'linux': 0, 'macos': 1}
        self.step(control, 1, seconds=1800)  # one clean-up reading, not a stuck slot
        self.db.sandbox['used'] = {'linux': 0, 'macos': 0}
        self.step(control, 1, seconds=1800)
        self.assertEqual(control.episode['tries'], 0)  # an hour with no stuck slot

    def test_a_saved_episode_missing_its_id_or_healthy_time_still_loads(self):
        for left_out in ('id', 'healthyAt'):
            episode = dict(EPISODE)
            del episode[left_out]
            self.history.cache(sc.KEY, {'episode': episode})
            control = self.control('ready')
            self.assertEqual((control.episode['attempts'], control.episode['next']), (2, 9.0))

    def test_a_saved_episode_with_no_tries_is_a_fresh_one(self):
        self.assertEqual(sc.load_episode(EPISODE)['tries'], 3)
        episode = {k: v for k, v in EPISODE.items() if k != 'tries'}
        self.assertEqual(sc.load_episode(episode), sc.new_episode())

    def test_a_saved_working_request_with_nothing_running_is_unknown(self):
        record = {
            'id': rid(), 'signature': 'x', 'kind': 'pause', 'status': 'working',
            'detail': sc.WORKING['pause'], 'at': self.clock[0],
        }  # fmt: skip
        self.history.cache(sc.KEY, {'requests': [record], 'running': None})
        view = self.control('ready').view()
        self.assertEqual(view['result']['status'], 'unknown')
        self.assertTrue(view['canPause'])

    def test_a_finished_result_is_shown_for_a_few_minutes_only(self):
        control = self.control('ready')
        self.act(control, action='pause')
        self.assertIsNotNone(control.view()['result'])
        self.clock[0] += sc.RESULT_SECONDS + 1
        later = control.view()
        self.assertIsNone(later['result'])
        self.assertIsNotNone(later['lastRequestId'])  # the answer is kept for a retried ID
        self.assertIsNone(self.again().view()['result'])

    def test_repair_shown_but_not_pressable_says_why(self):
        view = self.control('stopped').view()
        self.assertEqual((view['canRepair'], view['repairBlocker']), (False, sc.NO_TOTALS))
        control = self.control(
            'stuck', state='running', jobs_running=1, used={'linux': 0, 'macos': 2}
        )
        self.step(control, 6)
        view = control.view()
        self.assertEqual(
            (view['stuck'], view['canRepair'], view['repairBlocker']), (True, False, sc.JOBS)
        )
        with self.assertRaises(sc.SandboxError) as caught:
            control.action({'action': 'repair', 'requestId': rid()})
        self.assertEqual(str(caught.exception), sc.JOBS)
        self.assertEqual(self.sent(), [])
        self.assertIsNone(self.control('ready').view()['repairBlocker'])  # no repair is offered
        control = self.control('stuck')
        self.step(control, 6)
        self.assertIsNone(control.view()['repairBlocker'])

    def test_totals_above_the_installers_range_send_nothing_and_say_so(self):
        self.switch()
        control = self.control('stuck', repairs=False, linux=20)
        self.step(control, 8)
        self.assertEqual((self.sent(), control.requests), ([], []))
        self.assertEqual(control.view()['repairBlocker'], sc.TOO_MANY)

    def test_an_empty_slots_answer_keeps_the_last_known_totals(self):
        control = self.control('ready')
        control.view()
        self.db.sandbox['raw'] = json.dumps(
            {'schema': 1, 'installed': True, 'state': 'stopped', 'slots': {}}
        )
        self.clock[0] += sc.CHECK_SECONDS + 1
        view = control.view()
        self.assertEqual((control.totals, view['canRepair']), ({'linux': 3, 'macos': 2}, True))
        self.db.sandbox['raw'] = None
        self.db.sandbox.update(state='stopped', report_slots=[], jobs_running=None, accepting=False)
        self.act(control, action='repair')
        self.assertEqual(self.sent()[0][-4:], ['--linux-slots', '3', '--macos-slots', '2'])

    def test_a_request_id_sent_twice_at_once_is_sent_once(self):
        control = self.control('ready')
        one = rid()
        control.begin(one, 'sig', 'pause', None, 'user')
        control.worker.join(10)
        with self.assertRaises(sc.manager.Busy):
            control.begin(one, 'sig', 'pause', None, 'user')
        self.assertEqual(self.sent(), [['pause']])

    def test_a_command_is_not_sent_when_its_record_cannot_be_saved(self):
        control = self.control('ready')
        with mock.patch.object(self.history, 'cache', side_effect=OSError('disk')):
            view = self.act(control, action='pause')
        self.assertEqual(self.result(view), ('failed', sc.NOT_SAVED))
        self.assertEqual(self.sent(), [])

    def test_the_running_command_is_saved_before_it_is_sent(self):
        control = self.control('ready')
        seen = []
        run = self.db.run

        def runner(argv, **kwargs):
            if argv[2:3] == ['pause']:
                seen.append((self.history.cache(sc.KEY) or {}).get('running'))
            return run(argv, **kwargs)

        self.o.runner = runner
        self.act(control, action='pause')
        self.assertEqual([r and r['kind'] for r in seen], ['pause'])

    # -- one test per gate of the automatic repair, each counting the installers sent --

    def test_gate_back_off_holds_between_passes(self):
        self.switch()
        control = self.control('stuck', repairs=False)
        self.step(control, 6)
        self.assertEqual(len(self.repairs()), 1)
        self.step(control, 3, seconds=15)
        self.assertEqual(len(self.repairs()), 1)

    def test_gate_no_notice_after_one_repair(self):
        self.switch()
        control = self.control('stuck', repairs=False)
        self.step(control, 6)
        self.step(control, 1, seconds=15)
        self.assertEqual(control.notices, [])

    def test_gate_a_status_that_has_not_answered_since_a_timeout(self):
        self.switch()
        control = self.control('stuck', repairs=False)
        self.step(control, 6)
        self.clock[0] = control.episode['next'] + 1
        control.unsure_at = self.clock[0]  # a reading at this moment does not count as after it
        control.tick()
        if control.worker is not None:
            control.worker.join(10)
        self.assertEqual(len(self.repairs()), 1)
        self.step(control)  # a status that answers later does
        self.assertEqual(len(self.repairs()), 2)

    def test_gate_the_decision_is_made_on_a_fresh_reading(self):
        for now in (  # since the cached reading: freed, or stopped (Repair's own button takes that)
            {'used': {'linux': 0, 'macos': 0}},
            {'state': 'stopped', 'report_slots': [], 'jobs_running': None, 'accepting': False},
        ):
            self.o.state.clear()
            control = self.control('stuck')
            self.step(control, 6)  # stuck, switch off
            self.switch()
            self.db.sandbox.update(now)
            self.step(control, 1, seconds=15)  # the cached reading is not due again
            self.assertEqual(self.repairs(), [], now)

    def test_gate_a_job_running_blocks_both_repairs(self):
        self.switch()
        control = self.control(
            'stuck', repairs=False, state='running', jobs_running=1, used={'linux': 0, 'macos': 2}
        )
        self.step(control, 8)
        self.assertEqual(self.repairs(), [])
        with self.assertRaises(sc.SandboxError):
            control.action({'action': 'repair', 'requestId': rid()})
        self.assertEqual(self.repairs(), [])

    def test_gate_slots_need_a_known_job_count_and_a_fresh_reading(self):
        control = self.control('ready', jobs_running=None)
        with self.assertRaises(sc.SandboxError):
            control.action(
                {
                    'action': 'slots',
                    'requestId': rid(),
                    'linux': 5,
                    'macos': 1,
                    'expected': {'linux': 3, 'macos': 2},
                }
            )
        control = self.control('ready')
        control.view()  # cached: ready, no job
        self.db.sandbox.update(jobs_running=1, used={'linux': 0, 'macos': 1})
        self.clock[0] += 5
        with self.assertRaises(sc.SandboxError) as caught:
            control.action(
                {
                    'action': 'slots',
                    'requestId': rid(),
                    'linux': 5,
                    'macos': 1,
                    'expected': {'linux': 3, 'macos': 2},
                }
            )
        self.assertEqual(str(caught.exception), sc.JOBS)
        self.assertEqual(self.sent(), [])

    def test_gate_only_a_true_switch_is_on(self):
        for value in (1, 'yes', [1], None):
            self.o.state[sc.SETTING] = {'enabled': value}
            self.assertFalse(sc.enabled(self.o.state), value)
            control = self.control('stuck', repairs=False)
            self.step(control, 8)
            self.assertEqual(self.repairs(), [], value)

    def test_gate_a_sandbox_not_taking_jobs_has_no_stuck_slot(self):
        self.switch()
        control = self.control('stuck', accepting=False)
        self.step(control, 8)
        self.assertFalse(control.view()['stuck'])
        self.assertEqual(self.repairs(), [])

    def test_gate_five_readings_are_needed_not_only_five_minutes(self):
        self.switch()
        control = self.control('stuck')
        self.step(control, 4, seconds=100)  # four readings over 300 s
        self.assertFalse(control.view()['stuck'])
        self.assertEqual(self.repairs(), [])


class PayTests(Base):
    def setUp(self):
        super().setUp()
        self.history.db.executescript(
            'CREATE TABLE IF NOT EXISTS opt_identity(device TEXT,provider TEXT);'
            'CREATE TABLE IF NOT EXISTS opt_other_credits(account TEXT,id INTEGER,provider TEXT,'
            'at REAL,kind TEXT,micro_usd INTEGER,PRIMARY KEY(account,id));'
            "INSERT INTO opt_identity VALUES('device','mine');"
        )

    def credits(self, *rows):
        self.history.db.executemany(
            'INSERT INTO opt_other_credits VALUES(?,?,?,?,?,?)',
            [('owner', i, *r) for i, r in enumerate(rows)],
        )

    def test_this_macs_rows_only_with_no_mac_labelled_all_macs(self):
        now = self.clock[0]
        self.credits(
            ('mine', now - 100, 'sandbox', 2_000_000),
            ('', now - 200, 'sandbox', 1_000_000),
            ('other', now - 300, 'sandbox', 9_000_000),
            ('mine', now - 400, 'other', 9_000_000),
            ('mine', now - 500, 'sandbox', 0),
            ('mine', now - 9 * 86400, 'sandbox', 4_000_000),
        )
        pay = self.control('ready').view()['pay']
        self.assertEqual(pay['weekMicroUsd'], 3_000_000)
        self.assertEqual(
            [(r['microUsd'], r['allMacs']) for r in pay['rows']],
            [(2_000_000, False), (1_000_000, True), (4_000_000, False)],
        )

    def test_the_latest_five_rows_and_none_when_empty(self):
        self.assertIsNone(self.control('ready').view()['pay'])
        now = self.clock[0]
        self.credits(*[('mine', now - i, 'sandbox', 1000) for i in range(8)])
        control = self.again()
        self.assertEqual(len(control.view()['pay']['rows']), 5)

    def test_no_table_or_no_identity_is_none(self):
        self.history.db.execute('DROP TABLE opt_other_credits')
        self.assertIsNone(self.control('ready').view()['pay'])

    def test_inference_held_only_while_the_sandbox_holds_it(self):
        control = self.control('running')
        self.assertIsNone(control.view()['inferenceHeld'])
        pause = mock.Mock()
        self.o.pause_on_battery = pause
        pause.foreign.return_value = [{'addon': 'Darkbloom Sandbox'}]
        self.assertTrue(self.again().view()['inferenceHeld'])
        pause.foreign.return_value = []
        self.assertFalse(self.again().view()['inferenceHeld'])
        pause.foreign.side_effect = RuntimeError('x')
        self.assertIsNone(self.again().view()['inferenceHeld'])


class FakeTests(unittest.TestCase):
    def test_without_a_scenario_sandbox_commands_stay_unknown_to_darkbloom(self):
        mac = Mac()
        self.addCleanup(mac.stop)
        self.assertIsNone(mac.darkbloom.sandbox)
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            mac.darkbloom.run([str(mac.darkbloom.bin), 'sandbox', 'status', '--json'])
        self.assertEqual(caught.exception.returncode, 64)


if __name__ == '__main__':
    unittest.main()
