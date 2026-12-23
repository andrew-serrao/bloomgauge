"""Darkbloom Sandbox (sandbox_control.py): the parser, the status watch, the confirmed commands.

Everything runs against fake_darkbloom's Sandbox in temporary folders: no real `darkbloom`
command, no real add-on. Names, hosts and paths in the fake's documents are placeholders."""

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
        )
        self.clock = [1_800_000_000.0]
        (self.mac.home / sc.FOLDER).mkdir()
        patcher = mock.patch.object(bloom_events, 'emit')
        self.emit = patcher.start()
        self.addCleanup(patcher.stop)

    def control(self, scenario='ready', **over):
        self.db.sandbox = sandbox_scenario(scenario, **over)
        return self.again()

    def again(self):
        """A new SandboxControl on the same store, as after BloomGauge restarts."""
        return sc.SandboxControl(self.o, clock=lambda: self.clock[0])

    def sent(self):
        """The `sandbox` arguments sent so far, the status reads left out."""
        return [c for c in self.db.sandbox.get('calls', []) if c[0] != 'status']

    def reads(self):
        return [c for c in self.db.sandbox.get('calls', []) if c[0] == 'status']

    def act(self, control, source='mac', **data):
        data.setdefault('requestId', rid())
        control.action(data, source)
        control.worker.join(10)
        return control.view(source != 'mac')

    def result(self, view):
        return view['result']['status'], view['result']['detail']


class ParseTests(unittest.TestCase):
    def doc(self, **changes):
        return {'schema': 1, 'state': 'ready', **changes}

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
                (True, 'unreadable', sc.UNREADABLE),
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
