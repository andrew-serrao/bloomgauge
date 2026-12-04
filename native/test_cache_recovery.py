import copy, subprocess, unittest
from unittest.mock import Mock, call, patch
from cache_recovery import (
    COMMAND_ERROR,
    COMMAND_FAILED,
    ENABLE_HINT,
    INTERRUPTED_DETAIL,
    PERMISSION_DETAIL,
    RETRY_NEXT_SWITCH,
    RETRY_PER_SESSION,
    RETRY_TEN_MINUTES,
    CacheRecoveryError,
    cleanup_interrupted,
    unsent_cleanup,
    cleanup_ran,
    clear_file_cache,
    failure_fields,
    file_cache_blocked,
    permission_failure,
)
from prewarm import WarmupError
from optimizer import ExternalChange, NothingSent, session_key
import test_prewarm as fixtures


class CachePolicyTests(unittest.TestCase):
    def setUp(self):
        self.raw = {
            'warm_models': [],
            'inference_active': False,
            'capacity': {'gpu_memory_active_gb': 0, 'gpu_memory_cache_gb': 0},
        }
        self.hw = {'memoryAvailableGB': 17, 'cachedFilesGB': 20}

    def test_known_hashing_cache_pattern_matches(self):
        self.assertTrue(file_cache_blocked(self.raw, self.hw, 30))

    def test_warm_busy_real_gpu_allocations_and_sufficient_memory_never_purge(self):
        for change in (
            {'warm_models': ['a']},
            {'inference_active': True},
            {'capacity': {'gpu_memory_active_gb': 12, 'gpu_memory_cache_gb': 0}},
        ):
            self.assertFalse(file_cache_blocked({**self.raw, **change}, self.hw, 30))
        self.assertFalse(file_cache_blocked(self.raw, {**self.hw, 'memoryAvailableGB': 35}, 30))

    def test_a_memory_refusal_is_read_from_darkbloom_s_load_error(self):
        """B21: daemon-state's last_model_load_error, as Darkbloom 0.9.12 wrote it on Sep 30."""
        from optimizer import memory_refused

        error = {
            'model': 'a',
            'message': 'Insufficient memory (15.5 GB free, need 23.9 GB) to load without evicting resident models',
            'at': 150,
        }
        raw = {**self.raw, 'started_at': 100, 'last_model_load_error': error}
        self.assertEqual(memory_refused(raw, 'a'), error)
        self.assertEqual(memory_refused(raw, 'a', since=150), error)
        self.assertEqual(memory_refused({**raw, 'last_model_load_error': {**error, 'message': None,
                                                                          'reason': 'insufficient memory'}}, 'a')['model'], 'a')  # fmt: skip
        for name, change, target, since in (
            ('another error', {'last_model_load_error': {**error, 'message': 'model load failed'}}, 'a', None),
            ('another model', {}, 'b', None),
            ('an earlier session', {'started_at': 200}, 'a', None),
            ('loaded since', {'warm_models': ['a']}, 'a', None),
            ('before this load', {}, 'a', 151),
            ('no error', {'last_model_load_error': None}, 'a', None),
        ):
            self.assertIsNone(memory_refused({**raw, **change}, target, since=since), name)

    def test_missing_invalid_or_insufficient_cache_evidence_never_purges(self):
        for change in (
            {'cachedFilesGB': 1},
            {'cachedFilesGB': 5},
            {'cachedFilesGB': None},
            {'memoryAvailableGB': float('nan')},
        ):
            self.assertFalse(file_cache_blocked(self.raw, {**self.hw, **change}, 30))
        self.assertFalse(file_cache_blocked({**self.raw, 'capacity': {}}, self.hw, 30))

    def test_only_exact_noninteractive_os_purge_command_can_run(self):
        runner = Mock(return_value=Mock(returncode=0))
        clear_file_cache(runner)
        self.assertEqual(runner.call_args.args[0], ['/usr/bin/sudo', '-n', '/usr/sbin/purge'])
        self.assertEqual(runner.call_args.kwargs['stdin'], subprocess.DEVNULL)
        self.assertNotIn('shell', runner.call_args.kwargs)

    def test_auth_errors_and_timeouts_are_visible_and_redacted(self):
        with self.assertRaisesRegex(CacheRecoveryError, 'authorization'):
            clear_file_cache(Mock(return_value=Mock(returncode=1, stderr='private')))
        with self.assertRaisesRegex(CacheRecoveryError, 'could not finish'):
            clear_file_cache(Mock(side_effect=subprocess.TimeoutExpired('private', 45)))


