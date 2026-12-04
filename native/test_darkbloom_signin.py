"""“Sign in to Darkbloom” on an existing install (darkbloom_setup.relogin_*; Andrew, Oct 1: no
Terminal for users). A Mac that served before has no setup card, so a login that went missing or
expired had no in-app way back.

Every test uses fake_darkbloom.SetupDarkbloom (a temporary HOME and fake commands): nothing
reaches the network, the real ~/.darkbloom or the real launchd domain."""

import json
import plistlib
import time
import unittest
import uuid
from unittest import mock

import darkbloom_setup as ds
from fake_darkbloom import (
    CANONICAL, GEMMA, GPT, LABEL, LOGIN_CODE, LOGIN_URL, QWEN, QWEN38, dump_toml,
)  # fmt: skip
from test_darkbloom_setup import Harness

MISSING = 'No Darkbloom login found. Sign in using Darkbloom on this Mac.'
EXPIRED = 'Login expired. Sign in again using Darkbloom.'
FOUR = (GEMMA, QWEN, GPT, QWEN38)  # JMe's M5 Ultra: four models selected in Darkbloom


def rid():
    return str(uuid.uuid4())


class SignInHarness(Harness):
    def build(self, mac, history, opt, opener, **kwargs):
        # The collector's side: its earnings error, the fresh login check, darkbloom_card's
        # servedAt. Tests change them through self.login, self.verdict and self.has_served.
        self.login, self.verdict, self.has_served = MISSING, 'rejected', False
        self.checks = 0

        def check():
            self.checks += 1
            return self.verdict

        return super().build(
            mac, history, opt, opener,
            login_error=lambda: self.login,
            check_login=check,
            served=lambda: self.has_served,
            **kwargs,
        )  # fmt: skip

    def mac_with(self, state='running', error=MISSING, enroll=None, **kw):
        setup = self.make(state, **kw)
        if enroll:
            self.mac.enroll(GEMMA, version=enroll)  # enrolled, stopped an hour ago
            if state == 'running':  # running again: that version's daemon-state, fresh
                self.mac.write_state(GEMMA, approved=True)
        if error == MISSING:
            (self.mac.dark / 'auth_token').unlink(missing_ok=True)
        self.login = error
        self.settle()
        return setup

    def press(self, action='start', request=None):
        return self.setup.relogin_action({'action': action, 'requestId': request or rid()})

    def done(self, timeout=20):
        deadline = time.monotonic() + timeout
        while self.setup.busy():
            if time.monotonic() > deadline:
                self.fail('the sign-in did not finish: %s' % json.dumps(self.setup.relogin))
            time.sleep(0.02)
        return self.setup.relogin_view()['run']

    def wait_for(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.setup.relogin_view()['run']
            if run and predicate(run):
                return run
            time.sleep(0.02)
        self.fail('never reached: %s' % json.dumps(self.setup.relogin))

    def darkbloom(self):
        """Every darkbloom command that changes something, in order (runner and popen); the
        read-only `models list` is left out."""
        return [
            what
            for what in self.events()
            if what.startswith(('darkbloom', 'login')) and not what.startswith('darkbloom models list')
        ]


class OfferTests(SignInHarness):
    """The button shows only for a missing or expired login, on a Darkbloom BloomGauge runs."""

    def test_only_a_missing_or_expired_login_offers_it(self):
        self.mac_with('running', error=None)
        cases = [
            (None, None, False),
            ('Could not reach Darkbloom; retrying automatically.', None, False),
            ('Darkbloom returned HTTP 500; retrying automatically.', None, False),
            (EXPIRED, 'expired', True),
        ]
        for error, login, offer in cases:
            with self.subTest(error=error):
                self.login = error
                view = self.setup.relogin_view()
                self.assertEqual((view['login'], view['offer']), (login, offer))
                if not offer:
                    self.assertEqual(view['reason'], 'Darkbloom is signed in on this Mac.')
        (self.mac.dark / 'auth_token').unlink()
        self.login = MISSING
        view = self.setup.relogin_view()
        self.assertEqual((view['login'], view['offer'], view['reason']), ('missing', True, None))
        # The login file is the truth: an expired one signed out counts as missing, a missing
        # one that appeared since as fine (the collector notices within seconds).
        self.login = EXPIRED
        self.assertEqual(self.setup.relogin_view()['login'], 'missing')
        self.mac.write_token()
        self.login = MISSING
        self.assertEqual(self.setup.relogin_view()['offer'], False)

    def test_never_for_a_darkbloom_bloomgauge_leaves_alone_or_doesn_t_have(self):
        self.mac_with('dev-build')
        view = self.setup.relogin_view()
        self.assertFalse(view['offer'])
        self.assertIn('isn’t signed the way BloomGauge expects', view['reason'])
        with self.assertRaises(ValueError):
            self.press()
        self.assertEqual(self.mac.spawned, [])
        self.mac_with('not-installed')
        view = self.setup.relogin_view()
        self.assertFalse(view['offer'])
        self.assertIn('isn’t installed', view['reason'])

    def test_the_setup_preview_offers_nothing(self):
        self.mac_with('running')
        self.assertFalse(self.setup.relogin_view(preview=True)['offer'])

    def test_refused_while_a_bloomgauge_command_or_guardian_repair_runs(self):
        self.mac_with('running')
        self.opt.command_lock.acquire()
        try:
            with self.assertRaises(ds.Busy) as caught:
                self.press()
            self.assertIn('finishing a Darkbloom command', str(caught.exception))
        finally:
            self.opt.command_lock.release()
        self.opt.state['pending'] = {'kind': 'guardian', 'model': GEMMA, 'guardian': True}
        with self.assertRaises(ds.Busy):
            self.press()
        self.opt.state.pop('pending')

        class Selection:  # the real optimizer's own words (manual_selection.busy_state)
            def busy_state(self, state):
                return 'switch', 'Keep this Mac earning is restarting gemma. You can pick a model when it finishes.'

        self.opt.manual_selection = Selection()
        with self.assertRaises(ds.Busy) as caught:
            self.press()
        self.assertIn('Keep this Mac earning is restarting', str(caught.exception))
        self.assertEqual((self.mac.spawned, self.setup.busy()), ([], False))

    def test_refused_while_setup_runs_and_request_ids_are_kept(self):
        self.mac_with('running')
        self.mac.approve.clear()
        request = rid()
        self.press(request=request)
        self.wait_for(lambda run: run.get('code'))
        # The same request again: the same answer, no second sign-in.
        self.assertEqual(self.press(request=request)['run']['id'], request)
        with self.assertRaises(ds.Busy):
            self.press()  # a second press while it runs
        with self.assertRaises(ValueError):
            self.setup.relogin_action({'action': 'cancel', 'requestId': request})  # reused id
        self.assertEqual(len([a for a in self.mac.spawned if a[1:] == ['login']]), 1)
        self.mac.approve.set()
        self.done()

    def test_the_phone_gets_nothing(self):
        self.mac_with('running')

        class Stub:
            remote_view = True
            setup_preview = False
            path = ds.SIGNIN_PATH

            def __init__(self, setup):
                self.errors = []
                self.collector = type('C', (), {'darkbloom_setup': setup})()

            def send_error(self, code):
                self.errors.append(code)

        stub = Stub(self.setup)
        self.assertTrue(ds.handle_get(stub, ds.SIGNIN_PATH))
        self.assertTrue(ds.handle_post(stub))
        self.assertEqual(stub.errors, [404, 403])
        self.assertEqual(self.mac.spawned, [])


class FlowTests(SignInHarness):
    def test_setup_s_own_sign_in_step_with_the_code_shown(self):
        self.mac_with('running')
        self.mac.approve.clear()
        real = ds.DarkbloomSetup.signin_step
        calls = []

        def spy(setup, job, write=None):
            calls.append(write)
            return real(setup, job, write=write)

        with mock.patch.object(ds.DarkbloomSetup, 'signin_step', spy):
            self.press()
            run = self.wait_for(lambda run: run.get('code'))
            self.assertEqual((run['step'], run['code'], run['url']), ('signin', LOGIN_CODE, LOGIN_URL))
            self.assertAlmostEqual(run['expiresAt'], time.time() + 15 * 60, delta=60)
            # The code goes only to the app window (the session cookie), as in setup.
            self.assertIsNone(self.setup.relogin_view(private=False)['run']['code'])
            self.mac.approve.set()
            run = self.done()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0], self.setup.relogin_signin)
        self.assertEqual(self.mac.spawned[0], [str(self.mac.bin), 'login'])
        self.assertEqual((run['status'], run['code'], run['url']), ('done', None, None))
        # Setup's own step list and job record are left as they were.
        self.assertEqual(self.setup.memory['steps'], {})
        self.assertIsNone(self.setup.memory['job'])

    def test_a_missing_login_signs_in_then_restarts_a_running_darkbloom(self):
        self.mac_with('running')
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertEqual(run['detail'], 'Signed in. Darkbloom restarted with the new login.')
        self.assertTrue((self.mac.dark / 'auth_token').exists())
        commands = self.darkbloom()
        self.assertNotIn('darkbloom logout', commands)
        self.assertEqual(self.checks, 0)  # nothing to check without a login file
        # Not enrolled: the model controls' path, the same model.
        self.assertLess(commands.index('login end'), commands.index('darkbloom start --model ' + GEMMA))
        self.assertIn(('start-model', GEMMA), self.opt.notes)
        self.assertNotIn('darkbloom restart', commands)
        self.assertIn(('guardian', 'provider.restart', 'manual', GEMMA), self.opt.notes)

    def test_an_expired_login_is_checked_then_signed_out_first(self):
        self.mac_with('running', error=EXPIRED)
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertEqual(self.checks, 1)
        commands = self.darkbloom()
        # `darkbloom login` won't sign in over a login: out, in, then the restart.
        self.assertLess(commands.index('darkbloom logout'), commands.index('login start'))
        self.assertLess(commands.index('login end'), commands.index('darkbloom start --model ' + GEMMA))
        self.assertTrue((self.mac.dark / 'auth_token').exists())

    def test_a_login_that_works_again_is_never_signed_out(self):
        self.mac_with('running', error=EXPIRED)
        self.verdict = 'ok'
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'working'))
        self.assertEqual(self.darkbloom(), [])
        self.assertEqual(self.mac.spawned, [])

    def test_a_login_that_can_t_be_checked_changes_nothing(self):
        self.mac_with('running', error=EXPIRED)
        self.verdict = None  # offline, a server error
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['error']), ('failed', 'unchecked'))
        self.assertTrue((self.mac.dark / 'auth_token').exists())
        self.assertEqual((self.darkbloom(), self.mac.spawned), ([], []))
        self.assertFalse(run['retry'])

    def test_an_autopilot_mac_restarts_with_restart_service(self):
        self.mac_with('running', enroll='0.9.16')
        before = self.mac.enrollment()
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        commands = self.darkbloom()
        self.assertIn('darkbloom restart', commands)
        self.assertFalse([c for c in commands if c.startswith('darkbloom start')])
        self.assertEqual(self.mac.enrollment(), before)  # still enrolled, same selection

    def test_launch_settings_the_model_controls_can_t_read_restart_as_they_are(self):
        self.mac_with('running')
        self.opt.read_options = mock.Mock(side_effect=ValueError('unsupported settings'))
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        self.assertFalse([c for c in self.darkbloom() if c.startswith('darkbloom start')])

    def listed(self, models):
        """provider.toml's [backend] enabled_models (Darkbloom's app, the start picker)."""
        path = self.mac.home / CANONICAL
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_toml({'backend': {'enabled_models': list(models)}}))
        return path

    def test_a_list_of_three_or_more_models_restarts_as_it_is(self):
        """MULTIMODEL-KEEP-EARNING.md (Oct 2, JMe's 4 models): the launch agent names one model
        while provider.toml lists four. `start --model` would shrink the list to that one; a
        plain `darkbloom restart` keeps it."""
        self.mac_with('running')
        path = self.listed(FOUR)
        before = path.read_bytes()
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        self.assertNotIn(('start-model', GEMMA), self.opt.notes)
        self.assertIn(('guardian', 'provider.restart', 'manual', None), self.opt.notes)
        commands = self.darkbloom()
        self.assertIn('darkbloom restart', commands)
        self.assertFalse([c for c in commands if c.startswith('darkbloom start')])
        self.assertEqual(path.read_bytes(), before)

    def test_three_or_more_model_picks_in_the_launch_agent_restart_as_they_are(self):
        self.mac_with('running')
        args = [str(self.mac.bin), 'start', '--foreground']
        for model in FOUR:
            args += ['--model', model]
        self.mac.plist.write_bytes(plistlib.dumps({'Label': LABEL, 'ProgramArguments': args}))
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        self.assertFalse([c for c in self.darkbloom() if c.startswith('darkbloom start')])

    def test_one_model_or_a_pair_listed_keeps_the_model_controls_path(self):
        for models in ([GEMMA], [GEMMA, QWEN]):
            with self.subTest(models=models):
                self.mac_with('running')
                self.listed(models)
                run = (self.press(), self.done())[1]
                self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
                self.assertIn(('start-model', GEMMA), self.opt.notes)
                self.assertNotIn(('restart-service', 'darkbloom.signin'), self.opt.notes)

    def inventory(self, models, at=None, error=None):
        """The Optimizer's local model list (`models list --json --all`: Optimizer.local)."""
        self.opt.local = [{'id': m, 'size_bytes': 1} for m in models]
        self.opt.discovery_at = time.time() if at is None else at
        self.opt.discovery_error = error

    def test_a_list_with_models_still_downloading_restarts_as_it_is(self):
        """Four listed with two downloaded: Darkbloom serves those two and fetches the others.
        `start --model` would replace the list (and drop the two still downloading), so the
        list counts as written: a plain `darkbloom restart`, provider.toml untouched (b51)."""
        self.mac_with('running')
        path = self.listed(FOUR)
        before = path.read_bytes()
        self.inventory([GEMMA, QWEN])
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        self.assertNotIn(('start-model', GEMMA), self.opt.notes)
        commands = self.darkbloom()
        self.assertIn('darkbloom restart', commands)
        self.assertFalse([c for c in commands if c.startswith('darkbloom start')])
        self.assertEqual(path.read_bytes(), before)

    def test_an_empty_list_with_three_downloaded_models_restarts_as_it_is(self):
        """`enabled_models = []`: Darkbloom serves every downloaded model (Darkbloom.swift:
        160-161), here three, so `start --model` would shrink them to one."""
        self.mac_with('running')
        path = self.listed([])
        before = path.read_bytes()
        self.inventory([GEMMA, QWEN, GPT])
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        self.assertFalse([c for c in self.darkbloom() if c.startswith('darkbloom start')])
        self.assertEqual(path.read_bytes(), before)

    def test_an_empty_list_with_one_or_two_downloaded_models_restarts_as_it_is(self):
        """B52 (Oct 3): `enabled_models = []` with one or two models downloaded. `start --model`
        would write them into the list, so a model downloaded later would no longer be served;
        a plain `darkbloom restart` keeps "every downloaded model", provider.toml untouched."""
        for models in ([GEMMA], [GEMMA, QWEN]):
            with self.subTest(models=models):
                self.mac_with('running')
                path = self.listed([])
                before = path.read_bytes()
                self.inventory(models)
                run = (self.press(), self.done())[1]
                self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
                self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
                self.assertNotIn(('start-model', GEMMA), self.opt.notes)
                commands = self.darkbloom()
                self.assertIn('darkbloom restart', commands)
                self.assertFalse([c for c in commands if c.startswith('darkbloom start')])
                self.assertEqual(path.read_bytes(), before)

    def test_an_unreadable_model_list_counts_the_list_as_written(self):
        for name, models, age, error in (
            ('stale', [GEMMA, QWEN], 900, None),
            ('failed', [GEMMA, QWEN], 60, 'Could not refresh locally available models.'),
            ('empty', [], 60, None),
        ):
            with self.subTest(name):
                self.mac_with('running')
                self.listed(FOUR)
                self.inventory(models, time.time() - age, error)
                run = (self.press(), self.done())[1]
                self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
                self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
                self.assertNotIn(('start-model', GEMMA), self.opt.notes)

    def test_a_stopped_darkbloom_set_up_to_serve_starts(self):
        self.mac_with('running')
        (self.mac.dark / 'daemon-state.json').unlink()  # stopped, but its launch agent is there
        self.opt.service_disabled = lambda: False
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'started'))
        self.assertIn('darkbloom start --model ' + GEMMA, self.darkbloom())

    def test_a_stopped_autopilot_mac_starts_with_restart_service(self):
        self.mac_with('running', enroll='0.9.16')
        (self.mac.dark / 'daemon-state.json').unlink()
        self.setup.memory['installedVersion'] = '0.9.16'  # no daemon to say its version
        self.opt.service_disabled = lambda: False
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'started'), run)
        self.assertIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        self.assertFalse([c for c in self.darkbloom() if c.startswith('darkbloom start')])

    def test_a_stopped_autopilot_mac_without_a_launch_agent_gets_setup_s_start(self):
        self.mac_with('running', enroll='0.9.16')
        (self.mac.dark / 'daemon-state.json').unlink()
        self.mac.plist.unlink()
        self.setup.memory['installedVersion'] = '0.9.16'
        self.has_served = True
        self.opt.service_disabled = lambda: False
        before = self.mac.enrollment()
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'started'), run)
        # 0.9.16+: setup's own `start --model <saved selection>` (start_command), enrollment kept.
        self.assertIn('darkbloom start --model ' + GEMMA, self.darkbloom())
        self.assertNotIn(('restart-service', 'darkbloom.signin'), self.opt.notes)
        after = self.mac.enrollment()
        self.assertTrue(after['enabled'] and after['consent_recorded'])
        self.assertEqual(after['selected_models'], before['selected_models'])

    def test_served_before_without_a_launch_agent_is_signed_in_only(self):
        self.mac_with('no-model')  # no launch agent, so no selection to start
        self.has_served = True
        self.opt.service_disabled = lambda: False
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'signed-in'), run)
        self.assertEqual(run['detail'], 'Signed in. Darkbloom uses the new login the next time it starts.')
        self.assertFalse([c for c in self.darkbloom() if c.startswith(('darkbloom start', 'darkbloom restart'))])

    def test_a_darkbloom_you_stopped_stays_stopped(self):
        self.mac_with('running')
        (self.mac.dark / 'daemon-state.json').unlink()
        self.opt.service_disabled = lambda: True  # `darkbloom stop`: your Stop or Darkbloom's Pause
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'left-stopped'))
        self.assertIn('You stopped Darkbloom, so BloomGauge left it stopped.', run['detail'])
        self.assertFalse([c for c in self.darkbloom() if c.startswith(('darkbloom start', 'darkbloom restart'))])

    def test_a_mac_not_set_up_to_serve_is_only_signed_in(self):
        self.mac_with('no-model')  # Darkbloom installed, no launch agent, never served
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'signed-in'))
        self.assertFalse([c for c in self.darkbloom() if c.startswith(('darkbloom start', 'darkbloom restart'))])

    def test_cancel_stops_the_sign_in_and_nothing_restarts(self):
        self.mac_with('running')
        self.mac.approve.clear()
        self.press()
        self.wait_for(lambda run: run.get('code'))
        self.press('cancel')
        run = self.done()
        self.assertEqual(run['status'], 'stopped')
        self.assertEqual(run['detail'], 'Stopped. Sign in to Darkbloom again when you’re ready.')
        self.assertFalse([c for c in self.darkbloom() if c.startswith(('darkbloom start', 'darkbloom restart'))])

    def test_an_expired_code_offers_a_new_one(self):
        self.mac_with('running', login='expire')
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['error']), ('failed', 'expired'))
        self.assertEqual(run['detail'], 'The code expired. Get a new code to try again.')
        self.assertTrue(self.setup.relogin_view()['offer'])  # the login is still missing

    def test_a_failed_restart_is_tried_again_without_signing_in_again(self):
        self.mac_with('running')
        self.mac.start_fail = 'Error: something went wrong'
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['error'], run['retry']), ('failed', 'failed', True))
        self.assertIn('Signed in, but Darkbloom couldn’t be restarted', run['detail'])
        self.login = None  # the collector reads earnings with the new login
        self.assertTrue(self.setup.relogin_view()['offer'])
        self.mac.start_fail = None
        logins = len(self.mac.spawned)
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['outcome']), ('done', 'restarted'))
        self.assertEqual(len(self.mac.spawned), logins)  # no second `darkbloom login`

    def test_darkbloom_0915_takes_no_command(self):
        self.mac_with('running')
        state = json.loads((self.mac.dark / 'daemon-state.json').read_text())
        state['version'] = '0.9.15'
        (self.mac.dark / 'daemon-state.json').write_text(json.dumps(state))
        run = (self.press(), self.done())[1]
        self.assertEqual((run['status'], run['error']), ('failed', 'darkbloom-0.9.15'))
        self.assertFalse([c for c in self.darkbloom() if c.startswith(('darkbloom start', 'darkbloom restart'))])

    def test_never_force_and_never_an_autopilot_flag(self):
        for enroll in (None, '0.9.16'):
            with self.subTest(enroll=enroll):
                self.mac_with('running', error=EXPIRED, enroll=enroll)
                self.press()
                self.done()
                for argv in self.mac.commands + self.mac.spawned:
                    self.assertFalse([a for a in argv if a == '--force' or 'autopilot' in a.lower()], argv)


