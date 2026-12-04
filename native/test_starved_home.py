"""The starved-home notice (Oct 1, a beta 45 trace): with the Manager on, a model Darkbloom paid
only the base reward for 2 h of awake time gets one problems notice per spell
(stall_recovery.starved_spell, class_work, starved_text; StallControl.starved)."""

import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock
from unittest.mock import Mock

import stall_recovery as sr
from model_combinations import selection_key
from history import History
from optimizer_store import OptimizerStore
from stall_control import StallControl

GEMMA = 'gemma-4-26b-qat-4bit'
GPT = 'gpt-oss-20b'
T0 = 1_800_000_000
MANAGER = {'mode': 'demand', 'demandPolicy': {'managerStrategy': 1}}


def signal(minutes=120, since=T0, code='base_only', model=GEMMA, **kw):
    return {
        'code': code,
        'model': model,
        'since': since,
        'silenceSeconds': 60 * minutes,
        'basePaid': code == 'base_only',
        'accountShared': False,
        'at': (since or T0) + 60 * minutes,
        **kw,
    }


def estimate(model, req_h=90.0, providers=7, windows=24, source='cell', dedicated=True):
    return {
        'model': model,
        'source': source,
        'dedicated_only': dedicated,
        'providers': providers,
        'windows': windows,
        'req_h': req_h,
    }


def bench(zero=0.95, peers=4, windows=24, model=GEMMA):
    return {'model': model, 'windows': windows, 'peers': peers, 'peer_p_zero': zero}