# Reuse only the fixture, without inheriting/re-running unrelated tests.
class CacheControllerTests(unittest.TestCase):
    setUp = fixtures.WarmupControllerTests.setUp
    tearDown = fixtures.WarmupControllerTests.tearDown
    advance = fixtures.WarmupControllerTests.advance

    def cold(self):
        self.raw['warm_models'] = []
        self.raw['capacity'] = {'gpu_memory_active_gb': 0, 'gpu_memory_cache_gb': 0}
        self.o.raw = copy.deepcopy(self.raw)
        self.o.live['hardware'].update(memoryAvailableGB=10, cachedFilesGB=24)
        self.o.warmup = {'session': session_key(self.raw), 'model': 'a', 'status': 'warming'}
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})

    def test_memory_gate_allows_only_the_targeted_recovery_path(self):
        self.cold()
        self.assertIn('memory', self.o.prewarm_reason(self.raw, self.now))
        self.assertIsNone(self.o.prewarm_reason(self.raw, self.now, allow_cache_recovery=True))
        self.o.live['hardware']['cachedFilesGB'] = 1
        self.assertIn(
            'memory', self.o.prewarm_reason(self.raw, self.now, allow_cache_recovery=True)
        )

    def test_clear_cache_then_wait_for_new_memory_sample(self):
        self.cold()

        def clear(runner):
            self.o.live['at'] = self.now + 1
            self.o.live['hardware']['memoryAvailableGB'] = 35

        with patch('optimizer.clear_file_cache', side_effect=clear) as run:
            self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        run.assert_called_once()
        self.assertEqual(self.o.state['cacheRecovery']['status'], 'cleared')
        self.assertGreaterEqual(self.now, 1788841848)

    def test_one_attempt_per_session_and_global_cooldown_persist(self):
        self.cold()
        self.o.state['cacheRecovery'] = {'session': session_key(self.raw), 'at': self.now - 700}
        with patch('optimizer.clear_file_cache') as run:
            with self.assertRaisesRegex(WarmupError, 'already attempted'):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
            self.o.state['cacheRecovery'] = {'session': 'other', 'at': self.now - 100}
            with self.assertRaisesRegex(WarmupError, 'cooling down'):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        run.assert_not_called()

    def test_a_load_after_the_cleanup_allows_one_more_in_the_session(self):
        """Sep 28: each idle unload leaves the weights in file cache again; the once-per-session
        limit left the Mac dark after the second unload of a long-running provider."""
        self.cold()
        key = session_key(self.raw)
        cleared = {'session': key, 'at': self.now - 700, 'status': 'cleared'}
        snapshot = {**copy.deepcopy(self.o.live), 'at': self.now}
        for warm, written, status in (
            ([], self.now, 'cleared'),  # never loaded: still one attempt
            (['a'], self.now - 800, 'cleared'),  # a reading from before the cleanup
            (['a'], self.now, 'loaded'),
        ):
            self.o.state['cacheRecovery'] = dict(cleared)
            self.o.observe('acct', {**self.raw, 'warm_models': warm, 'written_at': written}, snapshot)
            self.assertEqual(self.o.state['cacheRecovery']['status'], status)
        self.o.live['hardware'].update(memoryAvailableGB=10, cachedFilesGB=24)

        def clear(runner):
            self.o.live['at'] = self.now + 1

        with patch('optimizer.clear_file_cache', side_effect=clear) as run:
            self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
            run.assert_called_once()
            self.assertEqual(self.o.state['cacheRecovery']['status'], 'cleared')
            self.now += 700
            with self.assertRaisesRegex(WarmupError, 'already attempted'):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])

    def test_the_one_a_minute_gap_is_waited_out_not_failed(self):
        """Oct 29: the switch's purge 28 s earlier refused this one and failed a Qwen move."""
        self.cold()
        self.o.guardian_purge_wait = Mock(return_value=32)
        self.o.stop = Mock(**{'wait.return_value': False, 'is_set.return_value': False})
        with patch('optimizer.clear_file_cache') as run:
            try:
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
            except WarmupError:
                pass  # what follows the purge is covered above; here only the wait matters
        self.o.stop.wait.assert_any_call(32)
        run.assert_called_once()

    def test_a_stop_during_the_gap_sends_nothing(self):
        self.cold()
        self.o.guardian_purge_wait = Mock(return_value=32)
        self.o.stop = Mock(**{'wait.return_value': True, 'is_set.return_value': True})
        with patch('optimizer.clear_file_cache') as run:
            with self.assertRaises(NothingSent):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        run.assert_not_called()

    def test_your_own_pick_does_not_wait(self):
        self.cold()
        self.o.guardian_purge_wait = Mock(return_value=32)
        self.o.stop = Mock(**{'wait.return_value': False, 'is_set.return_value': False})
        with patch('optimizer.clear_file_cache'):
            try:
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'], move='manual')
            except WarmupError:
                pass
        self.assertNotIn(call(32), self.o.stop.wait.call_args_list)

    def test_busy_or_changed_session_never_clears(self):
        self.cold()
        old = copy.deepcopy(self.raw)
        self.raw['inference_active'] = True
        with patch('optimizer.clear_file_cache') as run:
            with self.assertRaisesRegex(WarmupError, 'idle'):
                self.o.recover_file_cache(old, 'a', ['--local-endpoint'])
            self.raw['started_at'] += 1
            with self.assertRaises(ExternalChange):
                self.o.recover_file_cache(old, 'a', ['--local-endpoint'])
        run.assert_not_called()

    def test_failed_authorization_is_not_reported_as_cleared(self):
        self.cold()
        with patch(
            'optimizer.clear_file_cache', side_effect=CacheRecoveryError('Needs authorization')
        ):
            with self.assertRaisesRegex(WarmupError, 'authorization'):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        self.assertEqual(self.o.state['cacheRecovery']['status'], 'failed')
        self.assertEqual(self.o.h.cache('optimizer-settings')['cacheRecovery']['status'], 'failed')

    def test_stale_samples_do_not_start_inference_after_purge(self):
        self.cold()
        with patch('optimizer.clear_file_cache'):
            with self.assertRaisesRegex(WarmupError, 'fresh memory'):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        self.assertEqual(self.o.state['cacheRecovery']['status'], 'cleared')


