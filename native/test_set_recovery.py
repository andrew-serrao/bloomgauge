"""Beta 59: recovery for a Manual set of 2 or more models (BK Guardian's catches 2, 3 and 6).

Guardian.unstick_set on the stall ladder's fixture (test_stall_recovery: steady work on 'a' until
T0, then none while its demand holds): a test request is due at T0+5 min, a restart at T0+8 min.
The restart is a plain `darkbloom restart` (the list stays); a set is stuck only when none of its
models got paid work; nothing within two minutes of a mode change."""

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import guardian_fit
import guardian_modes as gm
import test_guardian_autopilot as ga
import test_manual_set as tms
import test_stall_recovery as ladder

T0 = ladder.T0
SET = ['a', 'b', 'c']


def settings_for(models=SET, **extra):
    return {'mode': 'observe', 'manualSet': {'id': 'x', 'models': list(models), 'at': 1}, **extra}


class SetRecoveryTests(unittest.TestCase):
    setUp = ga.UnstickTests.setUp
    tearDown = ga.UnstickTests.tearDown
    patch_toml = ga.UnstickTests.patch_toml
    control = ga.UnstickTests.control
    scope_view = ga.UnstickTests.scope_view
    kinds = ga.UnstickTests.kinds

    def raw_at(self, now, advertised=None, warm=('a',)):
        return {
            'started_at': T0 - 9000,
            'pid': 1,
            'written_at': now - 2,
            'advertised_models': list(advertised or SET),
            'warm_models': list(warm),
            'trust': {'status': 'online', 'trust_level': 'hardware'},
            'inference_active': False,
        }

    def tick(self, now, settings=None, models=SET, raw=None):
        raw = raw or self.raw_at(now)
        self.o.read_state = lambda: dict(raw)
        settings = settings or settings_for(models)
        self.toml = list(models)
        self.s = {
            **gm.decide(settings, True, False, None, False, None, False, None, raw['started_at'],
                        False, len(models)),
            'set': sorted(models),
        }  # fmt: skip
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        text = self.guardian.unstick_set(now, settings, live, raw, self.s)
        worker = self.o.worker
        if worker is not None:
            worker.join(5)
        return text

    def test_a_set_gets_a_test_request_to_a_loaded_member_then_one_plain_restart(self):
        self.tick(T0 + 300)
        self.assertEqual(self.kinds()[:1], ['stall-probe'])
        self.assertEqual(self.stall.start_nudge.call_args.args[2], 'a')  # the loaded member
        text = self.tick(T0 + 480)
        self.assertIn('Restarting Darkbloom with your 3 models', text)
        self.runner.assert_called_once()
        self.assertEqual(self.runner.call_args.args[0], ['/fake/darkbloom', 'restart'])  # no --model
        self.assertEqual(self.o.restart_service.call_args.args[0], 'guardian.set-stall')
        self.assertIn('stall-restart', self.kinds())
        recorded = [c for c in self.checks if c.get('record')]
        self.assertEqual(len(recorded), 1)
        self.assertEqual((recorded[0]['action'], recorded[0]['plain']), ('restart', True))
        self.assertIsNone(self.o.state.get('pending'))
        self.assertTrue(
            any('restarted Darkbloom with your 3 models (the same list)' in e[2]
                for e in self.store.events)
        )  # fmt: skip

    def test_the_serving_verification_restart_works_for_a_set_too(self):
        # Darkbloom hasn't verified this Mac's session: one plain restart in every mode. Before
        # beta 59 a list of 3 models held it ("more than two models are loaded").
        verify = {'step': 'restart', 'status': 'stalled', 'trigger': 'verify', 'model': 'a',
                  'reason': "Darkbloom hasn't verified this Mac's session since 3:12 PM.",
                  'episodeStart': T0, 'verify': {'step': 'restart', 'model': 'a', 'since': T0}}  # fmt: skip
        self.stall.verify_result = Mock(return_value=verify)
        raw = self.raw_at(T0 + 900)
        self.o.read_state = lambda: dict(raw)
        self.toml = list(SET)
        settings = settings_for()
        s = self.s = {**gm.decide(settings, True, False, None, False, None, False, None,
                                  raw['started_at'], False, 3), 'set': SET}  # fmt: skip
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        self.assertTrue(self.guardian.verify(T0 + 900, settings, live, raw, s))
        self.o.worker.join(5)
        self.runner.assert_called_once()
        self.assertEqual(self.runner.call_args.args[0], ['/fake/darkbloom', 'restart'])
        self.assertEqual(self.o.restart_service.call_args.args[0], 'guardian.verify')
        self.assertIn('stall-restart', self.kinds())
        # A list Darkbloom would start that isn't the set waits (it could bring back other models).
        self.runner.reset_mock()
        self.toml = ['a', 'b']
        self.assertEqual(self.guardian.verify_unsafe(raw, s), 'Darkbloom’s settings name a, b, not your set')

    def test_a_pair_s_minutes_are_written_under_its_own_key_and_still_work(self):
        # BloomGauge records ready minutes for a one or two model selection under its key (a
        # pair's is 'pair:[...]'), and only while both models are loaded.
        from model_combinations import selection_key

        pair = selection_key(['a', 'b'])
        self.h.db.execute('DELETE FROM opt_ready_minutes')
        for m in ladder.flow(pair, 30, 10) + ladder.silent(pair, minutes=20):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', m['at'], m['model'], 60, m['jobs'], 0, 0),
            )
        for row in ladder.network('a', end=T0 + 1200)['a']:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], pair, row['active'], 0, row['warm'], 100),
            )
        self.tick(T0 + 300, models=['a', 'b'], raw=self.raw_at(T0 + 300, advertised=['a', 'b']))
        self.assertIn('stall-probe', self.kinds())
        self.tick(T0 + 480, models=['a', 'b'], raw=self.raw_at(T0 + 480, advertised=['a', 'b']))
        self.runner.assert_called_once()

    def test_darkbloom_s_own_counter_rising_means_the_set_is_serving(self):
        # The pair's minutes are missing while one model is cold, but Darkbloom's per-process
        # counter shows the other serving: nothing is sent.
        def raw(now, served):
            r = self.raw_at(now)
            r['stats'] = {'requests_served': served}
            return r

        self.tick(T0 + 250, raw=raw(T0 + 250, 10))  # the first reading is only a base
        self.tick(T0 + 280, raw=raw(T0 + 280, 13))  # it moved: the other model is serving
        self.tick(T0 + 300, raw=raw(T0 + 300, 13))
        self.assertNotIn('stall-probe', self.kinds())
        self.tick(T0 + 480, raw=raw(T0 + 480, 13))
        self.runner.assert_not_called()

    def test_a_set_of_three_has_no_minutes_so_the_ladder_stays_quiet(self):
        # No ready minutes are written for a selection of 3+ models: nothing to judge a stall by,
        # so nothing is sent (a restart for it would be a guess).
        self.h.db.execute('DELETE FROM opt_ready_minutes')
        for dt in (300, 900, 3600):
            self.tick(T0 + dt)
        self.runner.assert_not_called()
        self.assertEqual([k for k in self.kinds() if k in ('stall-probe', 'stall-restart')], [])
        self.assertIn('can’t tell when work stops', gm.set_text(SET))
        self.assertIn('restarts Darkbloom with the same list', gm.set_text(['a', 'b']))

    def test_a_hold_or_test_request_line_is_cleared_when_work_resumes(self):
        # Oct 9 soak: the stall hold stayed the optimizer's status detail for hours after work
        # resumed, because nothing wrote over it.
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        settings = settings_for()
        self.toml = list(SET)

        def keep(now):
            raw = self.raw_at(now)
            self.o.read_state = lambda: dict(raw)
            self.s = {**gm.decide(settings, True, False, None, False, None, False, None,
                                  raw['started_at'], False, 3), 'set': SET}  # fmt: skip
            self.guardian.keep_set(now, settings, live, raw, self.s, True)
            if self.o.worker is not None:
                self.o.worker.join(5)

        keep(T0 + 300)
        self.assertIn('test request', self.o.detail)  # the probe's line
        for at in (T0 + 400, T0 + 460, T0 + 520):  # work resumes
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', at, 'a', 60, 8, 0, 0),
            )
        keep(T0 + 600)
        self.assertEqual(self.o.detail, self.s['reason'])
        self.o.detail = 'something else wrote this'
        keep(T0 + 660)
        self.assertEqual(self.o.detail, 'something else wrote this')  # never over another writer

    def test_another_macs_credits_on_the_account_do_not_make_a_stuck_set_serving(self):
        # Fable pass, Oct 10: last_paid()'s credits are account-wide; a sibling Mac earning must not
        # silence this Mac's ladder for ever.
        self.h.db.execute("INSERT INTO opt_identity VALUES('mac','p-this')")
        for at, provider in ((T0 + 120, 'p-other'), (T0 + 200, 'p-other-2')):
            self.h.db.execute(
                'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                ('acct', at, provider, at, 'a', 1500, 20),
            )
        self.tick(T0 + 300)
        self.assertIn('stall-probe', self.kinds())
        self.tick(T0 + 480)
        self.runner.assert_called_once()

    def test_this_macs_own_credits_do_make_it_serving(self):
        self.h.db.execute("INSERT INTO opt_identity VALUES('mac','p-this')")
        self.h.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)', ('acct', 1, 'p-this', T0 + 150, 'b', 1500, 20)
        )
        self.tick(T0 + 300)
        self.assertNotIn('stall-probe', self.kinds())
        self.tick(T0 + 480)
        self.runner.assert_not_called()

    def test_the_hold_blames_routing_only_when_demand_held(self):
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        settings = settings_for()
        self.toml = list(SET)
        raw = self.raw_at(T0 + 900)
        self.o.read_state = lambda: dict(raw)
        self.s = {**gm.decide(settings, True, False, None, False, None, False, None,
                              raw['started_at'], False, 3), 'set': SET}  # fmt: skip
        for held, words in ((True, 'routing problem'), (False, 'demand for your models fell')):
            self.guardian.o.stall.evaluate = Mock(return_value={
                'step': 'escape', 'status': 'stalled', 'model': 'a', 'taken': ['probe'],
                'demandHeld': held, 'silenceSeconds': 900, 'reason': 'x'})  # fmt: skip
            text = self.guardian.unstick_set(T0 + 900, settings, live, raw, self.s)
            self.assertIn(words, text)
            self.assertEqual('routing problem' in text, held)

    def test_the_restart_workers_status_line_is_put_back_when_work_resumes(self):
        self.tick(T0 + 300)
        self.tick(T0 + 480)  # the plain restart
        self.runner.assert_called_once()
        self.assertIn('restarted Darkbloom with your 3 models', self.o.detail)
        self.assertEqual(self.guardian.set_said, self.o.detail)
        for at in (T0 + 560, T0 + 620, T0 + 680):  # work comes back
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', at, 'a', 60, 9, 0, 0),
            )
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        raw = self.raw_at(T0 + 900)
        self.o.read_state = lambda: dict(raw)
        self.guardian.keep_set(T0 + 900, settings_for(), live, raw, self.s, True)
        self.assertEqual(self.o.detail, self.s['reason'])

    def test_a_pair_is_recovered_the_same_way(self):
        self.tick(T0 + 300, models=['a', 'b'])
        self.tick(T0 + 480, models=['a', 'b'], raw=self.raw_at(T0 + 480, advertised=['a', 'b']))
        self.runner.assert_called_once()

    def test_a_set_is_stuck_only_when_no_member_got_work(self):
        # Catch 3: the ladder's evidence is about 'a', but 'b' served in the silence window.
        for at in (T0 + 120, T0 + 240, T0 + 360):
            self.h.db.execute(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'mac', at, 'b', 60, 4, 0, 0),
            )
        self.tick(T0 + 300)
        self.assertNotIn('stall-probe', self.kinds())
        self.tick(T0 + 480)
        self.runner.assert_not_called()
        self.assertNotIn('stall-restart', self.kinds())

    def test_a_member_serving_when_the_worker_looks_again_stops_the_restart(self):
        self.tick(T0 + 300)
        raw = self.raw_at(T0 + 480)
        self.o.read_state = lambda: dict(raw)
        # Work arrives for 'c' between the tick and the worker (the confirm inside the lock).
        self.h.db.execute(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            ('acct', 'mac', T0 + 470, 'c', 60, 3, 0, 0),
        )
        self.tick(T0 + 480)
        self.runner.assert_not_called()

    def test_evidence_about_a_model_outside_the_set_is_not_ours_to_act_on(self):
        self.tick(T0 + 300, models=['b', 'c'])
        self.tick(T0 + 480, models=['b', 'c'], raw=self.raw_at(T0 + 480, advertised=['b', 'c']))
        self.assertNotIn('stall-probe', self.kinds())
        self.runner.assert_not_called()

    def test_nothing_loaded_is_not_a_stall(self):
        self.tick(T0 + 300, raw=self.raw_at(T0 + 300, warm=()))
        self.assertNotIn('stall-probe', self.kinds())

    def test_a_changed_launch_list_is_not_restarted(self):
        self.tick(T0 + 300)
        self.toml = ['a', 'b']  # the list Darkbloom would start is no longer the set
        raw = self.raw_at(T0 + 480)
        self.o.read_state = lambda: dict(raw)
        self.s = {**gm.decide(settings_for(), True, False, None, False, None, False, None,
                              raw['started_at'], False, 3), 'set': SET}  # fmt: skip
        live = {'account': 'acct', 'device': 'mac', 'provider': {'online': True}}
        text = self.guardian.pilot_restart(T0 + 480, settings_for(), live, raw, self.s,
                                           {'step': 'restart', 'status': 'stalled', 'model': 'a',
                                            'silenceSeconds': 480, 'reason': 'x'})  # fmt: skip
        self.assertIn('doesn’t restart Darkbloom with your set here', text)
        self.runner.assert_not_called()

    def test_the_budget_is_respected(self):
        self.tick(T0 + 300)
        self.o.guardian_check = Mock(return_value='Waiting for the restart budget.')
        text = self.tick(T0 + 480)
        self.assertEqual(text, 'Waiting for the restart budget.')
        self.runner.assert_not_called()

    def test_no_step_within_two_minutes_of_a_mode_change(self):
        self.tick(T0 + 300)
        marked = settings_for(modeChangedAt=T0 + 400)
        self.tick(T0 + 480, settings=marked)
        self.runner.assert_not_called()
        self.assertTrue(self.stall.snapshot(T0 + 480).get('quiet'))
        self.tick(T0 + 530, settings=marked)
        self.runner.assert_called_once()

    def test_the_autopilot_ladder_is_quiet_after_a_mode_change_too(self):
        class Autopilot(ga.UnstickTests):
            def runTest(self):
                pass

        t = Autopilot()
        t.setUp()
        try:
            t.tick(ladder.T0 + 300, 'shadow')
            marked = {**ga.MANUAL, 'modeChangedAt': ladder.T0 + 400}
            t.tick(ladder.T0 + 480, 'shadow', settings=marked)
            t.runner.assert_not_called()  # within 120 s of the change
            t.tick(ladder.T0 + 530, 'shadow', settings=marked)
            t.runner.assert_called_once()
        finally:
            t.tearDown()