class PureTests(unittest.TestCase):
    def test_the_spell_counts_after_two_awake_hours_only(self):
        self.assertIsNone(sr.starved_spell(signal(minutes=119), GEMMA))
        self.assertEqual(sr.starved_spell(signal(minutes=120), GEMMA), T0)
        self.assertEqual(sr.starved_spell(signal(minutes=240), GEMMA), T0)
        for s, model in (
            (signal(code='earning'), GEMMA),
            (signal(code='not_eligible'), GEMMA),
            (signal(basePaid=False), GEMMA),  # another Mac's base reward on a shared account
            (signal(accountShared=True), GEMMA),
            (signal(model=GPT), GEMMA),  # the verdict is about another model
            (signal(), selection_key([GEMMA, GPT])),
            (signal(since=None), GEMMA),
            (None, GEMMA),
        ):
            self.assertIsNone(sr.starved_spell(s, model), (s, model))

    def test_another_model_needs_an_hour_of_class_evidence(self):
        table = {'models': [estimate(GPT, req_h=85), estimate('qwen3.5-9b', req_h=70)]}
        work = sr.class_work(table, bench(), GEMMA)
        self.assertEqual(work['other'], {'model': GPT, 'reqPerHour': 85, 'macs': 7})
        self.assertEqual((work['zeroShare'], work['peers'], work['starved']), (0.95, 4, True))
        for e in (
            estimate(GPT, providers=4),
            estimate(GPT, windows=11),  # under an hour of 5-minute windows: gpt-oss is lumpy
            estimate(GPT, req_h=59),
            estimate(GPT, source='neighbour'),  # the same chip with more memory isn't "like yours"
            estimate(GPT, dedicated=False),
            estimate(GEMMA, req_h=500),  # the home model itself
            estimate(selection_key([GPT, 'qwen3.5-9b'])),
        ):
            self.assertIsNone(sr.class_work({'models': [e]}, None, GEMMA)['other'], e)
        # The home's zero share needs enough of this Mac's windows on it and 3 peers.
        self.assertFalse(sr.class_work(None, bench(peers=2), GEMMA)['starved'])
        self.assertFalse(sr.class_work(None, bench(zero=0.79), GEMMA)['starved'])
        self.assertIsNone(sr.class_work(None, bench(windows=11), GEMMA)['zeroShare'])
        self.assertIsNone(sr.class_work(None, bench(model=GPT), GEMMA)['zeroShare'])
        self.assertIsNone(sr.class_work(None, None, None))
        self.assertEqual(sr.class_work(None, bench(), None)['model'], GEMMA)

    def test_both_texts(self):
        self.assertEqual(
            sr.starved_text(GEMMA, {'other': {'model': GPT, 'reqPerHour': 85, 'macs': 7}}),
            'Gemma 4 26B: idle 2 h, no paid jobs. Macs like yours running GPT-OSS 20B are getting '
            'work. To try it, open Why not earning? in BloomGauge.',
        )
        for work in (None, {'other': None, 'starved': True}):
            self.assertEqual(
                sr.starved_text(GEMMA, work),
                'Gemma 4 26B: idle 2 h, no paid jobs. Restarting Darkbloom often fixes this. You can '
                'restart it from Why not earning?',
            )
        for text in (sr.starved_text(GEMMA, None), sr.starved_text(GPT, {'other': {'model': GEMMA}})):
            self.assertIn(sr.STARVED_WORDS, text)
            self.assertNotIn('alarm', text.lower())
            self.assertLessEqual(len(text), 240)  # one phone push


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.store = OptimizerStore(self.h)
        self.signal = signal()
        self.table = {'models': [estimate(GPT)]}
        self.o = SimpleNamespace(
            store=self.store,
            lock=threading.RLock(),
            guardian_verdict=SimpleNamespace(stall_signal=lambda now: self.signal),
            network_evidence=SimpleNamespace(
                table=lambda hours, now: self.table,
                self_percentile=lambda hours, now: bench(),
            ),
        )
        self.control = StallControl(
            self.o, keychain=lambda: None, route=Mock(), local=Mock()
        )

    def raw(self, now):
        return {
            'advertised_models': [GEMMA],
            'warm_models': [GEMMA],
            'written_at': now,
            'trust': {'status': 'online'},
        }

    def run_at(self, now, settings=MANAGER):
        self.control.starved('acct', 'mac', settings, self.raw(now), now)
        return self.notices()

    def notices(self):
        with self.h.lock:
            return [
                tuple(r)
                for r in self.h.db.execute(
                    "SELECT at,kind,model,detail FROM opt_events WHERE kind='manager-notice' "
                    'ORDER BY at'
                )
            ]

    def test_once_at_two_awake_hours_not_before_not_twice(self):
        self.signal = signal(minutes=119)
        self.assertEqual(self.run_at(T0 + 119 * 60), [])
        self.signal = signal(minutes=120)
        told = self.run_at(T0 + 7200)
        self.assertEqual(len(told), 1)
        self.assertEqual(told[0][1:3], ('manager-notice', GEMMA))
        self.assertTrue(told[0][3].startswith('Gemma 4 26B: idle 2 h, no paid jobs. Macs like yours'))
        self.signal = signal(minutes=200)
        self.assertEqual(len(self.run_at(T0 + 12000)), 1)
        # Across an app restart too (the database says it went out).
        fresh = StallControl(self.o, keychain=lambda: None, route=Mock(), local=Mock())
        fresh.starved('acct', 'mac', MANAGER, self.raw(T0 + 12060), T0 + 12060)
        self.assertEqual(len(self.notices()), 1)

    def test_resets_after_a_paid_job(self):
        self.run_at(T0 + 7200)
        later = T0 + 7200 + 1800  # a paid job: a new base-only spell begins
        self.signal = signal(minutes=60, since=later)
        self.assertEqual(len(self.run_at(later + 3600)), 1)
        self.signal = signal(minutes=120, since=later)
        self.table = None  # no class evidence this time: the restart text
        told = self.run_at(later + 7200)
        self.assertEqual(len(told), 2)
        self.assertEqual(
            told[1][3],
            'Gemma 4 26B: idle 2 h, no paid jobs. Restarting Darkbloom often fixes this. You can '
            'restart it from Why not earning?',
        )

    def test_not_when_a_stall_notice_went_out_this_spell(self):
        self.store.event('acct', 'mac', T0 + 3000, 'stall-hold', GEMMA, 'No work after a restart.')
        self.assertEqual(self.run_at(T0 + 7200), [])
        # One before the spell doesn't count.
        self.signal = signal(since=T0 + 4000)
        self.assertEqual(len(self.run_at(T0 + 4000 + 7200)), 1)

    def test_not_when_the_update_check_alerted_this_spell(self):
        # One incident, one alert: the update check's problem alert in this spell covers it,
        # as it covers a stall hold (guardian_release_guard.problem_alerted).
        calls = []

        def alerted(h, since, until):
            calls.append((since, until))
            return since <= T0 + 600 <= until  # an alert at T0 + 10 min that still stands

        guard = SimpleNamespace(problem_alerted=alerted)
        with mock.patch.dict(sys.modules, {'guardian_release_guard': guard}):
            self.assertEqual(self.run_at(T0 + 7200), [])
            self.assertEqual(calls, [(T0, T0 + 7200)])
            # Settled for this spell: not asked again every tick.
            self.assertEqual(self.run_at(T0 + 7300), [])
            self.assertEqual(len(calls), 1)
            # The next spell, after the alert: the notice goes out.
            self.signal = signal(since=T0 + 9000)
            self.assertEqual(len(self.run_at(T0 + 9000 + 7200)), 1)

    def test_only_under_the_manager_with_the_model_loaded(self):
        self.assertEqual(self.run_at(T0 + 7200, {'mode': 'demand', 'demandPolicy': {'managerStrategy': 0}}), [])
        self.assertEqual(self.run_at(T0 + 7200, {'mode': 'manual'}), [])
        raw = {**self.raw(T0 + 7200), 'warm_models': []}
        self.control.starved('acct', 'mac', MANAGER, raw, T0 + 7200)
        self.assertEqual(self.notices(), [])
        self.o.guardian_verdict = None  # no verdict in this build: never
        self.assertEqual(self.run_at(T0 + 7200), [])

    def test_sent_through_the_problems_alerts_with_its_own_title(self):
        self.run_at(T0 + 7200)
        push = Mock()
        push.enqueue_notice.return_value = True
        self.control.notices_after = 0
        self.control.send_pending('acct', 'mac', push, T0 + 7210)
        push.enqueue_notice.assert_called_once()
        args = push.enqueue_notice.call_args[0]
        self.assertEqual(args[2], 'BloomGauge · Idle 2 h')
        self.assertTrue(args[3].startswith('Gemma 4 26B: idle 2 h, no paid jobs.'))

    def test_the_ladder_is_unchanged(self):
        # The notice is no ladder step: the next evaluation sees no attempt.
        self.run_at(T0 + 7200)
        _, _, attempts, _ = self.control.observations('acct', 'mac', T0 + 7260)
        self.assertEqual(attempts, [])


if __name__ == '__main__':
    unittest.main()