# What an older BloomGauge wrote when the Mac had no passwordless purge permission yet (Andrew's
# Mac, Oct 24: the app still said so with "Cache cleanup · On" in the model controls).
LEGACY_PERMISSION_DETAIL = (
    'Automatic cache cleanup needs a one-time authorization on the Mac: Enable cache '
    'cleanup in Model controls.'
)


def listed(status):
    return {'status': status, 'detail': status, 'checkedAt': 0}


class PermissionFailureTests(unittest.TestCase):
    def test_only_a_refusal_for_want_of_the_permission_counts(self):
        failed = {'status': 'failed', 'detail': 'x'}
        for record, expected in (
            ({**failed, 'code': 'cache-permission'}, True),
            ({**failed, 'code': 'cache-command'}, False),
            # Before 1.64 a record had no code: the message is the evidence.
            ({**failed, 'detail': LEGACY_PERMISSION_DETAIL}, True),
            ({**failed, 'detail': 'Automatic cache cleanup needs authorization on the Mac.'}, True),
            ({**failed, 'detail': 'Cache cleanup could not finish. Check the Mac; no forced restart was sent.'}, False),
            ({'status': 'cleared', 'code': 'cache-permission'}, False),
            ({'status': 'running', 'detail': LEGACY_PERMISSION_DETAIL}, False),
            ({}, False),
            (None, False),
            ('failed', False),
        ):  # fmt: skip
            self.assertIs(permission_failure(record), expected, record)

    def test_a_refusal_is_a_permission_failure_only_when_the_listing_says_it_is_missing(self):
        error = CacheRecoveryError('Needs a one-time authorization', code='cache-permission')
        self.assertEqual(
            failure_fields(error, lambda: listed('required')),
            {'status': 'failed', 'code': 'cache-permission', 'detail': str(error)},
        )
        # Listed ready, the purge command itself failed.
        read = Mock(side_effect=lambda: listed('ready'))
        self.assertEqual(
            failure_fields(error, read),
            {
                'status': 'failed',
                'code': 'cache-command',
                'detail': COMMAND_FAILED + RETRY_TEN_MINUTES,
            },
        )
        # Not known either way, the purge may have run: the limits stay.
        for unknown in (lambda: listed('unknown'), Mock(side_effect=OSError('sudo')), lambda: None):
            self.assertEqual(
                failure_fields(error, unknown),
                {
                    'status': 'failed',
                    'code': 'cache-command',
                    'detail': COMMAND_ERROR + RETRY_TEN_MINUTES,
                },
            )

    def test_other_errors_are_recorded_as_they_are_without_reading_the_permission(self):
        read = Mock()
        error = CacheRecoveryError('Cache cleanup could not finish.')
        self.assertEqual(
            failure_fields(error, read),
            {'status': 'failed', 'code': 'cache-command', 'detail': str(error)},
        )
        read.assert_not_called()