class ReloadSetTests(unittest.TestCase):
    """Darkbloom's idle unload left a Manual set with nothing loaded: one local request loads its
    first model again (no CLI, no --model), like Keep this Mac earning does for one model."""

    setUp = ga.UnstickTests.setUp
    tearDown = ga.UnstickTests.tearDown
    patch_toml = ga.UnstickTests.patch_toml
    control = ga.UnstickTests.control
    raw_at = SetRecoveryTests.raw_at
    chosen = False

    def reload(self, now, models=SET, toml=None, order=None, **changes):
        chosen = gm.manager.idle_unload_chosen
        gm.manager.idle_unload_chosen = lambda home, options: self.chosen
        self.addCleanup(setattr, gm.manager, 'idle_unload_chosen', chosen)
        raw = {**self.raw_at(now), 'warm_models': [], 'started_at': now - 3600, **changes}
        self.o.read_state = lambda: dict(raw)
        self.o.darkbloom_updating = lambda now: None
        settings = settings_for(models)
        if order:
            settings['manualSet']['models'] = list(order)  # the user's order (the set is sorted)
        self.toml = list(toml or models)
        s = {**gm.decide(settings, True, False, None, False, None, False, None, raw['started_at'],
                         False, len(models)), 'set': sorted(models)}  # fmt: skip
        live = {'account': 'acct', 'device': 'mac'}
        text = self.guardian.reload_set(now, settings, live, raw, s)
        if self.o.worker is not None:
            self.o.worker.join(5)
        return text

    def test_nothing_loaded_loads_the_first_model_again_locally(self):
        text = self.reload(T0)
        self.assertIn('Loading a again with one local request', text)
        self.local.assert_called_once()
        self.assertEqual(self.local.call_args.args[3], 'a')
        self.runner.assert_not_called()  # no CLI
        self.assertTrue(
            any('Loaded a again with a local request (your Manual set)' in e[2]
                for e in self.store.events)
        )  # fmt: skip

    def test_the_users_first_model_that_can_load_is_the_one(self):
        # The recorded set is sorted; the user's order is in settings['manualSet'].
        def target(**changes):
            self.guardian.reload_at = None
            self.local.reset_mock()
            self.reload(T0, order=['c', 'a', 'b'], **changes)
            return self.local.call_args.args[3] if self.local.called else None

        self.assertEqual(target(), 'c')  # not 'a', the alphabetical first
        failed = {'last_model_load_error': {'model': 'c', 'at': T0 - 3000}}
        self.assertEqual(target(**failed), 'a')  # 'c' failed to load this session

    def test_at_most_every_15_minutes(self):
        self.reload(T0)
        self.assertIsNone(self.reload(T0 + 600))
        self.assertEqual(self.local.call_count, 1)
        self.reload(T0 + gm.RELOAD_GAP_SECONDS)
        self.assertEqual(self.local.call_count, 2)

    def test_never_where_it_could_change_models_or_isn_t_wanted(self):
        cases = {
            'a model is loaded': {'warm_models': ['b']},
            'just started': {'started_at': T0 - 60},
            'loading': {'load_transition_active': True},
            'a request is running': {'inference_active': True},
            'not trusted': {'trust': {'status': 'verifying'}},
        }
        for name, changes in cases.items():
            with self.subTest(name):
                self.guardian.reload_at = None
                self.assertIsNone(self.reload(T0, **changes))
        self.guardian.reload_at = None
        self.chosen = True  # you chose "free when idle" in Darkbloom
        self.assertIsNone(self.reload(T0))
        self.chosen = False
        self.assertIsNone(self.reload(T0, toml=['a', 'b']))  # Darkbloom's list isn't the set
        self.local.assert_not_called()


