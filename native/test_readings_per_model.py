"""59: readings go on for the loaded model when one model of a pair can't load (Oct 10: Nemotron +
Qwen3.5-9B on a 48 GB Mac; the failed pair warm-up paused every reading all session)."""

import copy, unittest
from unittest.mock import Mock, patch
from history import History
from model_combinations import selection_key
from model_readiness import readiness, session_key
from provider_sessions import ProviderSessions
from traffic_pulse import TrafficPulse
from test_prewarm import NOW, WarmupControllerTests

NEMO, QWEN = 'nvidia-nemotron-3.5-lightning', 'Qwen3.5-9B'
REFUSAL = {
    'model': NEMO,
    'message': 'Insufficient memory (19.6 GB free, need 27.8 GB) even after evicting every idle model',
}


def state(**changes):
    return {
        'pid': 10,
        'started_at': NOW - 100,
        'written_at': NOW,
        'attestation_public_key': 'device',
        'advertised_models': [NEMO, QWEN],
        'current_model': QWEN,
        'warm_models': [QWEN],
        'trust': {'status': 'online'},
        'inference_active': False,
        'stats': {'requests_served': 16, 'tokens_generated': 4000},
        'last_model_load_error': {**REFUSAL, 'at': NOW - 50},
        **changes,
    }


def proof(raw, at=NOW - 1):
    return {
        'session': session_key(raw),
        'model': selection_key(raw['advertised_models']),
        'status': 'ready',
        'verifiedAt': at,
    }


class ReadinessTests(unittest.TestCase):
    def test_a_pair_with_one_model_loaded_keeps_readings_for_it(self):
        raw = state()
        result = readiness(raw, proof(raw), NOW, True)
        self.assertFalse(result['counting'])  # pair statistics and controls stay a full pair's
        self.assertTrue(result['serving'])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['verifiedAt'], NOW - 1)
        lines = {line['model']: line for line in result['perModel']}
        self.assertTrue(lines[QWEN]['loaded'])
        self.assertEqual(
            (lines[NEMO]['loaded'], lines[NEMO]['reason'], lines[NEMO]['needGB'], lines[NEMO]['freeGB']),
            (False, 'memory', 27.8, 19.6),
        )
        # Both loaded: counting as before.
        both = state(warm_models=[NEMO, QWEN])
        result = readiness(both, proof(both), NOW, True)
        self.assertTrue(result['counting'])
        self.assertTrue(all(line['loaded'] for line in result['perModel']))
        # Neither loaded, an unverified check, or a sample older than the check: still paused.
        for raw, p in (
            (state(warm_models=[]), proof(state())),
            (state(), {**proof(state()), 'status': 'failed'}),
            (state(), proof(state(), at=NOW + 1)),
        ):
            result = readiness(raw, p, NOW, True)
            self.assertFalse(result['counting'] or result.get('serving'))
        self.assertEqual(
            readiness(state(), {**proof(state()), 'status': 'failed'}, NOW, True)['verify'],
            'unchecked',
        )

    def test_single_model_behaviour_is_unchanged(self):
        raw = state(advertised_models=[QWEN], last_model_load_error=None)
        self.assertTrue(readiness(raw, proof(raw), NOW, True)['counting'])
        cold = {**raw, 'warm_models': []}
        result = readiness(cold, proof(raw), NOW, True)
        self.assertFalse(result['counting'] or result.get('serving'))
        self.assertIn("isn't loaded right now", result['detail'])
        self.assertEqual(result['perModel'], [{'model': QWEN, 'loaded': False, 'reason': 'not-loaded'}])

    def test_an_older_sessions_load_error_is_not_this_ones_reason(self):
        raw = state(last_model_load_error={**REFUSAL, 'at': NOW - 500})
        line = next(l for l in readiness(raw, proof(raw), NOW, True)['perModel'] if l['model'] == NEMO)
        self.assertEqual(line['reason'], 'not-loaded')

    def test_session_warm_time_and_traffic_go_on_while_partial(self):
        h = History(':memory:')
        self.addCleanup(h.close)
        sessions = ProviderSessions(h, '/nonexistent', Mock(return_value=True))
        pulse = TrafficPulse(h)
        session = None
        for i in range(0, 31, 3):
            raw = state(
                written_at=NOW + i,
                stats={'requests_served': 16 + i, 'tokens_generated': 4000 + 100 * i},
            )
            tracking = readiness(raw, proof(state()), NOW + i, True)
            session = sessions.observe('account', raw, NOW + i, tracking)
            reading = pulse.observe('account', raw, session, tracking, NOW + i)
        self.assertEqual(session['performance']['status'], 'partial')
        self.assertGreater(session['performance']['seconds'], 0)
        self.assertEqual(reading['status'], 'live')
        self.assertIsNotNone(reading['windows']['60']['tokensPerSecond'])