class CachePermissionLimitTests(unittest.TestCase):
    """A cleanup that failed for want of the permission never ran: once the permission is on it
    holds nothing back. Every other failure keeps the once-per-session and ten-minute limits."""

    setUp = fixtures.WarmupControllerTests.setUp
    tearDown = fixtures.WarmupControllerTests.tearDown
    advance = fixtures.WarmupControllerTests.advance
    cold = CacheControllerTests.cold

    def failed(self, at=100, **change):
        self.o.state['cacheRecovery'] = {
            'session': session_key(self.raw),
            'at': self.now - at,
            'status': 'failed',
            'model': 'a',
            'code': 'cache-permission',
            'detail': LEGACY_PERMISSION_DETAIL,
            **change,
        }

    def permission(self, status):
        self.o.manual_selection.permission_status = Mock(
            side_effect=lambda force=False: listed(status)
        )

    def limit(self):
        return self.o.cache_recovery_limit(session_key(self.raw), self.now)

    def test_the_limits_lift_only_once_the_permission_is_on(self):
        self.failed()
        for status in ('required', 'unknown'):
            self.permission(status)
            self.assertRegex(self.limit(), 'already attempted', status)
        self.permission('ready')
        self.assertIsNone(self.limit())
        self.failed(at=100, session='an earlier provider session')  # the ten minutes alone
        self.permission('required')
        self.assertRegex(self.limit(), 'cooling down')
        self.permission('ready')
        self.assertIsNone(self.limit())

    def test_a_record_from_before_1_64_lifts_the_same_way(self):
        self.failed()
        del self.o.state['cacheRecovery']['code']
        self.permission('required')
        self.assertRegex(self.limit(), 'already attempted')
        self.permission('ready')
        self.assertIsNone(self.limit())

    def test_any_other_failure_keeps_both_limits_with_the_permission_on(self):
        self.permission('ready')
        for change in (
            {'code': 'cache-command', 'detail': COMMAND_FAILED},
            {'code': 'cache-command', 'detail': 'Cache cleanup could not finish.'},
            {'code': None, 'detail': 'Cache cleanup could not finish.'},
            {'status': 'running', 'code': None},
            {'status': 'cleared', 'code': None},
        ):
            self.failed(**change)
            self.assertRegex(self.limit(), 'already attempted', change)
            self.failed(session='an earlier provider session', **change)
            self.assertRegex(self.limit(), 'cooling down', change)

    def test_a_permission_check_that_breaks_keeps_the_limits(self):
        self.failed()
        self.o.manual_selection.permission_status = Mock(side_effect=OSError('sudo'))
        self.assertRegex(self.limit(), 'already attempted')

    def test_the_purge_runs_again_when_the_permission_comes_on_and_not_before(self):
        self.cold()
        self.failed()
        self.permission('required')
        with patch('optimizer.clear_file_cache') as run:
            with self.assertRaisesRegex(WarmupError, 'already attempted'):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
            run.assert_not_called()
            self.permission('ready')

            def clear(runner):
                self.o.live['at'] = self.now + 1

            run.side_effect = clear
            self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
            run.assert_called_once()
        self.assertEqual(self.o.state['cacheRecovery']['status'], 'cleared')

    def test_a_refusal_with_the_permission_on_does_not_loop(self):
        """macOS refused although the purge is listed ready: the command failed. The retry the
        permission would allow must not repeat it."""
        self.cold()
        self.permission('ready')
        refusal = CacheRecoveryError('Needs a one-time authorization', code='cache-permission')
        with patch('optimizer.clear_file_cache', side_effect=refusal) as run:
            with self.assertRaises(WarmupError) as caught:
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
            self.assertEqual(caught.exception.code, 'cache-command')
            self.assertEqual(self.o.state['cacheRecovery']['code'], 'cache-command')
            self.assertEqual(
                self.o.state['cacheRecovery']['detail'], COMMAND_FAILED + RETRY_PER_SESSION
            )
            self.now += 700
            with self.assertRaisesRegex(WarmupError, 'already attempted'):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        run.assert_called_once()

    def test_a_refusal_without_the_permission_is_recorded_as_one(self):
        self.cold()
        # Listed ready until macOS refuses the cleanup, gone when read again after the refusal.
        gone = []
        self.o.manual_selection.permission_status = Mock(
            side_effect=lambda force=False: listed('required' if gone else 'ready')
        )
        refusal = CacheRecoveryError('Needs a one-time authorization', code='cache-permission')

        def refused(*args, **kwargs):
            gone.append(True)
            raise refusal

        with patch('optimizer.clear_file_cache', side_effect=refused):
            with self.assertRaises(WarmupError) as caught:
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        self.assertEqual(caught.exception.code, 'cache-permission')
        self.assertEqual(self.o.state['cacheRecovery']['code'], 'cache-permission')
        self.assertEqual(
            self.o.h.cache('optimizer-settings')['cacheRecovery']['code'], 'cache-permission'
        )