class SetSimTests(unittest.TestCase):
    """Six hours of ticks (30 s apart) on a recorded set of three models: the ladder's evidence is
    about 'a' (silent while its demand holds); what the other models do decides the verdict."""

    setUp = ga.UnstickTests.setUp
    tearDown = ga.UnstickTests.tearDown
    patch_toml = ga.UnstickTests.patch_toml
    control = ga.UnstickTests.control
    scope_view = ga.UnstickTests.scope_view
    kinds = ga.UnstickTests.kinds
    raw_at = SetRecoveryTests.raw_at
    tick = SetRecoveryTests.tick

    def demand(self, hours=8):
        for row in ladder.network(end=T0 + hours * 3600)['a']:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_network VALUES(?,?,?,?,?,?)',
                (row['at'], 'a', row['active'], 0, row['warm'], 100),
            )

    def minute(self, now, model, jobs):
        at = (int(now) // 60) * 60 - 60
        self.h.db.execute('DELETE FROM opt_ready_minutes WHERE model=? AND at=?', (model, at))
        self.h.db.execute(
            'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
            ('acct', 'mac', at, model, 60, jobs, 0, 0),
        )

    def test_a_healthy_set_with_one_cold_member_is_never_touched(self):
        self.demand()
        for now in range(T0 + 120, T0 + 6 * 3600, 30):
            self.minute(now, 'b', 3)  # 'b' keeps serving; 'a' went silent at T0
            self.tick(now)
        self.runner.assert_not_called()
        self.assertEqual([k for k in self.kinds() if k in ('stall-probe', 'stall-restart')], [])

    def test_a_dead_set_is_probed_and_restarted_inside_the_ladders_limits(self):
        self.demand()
        session, restarts = T0 - 9000, []
        for now in range(T0 + 120, T0 + 6 * 3600, 30):
            raw = self.raw_at(now)
            raw['started_at'] = session
            before = self.runner.call_count
            self.tick(now, raw=raw)
            if self.runner.call_count > before:
                restarts.append(now)
                session = now  # a fresh session that gets no work either
        self.assertTrue(restarts)
        self.assertGreaterEqual(restarts[0], T0 + 480)  # not before the ladder's own timing
        self.assertLessEqual(len(restarts), 6)  # the ladder's daily cap, over 6 hours
        gaps = [b - a for a, b in zip(restarts, restarts[1:])]
        self.assertTrue(all(g >= 3600 for g in gaps), gaps)  # an hour apart
        argv = {tuple(c.args[0]) for c in self.runner.call_args_list}
        self.assertEqual(argv, {('/fake/darkbloom', 'restart')})  # never --model, never another model

    def test_a_later_real_stall_gets_its_own_probe_after_a_lull_that_ended(self):
        # Oct 9 soak: a lull got a probe and a hold; work resumed. The next stall is a new episode.
        self.demand()
        probes = []
        for now in range(T0 + 120, T0 + 3 * 3600, 30):
            # The recorder writes a ready minute every minute: with jobs while work resumes (20
            # minutes of steady work, the ladder's own baseline), none before and after.
            self.minute(now, 'a', 10 if T0 + 600 <= now < T0 + 1800 else 0)
            before = self.kinds().count('stall-probe')
            self.tick(now)
            if self.kinds().count('stall-probe') > before:
                probes.append(now)
        self.assertGreaterEqual(len(probes), 2, probes)  # the lull's, then the real stall's
        self.assertLess(probes[0], T0 + 600)
        self.assertGreater(probes[1], T0 + 1800)

    def test_a_set_that_cannot_load_does_not_loop(self):
        self.demand()
        refusing = Mock(return_value='Darkbloom refused a model that can’t fit this Mac’s memory.')
        self.o.guardian_check = refusing  # the budget's doesn't-fit hold
        for now in range(T0 + 120, T0 + 6 * 3600, 30):
            self.tick(now)
        self.runner.assert_not_called()
        self.assertEqual(self.o.state.get('pending'), None)


class FailedSetTests(unittest.TestCase):
    """A set start where none of the models became ready: if that left Darkbloom stopped or
    drained, one plain `darkbloom restart` (whatever list it kept), never --model."""

    setUp = tms.ManualSetTests.setUp
    tearDown = tms.ManualSetTests.tearDown
    write_plist = tms.ManualSetTests.write_plist
    provider_calls = tms.ManualSetTests.provider_calls
    verified = tms.ManualSetTests.verified
    stopped = tms.ManualSetTests.stopped
    admit = tms.ManualSetTests.admit
    run_worker = tms.ManualSetTests.run_worker
    set_ready = tms.ManualSetTests.set_ready
    run_cli = tms.ManualSetTests.run_cli
    set_payload = tms.ManualSetTests.set_payload
    run_set_worker = tms.ManualSetTests.run_set_worker
    started = tms.ManualSetTests.started

    def fail(self, leave_stopped):
        self.o.restart_service = Mock()  # Optimizer.restart_service: `darkbloom restart`, no --model

        def verify(models, previous_session, timeout=None):
            if leave_stopped:
                self.stopped()
            return False

        self.verify.side_effect = verify

    def restarts(self):
        return self.o.restart_service.call_args_list

    def test_a_failed_set_that_left_darkbloom_stopped_is_started_again_once(self):
        self.fail(True)
        self.admit(self.set_payload())
        result = self.run_set_worker()
        self.assertEqual(len(self.started()), 1)  # the set's own start, nothing else
        restarts = self.restarts()
        self.assertEqual(len(restarts), 1)
        self.assertEqual(restarts[0].args[0], 'manual.set-recover')  # restart_service: no --model
        detail = result['selectionResult']['detail']
        self.assertIn('none of these models became ready', detail)
        self.assertIn('It started Darkbloom again with the list it kept.', detail)
        self.assertEqual(result['selectionResult']['status'], 'failed')
        self.assertNotIn('manualSet', self.o.state)  # a set that never ran isn't recorded

    def test_the_restart_budget_can_refuse_it(self):
        self.fail(True)
        self.o.guardian_check = Mock(return_value='Waiting for the restart budget.')
        self.admit(self.set_payload())
        result = self.run_set_worker()
        self.assertEqual(self.restarts(), [])
        self.assertNotIn('started Darkbloom again', result['selectionResult']['detail'])
        who = [c.args[0] for c in self.o.guardian_check.call_args_list]
        self.assertIn('manual.set-recover', who)

    def test_keep_this_mac_earning_off_means_no_automatic_restart(self):
        self.fail(True)
        self.o.state['keepEarning'] = {'enabled': False, 'at': 1, 'source': 'mac'}
        self.admit(self.set_payload())
        result = self.run_set_worker()
        self.assertEqual(self.restarts(), [])
        self.assertNotIn('started Darkbloom again', result['selectionResult']['detail'])

    def test_a_darkbloom_that_runs_is_left_to_the_guardian(self):
        self.fail(False)
        self.admit(self.set_payload())
        result = self.run_set_worker()
        self.assertEqual(self.restarts(), [])
        self.assertNotIn('started Darkbloom again', result['selectionResult']['detail'])


class OwnedSetTests(unittest.TestCase):
    def guardian(self, toml, agent=None):
        o = SimpleNamespace(
            home='/tmp',
            h=SimpleNamespace(cache=lambda *a: None),
            read_agent=lambda: {'ProgramArguments': agent or []},
        )
        self.toml = toml
        original = gm.manager.toml_models
        gm.manager.toml_models = lambda home, options: list(self.toml) if self.toml is not None else None
        self.addCleanup(setattr, gm.manager, 'toml_models', original)
        return gm.Guardian(o)

    def raw(self, advertised):
        return {'advertised_models': list(advertised)}

    def test_a_recorded_set_that_darkbloom_still_runs_is_ours(self):
        g = self.guardian(['c', 'a', 'b'])
        self.assertEqual(g.owned_set(settings_for(), self.raw(['b', 'c', 'a']), []), SET)

    def test_the_launch_agents_model_picks_stand_in_for_a_missing_list(self):
        g = self.guardian(None, ['start', '--model', 'a', '--model', 'b', '--model', 'c'])
        self.assertEqual(g.owned_set(settings_for(), self.raw(SET), []), SET)

    def test_a_list_you_changed_in_darkbloom_is_not(self):
        g = self.guardian(['a', 'b'])
        self.assertIsNone(g.owned_set(settings_for(), self.raw(SET), []))
        g = self.guardian(SET)
        self.assertIsNone(g.owned_set(settings_for(), self.raw(['a', 'b']), []))
        self.assertIsNone(g.owned_set({'mode': 'observe'}, self.raw(SET), []))  # nothing recorded
        self.assertIsNone(g.owned_set(settings_for(['a']), self.raw(['a']), []))  # one model
        self.assertIsNone(g.owned_set(settings_for([str(i) for i in range(9)]), self.raw(SET), []))

    def test_every_download_is_not_a_set(self):
        g = self.guardian([])  # enabled_models = []: Darkbloom serves whatever is downloaded
        self.assertIsNone(g.owned_set(settings_for(), self.raw(SET), []))

    def test_the_keep_earning_card_says_it_keeps_a_set_running(self):
        g = self.guardian(SET)
        g.o.lock = threading.RLock()
        g.o.state = {'mode': 'observe'}
        g.o.manager = SimpleNamespace(dark_text=None)
        g.o.read_options = lambda: ('a', [], {})
        g.current = {'scope': 'manual', 'owner': 'you', 'keepWarm': False, 'set': SET,
                     'reason': gm.TEXT['set'] % 3}  # fmt: skip
        original = gm.rotation
        gm.rotation = lambda o, now: None
        self.addCleanup(setattr, gm, 'rotation', original)
        view = g.view(100)
        self.assertTrue(view['keepWarm'])
        self.assertIn('restarts Darkbloom with the same list', view['detail'])

    def test_the_words_promise_a_restart_with_the_same_list_and_no_command(self):
        text = gm.TEXT['set'] % 3
        self.assertIn('restarts Darkbloom with the same list', text)
        for word in ('darkbloom ', 'Terminal', '--model'):
            self.assertNotIn(word, text + gm.TEXT['set3'])


class ManualNoticeTests(unittest.TestCase):
    def test_manual_never_gets_the_managers_switch_notice(self):
        # guardian_fit.manager_switches is False unless the Manager is on: in Manual the
        # doesn't-fit notice goes out (BK Main's scope question, Oct 9).
        o = SimpleNamespace(
            lock=threading.RLock(),
            state={'mode': 'observe', 'demandPolicy': {}, 'manager': {}, 'models': SET},
        )
        self.assertFalse(guardian_fit.manager_switches(o, [{'model': 'a', 'downloaded': True}], 1))


if __name__ == '__main__':
    unittest.main()