class WarmupRecheckTests(unittest.TestCase):
    setUp = WarmupControllerTests.setUp
    tearDown = WarmupControllerTests.tearDown
    advance = WarmupControllerTests.advance

    def pair(self, warm, served=True):
        self.raw.update(
            advertised_models=['a', 'b'],
            current_model='a',
            warm_models=warm,
            stats={'requests_served': 5, 'tokens_generated': 50}
            if served
            else {'requests_served': 0, 'tokens_generated': 0},
        )
        self.o.raw = copy.deepcopy(self.raw)
        self.o.local = [
            {'id': 'a', 'estimated_memory_gb': 6},
            {'id': 'b', 'estimated_memory_gb': 24},
        ]
        self.o.catalog = [
            {'id': 'a', 'active': True, 'min_ram_gb': 24},
            {'id': 'b', 'active': True, 'min_ram_gb': 24},
        ]
        self.o.read_options = Mock(return_value=(selection_key(['a', 'b']), ['--local-endpoint'], {}))

    def test_outside_pair_with_one_model_loaded_is_recorded_passively(self):
        self.pair(['a'])
        with patch('optimizer.local_request') as request, patch('optimizer.prewarm') as warm:
            self.assertFalse(self.o.tick_prewarm(NOW))
        request.assert_not_called()
        warm.assert_not_called()
        self.assertEqual(self.o.warmup['status'], 'ready')
        self.assertEqual(self.o.warmup['model'], selection_key(['a', 'b']))
        tracking = self.o.tracking({**self.raw, 'written_at': NOW + 1}, NOW + 1, cleared=False)
        self.assertTrue(tracking['serving'])
        self.assertFalse(tracking['counting'])
        # Once the other model loads, the pair counts as before (no second check needed).
        tracking = self.o.tracking(
            {**self.raw, 'warm_models': ['a', 'b'], 'written_at': NOW + 1}, NOW + 1, cleared=False
        )
        self.assertTrue(tracking['counting'])

    def test_bloomgauges_own_pair_warm_up_still_loads_both(self):
        self.pair(['a'])
        self.assertFalse(self.o.served_warm(self.raw, NOW))

    def failed_while_cold(self):
        """Two warm-ups failed while 'b' couldn't load (unserved: nothing to prove passively)."""
        self.pair(['a'], served=False)
        key = session_key(self.raw)
        self.o.warmup = {
            'session': key,
            'model': selection_key(['a', 'b']),
            'status': 'failed',
            'attempts': 2,
            'attemptedAt': NOW - 600,
            'failureCode': 'cache-recovery-limited',
        }
        self.o.warmup_launch = (key, False)

    def test_failed_check_runs_once_more_when_every_model_is_loaded(self):
        self.failed_while_cold()
        with patch('optimizer.local_request'), patch.object(
            self.o, 'perform_prewarm', return_value=True
        ) as warm:
            self.assertFalse(self.o.tick_prewarm(NOW))  # 'b' still cold: no retry
            warm.assert_not_called()
            self.raw['warm_models'] = ['a', 'b']
            self.o.raw = copy.deepcopy(self.raw)
            self.assertTrue(self.o.tick_prewarm(NOW))
            self.o.warmup_worker.join(2)
            warm.assert_called_once()
        self.assertEqual(self.o.warmup_launch, (session_key(self.raw), True))

    def test_the_extra_check_is_one_per_session(self):
        self.failed_while_cold()
        self.raw['warm_models'] = ['a', 'b']
        self.o.raw = copy.deepcopy(self.raw)

        def fail(*args, **kwargs):
            self.o.warmup.update(status='failed', attempts=2)

        with patch('optimizer.local_request'), patch.object(
            self.o, 'perform_prewarm', side_effect=fail
        ) as warm:
            self.assertTrue(self.o.tick_prewarm(NOW))
            self.o.warmup_worker.join(2)
            self.assertFalse(self.o.tick_prewarm(NOW + 120))
            warm.assert_called_once()

    def test_a_check_that_failed_with_every_model_loaded_is_not_repeated(self):
        self.failed_while_cold()
        self.o.warmup_launch = (session_key(self.raw), True)
        self.raw['warm_models'] = ['a', 'b']
        self.o.raw = copy.deepcopy(self.raw)
        with patch('optimizer.local_request'), patch.object(self.o, 'perform_prewarm') as warm:
            self.assertFalse(self.o.tick_prewarm(NOW))
        warm.assert_not_called()

    def test_recheck_button_starts_one_more_check(self):
        self.failed_while_cold()
        self.o.warmup_launch = (session_key(self.raw), True)  # the automatic re-check is used up
        result = self.o.automatic_control.action({'action': 'recheck-warmup'})
        self.assertEqual(result['status'], 'checking')
        self.assertEqual(self.o.warmup['attempts'], 0)
        # Once a minute at most; options refused.
        self.assertEqual(self.o.recheck_warmup(NOW + 10)['detail'], 'Checked a moment ago.')
        with self.assertRaises(ValueError):
            self.o.automatic_control.action({'action': 'recheck-warmup', 'models': ['a']})
        with patch('optimizer.local_request'), patch.object(
            self.o, 'perform_prewarm', return_value=True
        ) as warm:
            # 'b' still doesn't fit: the usual memory check waits, sending nothing.
            self.assertFalse(self.o.tick_prewarm(NOW))
            self.assertIn('memory', self.o.warmup['detail'])
            warm.assert_not_called()
            self.raw['warm_models'] = ['a', 'b']
            self.o.raw = copy.deepcopy(self.raw)
            self.assertTrue(self.o.tick_prewarm(NOW))
            self.o.warmup_worker.join(2)
            warm.assert_called_once()

    def test_recheck_proves_a_serving_pair_at_once(self):
        self.failed_while_cold()
        self.raw['stats'] = {'requests_served': 5, 'tokens_generated': 50}
        self.o.raw = copy.deepcopy(self.raw)
        self.assertEqual(self.o.recheck_warmup(NOW)['status'], 'ready')
        self.assertEqual(self.o.warmup['status'], 'ready')


    def test_partial_time_stays_out_of_the_pairs_baseline_but_feeds_the_live_pace(self):
        """Coordinator, Oct 13: the pair's typical figure (live_earnings: projection.evidence →
        opt_ready_minutes) counts only both-loaded time; the live pace (session_ready_intervals)
        uses partial time too."""
        self.pair(['a'])
        self.o.warmup = {**proof(self.raw), 'verifiedAt': NOW - 1}
        self.o.identity_hardware = True
        sessions = ProviderSessions(self.h, self.tmp.name, Mock(return_value=True))

        def run(warm, start):
            for i in range(0, 31, 3):
                self.now = start + i
                raw = {
                    **self.raw,
                    'warm_models': warm,
                    'written_at': start + i,
                    'stats': {'requests_served': 5 + i, 'tokens_generated': 50 + 10 * i},
                }
                tracking = self.o.tracking(raw, start + i, cleared=False)
                sessions.observe('test', raw, start + i, tracking)
                self.o.observe(
                    'test',
                    raw,
                    {'at': start + i, 'provider': {'online': True, 'tracking': tracking}},
                )
            return tracking

        def minutes():
            return self.h.db.execute('SELECT COALESCE(SUM(seconds),0) FROM opt_ready_minutes').fetchone()[0]

        def intervals():
            return self.h.db.execute(
                'SELECT COALESCE(SUM(end-start),0) FROM session_ready_intervals'
            ).fetchone()[0]

        tracking = run(['a'], NOW)
        self.assertEqual(tracking['status'], 'partial')
        self.assertEqual(minutes(), 0)
        self.assertGreater(intervals(), 0)
        # Both loaded: the pair's own minutes are recorded as before.
        tracking = run(['a', 'b'], NOW + 60)
        self.assertTrue(tracking['counting'])
        self.assertGreater(minutes(), 0)


if __name__ == '__main__':
    unittest.main()