class CleanupViewTests(unittest.TestCase):
    """memory.cacheRecovery in the status the page reads: `blocking` says whether the last failed
    cleanup still holds anything back, so the page does not show a blocker that nothing blocks."""

    setUp = fixtures.WarmupControllerTests.setUp
    tearDown = fixtures.WarmupControllerTests.tearDown
    advance = fixtures.WarmupControllerTests.advance
    failed = CachePermissionLimitTests.failed
    permission = CachePermissionLimitTests.permission

    def view(self, record=None):
        record = self.o.state.get('cacheRecovery') if record is None else record
        return self.o.cleanup_view(record, session_key(self.raw), self.now)

    def test_a_permission_failure_blocks_only_while_the_permission_is_off(self):
        self.failed()
        for status, blocking in (('required', True), ('unknown', True), ('ready', False)):
            self.permission(status)
            self.assertIs(self.view()['blocking'], blocking, status)

    def test_any_other_failure_blocks_while_its_limits_hold(self):
        self.permission('ready')
        self.failed(code='cache-command', detail='Cache cleanup could not finish.')
        self.assertTrue(self.view()['blocking'])
        self.failed(
            code='cache-command',
            session='an earlier provider session',
            at=100,
        )
        self.assertTrue(self.view()['blocking'])  # still inside the ten minutes
        self.failed(
            code='cache-command',
            session='an earlier provider session',
            at=700,
        )
        self.assertFalse(self.view()['blocking'])  # a new session, long ago: nothing holds

    def test_the_notice_from_october_10_is_not_blocking_with_the_permission_on(self):
        """Andrew's Mac as the Slack report showed it: a record from before 1.64 (no code) naming
        "Model controls", over "Cache cleanup · On"."""
        self.failed(detail=LEGACY_PERMISSION_DETAIL, at=14 * 86400)
        del self.o.state['cacheRecovery']['code']
        self.permission('ready')
        view = self.view()
        self.assertIs(view['blocking'], False)
        self.assertEqual(view['detail'], PERMISSION_DETAIL)
        self.permission('required')
        view = self.view()
        self.assertIs(view['blocking'], True)
        self.assertEqual(view['detail'], PERMISSION_DETAIL)
        self.assertNotIn('Model controls', view['detail'])
        self.assertIn('Model & service details', view['detail'])

    def test_a_failure_for_another_reason_keeps_its_own_words(self):
        self.permission('ready')
        self.failed(code='cache-command', detail=COMMAND_FAILED)
        self.assertEqual(self.view()['detail'], COMMAND_FAILED)

    def test_the_session_stays_private_and_only_a_failure_is_judged(self):
        self.permission('required')
        self.failed()
        self.assertNotIn('session', self.view())
        for status in ('running', 'cleared', 'loaded', 'not-needed'):
            view = self.view({'session': 's', 'status': status, 'at': self.now - 10})
            self.assertNotIn('blocking', view, status)
            self.assertNotIn('session', view)
        self.assertEqual(self.view({}), {})
        self.assertEqual(self.o.cleanup_view(None, 'k', self.now), {})

    def test_the_permission_is_not_read_without_a_permission_failure(self):
        self.o.manual_selection.permission_status = Mock()
        self.failed(code='cache-command')
        self.view()
        self.view({'status': 'cleared'})
        self.o.manual_selection.permission_status.assert_not_called()