class CollectorTests(unittest.TestCase):
    """The collector's side: the fresh login check before a sign-out, and the wiring."""

    def setUp(self):
        import tempfile

        import collector

        self.tmp = tempfile.TemporaryDirectory()
        self.c = collector.Collector(home=self.tmp.name)

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.tmp.cleanup()

    def test_the_fresh_check_says_only_what_it_saw(self):
        import urllib.error

        def raising(error):
            def fetch(opener, login):
                raise error

            return fetch

        cases = [
            (urllib.error.HTTPError('u', 401, 'x', {}, None), 'rejected'),
            (urllib.error.HTTPError('u', 403, 'x', {}, None), 'rejected'),
            (urllib.error.HTTPError('u', 500, 'x', {}, None), None),
            (urllib.error.HTTPError('u', 429, 'x', {}, None), None),
            (urllib.error.URLError('offline'), None),
            (FileNotFoundError(), 'missing'),
            (ValueError('Invalid token format'), None),
        ]
        for error, verdict in cases:
            with self.subTest(error=error), mock.patch.object(self.c, 'fetch_earnings', raising(error)):
                self.assertEqual(self.c.check_login(), verdict)
        with mock.patch.object(self.c, 'fetch_earnings', lambda opener, login: None):
            self.assertEqual(self.c.check_login(), 'ok')

    def test_setup_gets_the_earnings_error_the_check_and_served(self):
        setup = self.c.darkbloom_setup
        self.assertEqual(setup.login_error, self.c.earnings_error_now)
        self.assertEqual(setup.check_login, self.c.check_login)
        self.assertEqual(setup.served, self.c.darkbloom_card.served)
        self.c.earnings_error(MISSING)
        self.assertEqual(setup.login_state(), 'missing')
        self.assertEqual(ds.login_problem(EXPIRED), 'expired')
        self.assertIsNone(ds.login_problem('Could not reach Darkbloom; retrying automatically.'))


if __name__ == '__main__':
    unittest.main()