class InterruptedAndUnneededTests(unittest.TestCase):
    """B5 and P-5 (Oct 24): a `running` record nothing finished, and a `not-needed` one that ran
    no purge, must not hold the cleanup for a provider session."""

    setUp = fixtures.WarmupControllerTests.setUp
    tearDown = fixtures.WarmupControllerTests.tearDown
    advance = fixtures.WarmupControllerTests.advance
    cold = CacheControllerTests.cold

    def record(self, status, age, **change):
        self.o.state['cacheRecovery'] = {
            'session': session_key(self.raw),
            'at': self.now - age,
            'status': status,
            'model': 'a',
            **change,
        }

    def limit(self):
        return self.o.cache_recovery_limit(session_key(self.raw), self.now)

    def test_a_running_record_is_interrupted_only_once_a_purge_could_have_finished(self):
        self.assertFalse(cleanup_interrupted({'status': 'running', 'at': 100}, 150))
        self.assertTrue(cleanup_interrupted({'status': 'running', 'at': 100}, 400))
        self.assertFalse(cleanup_interrupted({'status': 'failed', 'at': 0}, 400))
        self.assertFalse(cleanup_interrupted(None, 400))

    def test_an_interrupted_cleanup_keeps_the_ten_minutes_but_not_the_session(self):
        self.record('running', 30)
        self.assertRegex(self.limit(), 'already attempted')  # it may still be running
        self.record('running', 300)
        self.assertRegex(self.limit(), 'cooling down')
        self.record('running', 650)
        self.assertIsNone(self.limit())

    def test_an_interrupted_cleanup_shows_as_failed_with_its_own_words(self):
        self.record('running', 650)
        view = self.o.cleanup_view(self.o.state['cacheRecovery'], session_key(self.raw), self.now)
        self.assertEqual((view['status'], view['detail']), ('failed', INTERRUPTED_DETAIL))
        self.assertIs(view['blocking'], False)
        self.record('running', 300)
        view = self.o.cleanup_view(self.o.state['cacheRecovery'], session_key(self.raw), self.now)
        self.assertIs(view['blocking'], True)

    def test_a_cleanup_that_was_not_needed_holds_nothing(self):
        self.record('not-needed', 30)
        self.assertIsNone(self.limit())
        self.assertFalse(cleanup_ran(self.o.state['cacheRecovery']))
        for status in ('cleared', 'failed', 'running'):
            self.assertTrue(cleanup_ran({'status': status, 'code': 'cache-command'}), status)
        self.assertFalse(cleanup_ran({'status': 'failed', 'code': 'cache-permission'}))

    def test_without_the_permission_nothing_is_sent_and_no_slot_is_spent(self):
        """B7/B8: the warm-up must not send `sudo purge` or take a Guardian slot."""
        self.cold()
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'required'})
        self.o.guardian_purge = Mock(return_value=None)
        with patch('optimizer.clear_file_cache') as run:
            with self.assertRaises(WarmupError) as caught:
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        self.assertEqual(caught.exception.code, 'cache-permission')
        run.assert_not_called()
        self.o.guardian_purge.assert_not_called()
        self.assertNotIn('cacheRecovery', self.o.state)

    def test_the_retry_rule_of_a_failed_warm_up_cleanup_is_stated(self):
        self.cold()
        refusal = CacheRecoveryError('Cache cleanup could not finish.')
        with patch('optimizer.clear_file_cache', side_effect=refusal):
            with self.assertRaises(WarmupError):
                self.o.recover_file_cache(self.raw, 'a', ['--local-endpoint'])
        # A command error from the command itself keeps its words; only a refusal is relabelled.
        self.assertEqual(self.o.state['cacheRecovery']['detail'], 'Cache cleanup could not finish.')
        self.assertEqual(
            failure_fields(
                CacheRecoveryError('x', code='cache-permission'),
                lambda: listed('ready'),
                retry=RETRY_PER_SESSION,
            )['detail'],
            COMMAND_FAILED + RETRY_PER_SESSION,
        )
        self.assertIn('Model & service details', ENABLE_HINT)

    def test_a_warm_up_without_the_permission_stops_saying_why_and_sends_nothing(self):
        self.cold()
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'required'})
        self.o.guardian_purge = Mock(return_value=None)
        with patch('optimizer.clear_file_cache') as run, patch('optimizer.prewarm') as warm:
            with self.assertRaises(WarmupError) as caught:
                self.o.perform_prewarm('a', self.raw, ['--local-endpoint'])
        self.assertEqual(caught.exception.code, 'cache-permission')
        self.assertIn('Model & service details', str(caught.exception))
        run.assert_not_called()
        warm.assert_not_called()
        self.o.guardian_purge.assert_not_called()

    def test_a_cleanup_refused_after_its_record_was_written_leaves_no_running_record(self):
        o = Mock()
        o.lock = __import__('threading').RLock()
        o.state = {'cacheRecovery': {'requestId': 'r1', 'status': 'running', 'at': 1}}
        with self.assertRaises(ValueError):
            with unsent_cleanup(o, 'r1'):
                raise ValueError('refused')
        self.assertEqual(o.state['cacheRecovery']['status'], 'not-needed')
        o.save.assert_called_once()
        # Another request's record, or one that already moved on, is left alone.
        o.state = {'cacheRecovery': {'requestId': 'r2', 'status': 'running'}}
        with self.assertRaises(ValueError):
            with unsent_cleanup(o, 'r1'):
                raise ValueError('refused')
        self.assertEqual(o.state['cacheRecovery']['status'], 'running')


if __name__ == '__main__':
    unittest.main()
