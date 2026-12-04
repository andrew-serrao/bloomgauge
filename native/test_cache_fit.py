"""B38: the one file-cache credit, and the switch that relies on it (never runs a real purge).

Sep 30 16:29 (M5 Pro 48 GB, home gemma): the spike lane armed qwen3.6-35b-a3b-vl-mtp-mxfp8
(34.26 GB free after the unload, 35.08 GB needed, 9.8 GB of file cache), the switch cleared the
cache, found it still short and held the model for an hour ("it doesn't fit in memory right
now"). The rules as built (cache_recovery; Guardian, Sep 30):
1. one credit, cache_recovery.file_cache_credit, for every fit check (Optimizer.purge_credit);
2. at most 80% of the measured file cache (file-backed pages);
3. only on a reading at most CREDIT_FRESH_SECONDS old (Guardian's bound: 60 s); after the
   purge, measured again on a reading taken after it finished; still short: no load at all;
4. Darkbloom's memory pressure after the load at most 0.75 when the credit is needed;
5. only while the purge permission is ready, and the purge goes through the budget's limit
   (at least 60 s apart, at most 6 an hour);
6. no credit while Darkbloom's own memory figures disagree with the estimate (G10).
"""

import copy
import importlib.util
import sys
import types
import unittest
from unittest.mock import Mock

import cache_recovery as cr
import manager
import optimizer
import test_optimizer as fixtures
import test_switch_failure_details as details
from cache_recovery import (
    credit_fits,
    file_cache_credit,
    needs_clearing,
    pressure_after,
)

NOW = 1790803794.0
Q36 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8'
# Sep 30 16:29, qwen3.6 on the 48 GB Mac: optimizer.memory_budget's terms.
TONIGHT = {'afterUnloadGB': 34.26, 'requiredGB': 35.08, 'reserveGB': 4.8}


class CreditTests(unittest.TestCase):
    def reading(self, cached=9.8, age=1):
        return {'cachedFilesGB': cached, 'at': NOW - age, 'memoryTotalGB': 48}

    def test_eighty_percent_of_the_measured_file_cache(self):
        self.assertEqual(cr.CREDIT_SHARE, 0.8)
        self.assertEqual(file_cache_credit(self.reading(), NOW, True), 7.84)
        self.assertEqual(file_cache_credit(self.reading(cached=5.3), NOW, True), 4.24)

    def test_only_while_automatic_cache_clearing_is_on(self):
        self.assertEqual(file_cache_credit(self.reading(), NOW, False), 0)
        self.assertEqual(file_cache_credit(self.reading(), NOW, lambda: False), 0)
        self.assertEqual(file_cache_credit(self.reading(), NOW, lambda: True), 7.84)

    def test_the_permission_is_asked_only_for_a_reading_that_qualifies(self):
        asked = Mock(return_value=True)
        self.assertEqual(file_cache_credit(self.reading(age=30), NOW, asked), 0)
        self.assertEqual(file_cache_credit(self.reading(cached=0), NOW, asked), 0)
        asked.assert_not_called()

    def test_never_on_a_stale_reading(self):
        # Guardian: at most 60 s old. The credit is stricter: CREDIT_FRESH_SECONDS (15 s).
        self.assertLessEqual(cr.CREDIT_FRESH_SECONDS, 60)
        self.assertEqual(file_cache_credit(self.reading(age=14), NOW, True), 7.84)
        for age in (15, 30, 61, 3600, -6):
            self.assertEqual(file_cache_credit(self.reading(age=age), NOW, True), 0, age)
        self.assertEqual(file_cache_credit({'cachedFilesGB': 9.8}, NOW, True), 0)  # no time

    def test_unreadable_readings_earn_nothing(self):
        for cached in (None, True, float('nan'), -1, 0, '9.8'):
            self.assertEqual(file_cache_credit(self.reading(cached=cached), NOW, True), 0, cached)
        self.assertEqual(file_cache_credit(None, NOW, True), 0)

    def test_tonight_fits_only_after_clearing_with_pressure_to_spare(self):
        credit = file_cache_credit(self.reading(), NOW, True)
        self.assertTrue(needs_clearing(TONIGHT, credit, 1))
        self.assertFalse(needs_clearing(TONIGHT, 0, 1))
        self.assertFalse(needs_clearing(TONIGHT, 1.0, 1))  # 1 GB can't cover 1.82
        # Without clearing Qwen 3.6 would sit at Darkbloom's 0.80 limit; with it, 0.64.
        self.assertAlmostEqual(pressure_after(TONIGHT, 48, Q36), 0.8025, places=3)
        self.assertAlmostEqual(pressure_after(TONIGHT, 48, Q36, credit), 0.6392, places=3)
        self.assertIs(credit_fits(TONIGHT, credit, 1, 48, Q36), True)

    def test_credit_fits_says_none_false_or_true(self):
        roomy = {**TONIGHT, 'afterUnloadGB': 40}
        self.assertIsNone(credit_fits(roomy, 7.84, 1, 48, Q36))  # fits without clearing
        self.assertIs(credit_fits(TONIGHT, 1.0, 1, 48, Q36), False)  # short even with it
        self.assertIs(credit_fits(TONIGHT, 0, 1, 48, Q36), False)
        self.assertIs(credit_fits(TONIGHT, 7.84, 1, None, Q36), False)  # pressure unknown

    def test_the_pressure_limit_holds_a_credit_that_would_just_cover_the_need(self):
        # 1.9 GB of credit covers the 36.08 GB (with the 1 GB headroom), but the load would
        # leave 36.16 - 24.78 = 11.38 GB: pressure 0.763 > 0.75.
        credit = 1.9
        self.assertTrue(needs_clearing(TONIGHT, credit, 1))
        self.assertGreater(pressure_after(TONIGHT, 48, Q36, credit), cr.PRESSURE_TARGET)
        self.assertIs(credit_fits(TONIGHT, credit, 1, 48, Q36), False)

    def test_pressure_counts_weights_and_kv_not_the_activation_reserve(self):
        gpt = {'afterUnloadGB': 30, 'requiredGB': 12.1 + 4.8 + 3.5 + 1, 'reserveGB': 4.8}
        # 30 - (12.1 + 1) = 16.9 free after the load on 48 GB.
        self.assertAlmostEqual(pressure_after(gpt, 48, 'gpt-oss-20b'), 1 - 16.9 / 48)
        self.assertIsNone(pressure_after({'afterUnloadGB': 30}, 48, 'x'))
        self.assertIsNone(pressure_after(TONIGHT, 0, Q36))


class ManagerTextTests(unittest.TestCase):
    RULES = {'memoryHeadroomGB': 1}

    def row(self, **budget):
        return {'available': True, 'loadBudget': {**TONIGHT, **budget}}

    def test_admission_counts_the_credit_the_decision_left_in(self):
        self.assertIsNone(manager.admission(self.row(reclaimableGB=7.84), self.RULES))
        self.assertIn('waiting for enough free memory', manager.admission(self.row(), self.RULES))

    def test_a_move_that_needs_clearing_says_so(self):
        row = self.row(reclaimableGB=7.84, fitsAfterClearing=True)
        self.assertEqual(
            manager.clearing_note(row, self.RULES),
            ' It fits after clearing macOS’s file cache, which BloomGauge does first.',
        )
        roomy = {'loadBudget': {**TONIGHT, 'afterUnloadGB': 40, 'reclaimableGB': 7.84}}
        self.assertEqual(manager.clearing_note(roomy, self.RULES), '')

    def test_why_the_credit_isnt_counted_is_plain(self):
        held = self.row(reclaimableGB=0, cacheShortfallAt=NOW, cacheShortfallUntil=NOW + 3600)
        text = manager.admission(held, self.RULES)
        self.assertTrue(text.startswith('clearing macOS’s file cache at '), text)
        self.assertIn('didn’t free enough memory for it (next try after ', text)
        pressure = manager.admission(self.row(reclaimableGB=0, cacheCreditWithheld='pressure'), self.RULES)
        self.assertIn('memory pressure would then be too high', pressure)
        disputed = manager.admission(self.row(reclaimableGB=0, cacheCreditWithheld='disputed'), self.RULES)
        self.assertIn('Darkbloom’s memory figures don’t agree', disputed)


class SwitchTests(unittest.TestCase):
    """The switch of a demand move to 'b' (12 GB of weights: 23.3 GB needed, 24.3 with the 1 GB
    headroom) with 10 GB available + 10 GB resident = 20 GB after the unload: it fits only with
    the credit of 8 GB of file cache (6.4 GB; pressure after 0.72)."""

    tearDown = fixtures.ControllerTests.tearDown
    start_target = details.SwitchFailureDetailsTests.start_target
    switch = details.SwitchFailureDetailsTests.switch
    events = details.SwitchFailureDetailsTests.events

    def setUp(self):
        details.SwitchFailureDetailsTests.setUp(self)
        self.order = []
        self.o.command.side_effect = lambda *args: (
            self.order.append('start'),
            self.start_target(*args),
        )
        self.o.verify_started = Mock(return_value=True)
        self.o.stop = Mock(**{'wait.return_value': False, 'is_set.return_value': False})
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.o.state.update(mode='demand', pending={'kind': 'demand', 'model': 'b'})
        self.o.live['hardware'].update(memoryAvailableGB=10, cachedFilesGB=8, at=self.now)
        self.purge.side_effect = self.cleared(available=10)

    def cleared(self, available, cached=0, at=1):
        def purge(runner):
            self.order.append('purge')
            self.o.live['hardware'].update(
                memoryAvailableGB=available, cachedFilesGB=cached, at=self.now + at
            )

        return purge

    def deferred(self):
        return [e['detail'] for e in self.events() if e['kind'] == 'switch-deferred']

    def test_the_credit_needs_clearing_before_this_switch(self):
        budget = self.o.selection_budget('b', self.o.live, self.raw)
        self.assertEqual((budget['afterUnloadGB'], round(budget['requiredGB'], 2)), (20, 23.3))
        self.assertEqual(self.o.purge_credit('b', self.o.live, self.now), 6.4)
        clearing = self.o.clearing_needed('b', self.raw, self.now)
        self.assertEqual((clearing['credit'], clearing['headroom']), (6.4, 1))
        self.assertIs(credit_fits(budget, 6.4, 1, 48, 'b'), True)

    def test_still_short_after_clearing_no_load_the_hour_hold_and_why(self):
        self.switch()
        self.assertEqual(self.order, ['purge'])
        self.o.command.assert_not_called()
        self.assertEqual(
            self.o.state['purgeShortfall'],
            {'model': 'b', 'at': self.now, 'kind': 'switch', 'count': 1},
        )
        self.assertEqual(
            self.deferred(),
            [
                'b doesn’t fit in memory: 20.0 GB free after the unload, 24.3 GB needed, even '
                'after clearing macOS’s file cache. Keeping the current model.'
            ],
        )
        self.assertEqual(self.o.purge_credit('b', self.o.live, self.now + 60), 0)

    def test_short_of_the_headroom_after_clearing_is_short(self):
        self.purge.side_effect = self.cleared(available=13.8)  # 23.8: fits 23.3, not 24.3
        self.switch()
        self.o.command.assert_not_called()
        self.assertIn('24.3 GB needed, even after clearing', self.deferred()[0])

    def test_rule_4_pressure_above_075_after_clearing_holds_it(self):
        # 24.5 GB after the unload fits 24.3, but leaves 24.5 - 13 = 11.5 GB: pressure 0.76.
        self.purge.side_effect = self.cleared(available=14.5)
        self.switch()
        self.assertEqual(self.order, ['purge'])
        self.o.command.assert_not_called()
        self.assertEqual(
            self.deferred(),
            [
                'Even after clearing macOS’s file cache, b would bring memory pressure to 0.76 '
                '(Darkbloom pays the base reward only under 0.80). Keeping the current model.'
            ],
        )
        self.assertEqual(self.o.state['purgeShortfall']['model'], 'b')

    def test_rule_3_a_reading_taken_while_the_purge_ran_is_not_the_new_measure(self):
        def slow_purge(runner):
            self.order.append('purge')
            # Sampled 1 s into a 3-s purge: after it started, before it finished.
            self.o.live['hardware'].update(memoryAvailableGB=30, cachedFilesGB=4, at=self.now + 1)
            self.now += 3

        self.purge.side_effect = slow_purge
        self.switch()
        self.assertEqual(self.order, ['purge'])
        self.o.command.assert_not_called()
        self.assertNotIn('purgeShortfall', self.o.state)  # nothing measured: no hour's hold
        self.assertEqual(
            self.deferred(),
            [
                'b fits only after clearing macOS’s file cache, and no memory reading arrived '
                'after clearing it; keeping the current model.'
            ],
        )

    def test_rule_3_no_fresh_reading_after_clearing_no_load(self):
        self.purge.side_effect = lambda runner: self.order.append('purge')
        self.switch()
        self.o.command.assert_not_called()
        self.assertNotIn('purgeShortfall', self.o.state)
        self.assertIn('no memory reading arrived after clearing it', self.deferred()[0])

    def test_rule_3_a_stale_cache_reading_counts_nothing(self):
        self.o.live['hardware']['at'] = self.now - 61
        self.assertEqual(self.o.purge_credit('b', self.o.live, self.now), 0)
        self.assertIsNone(self.o.clearing_needed('b', self.raw, self.now))

    def test_rule_5_off_no_credit_no_purge_no_hold(self):
        self.o.manual_selection.permission_status.return_value = {'status': 'required'}
        self.assertEqual(self.o.purge_credit('b', self.o.live, self.now), 0)
        self.switch()
        self.assertEqual(self.order, [])
        self.o.command.assert_not_called()
        # Before B38 a demand switch short of memory held the model for an hour even when no
        # cleanup had run.
        self.assertNotIn('purgeShortfall', self.o.state)

    def budget(self):
        if importlib.util.find_spec('guardian_budget') is None:
            self.skipTest('guardian_budget is not in this copy (public tree)')
        import guardian_budget

        budget = guardian_budget.RestartBudget(self.h, self.o, home=self.tmp.name, rng=lambda: 1.0)
        self.o.guardian_budget = budget
        return budget

    def test_rule_5_the_purge_limit_one_a_minute_holds_it_without_a_hold(self):
        budget = self.budget()
        self.assertIsNone(budget.purge('optimizer.cache-recovery', now=self.now - 30))
        self.switch()
        self.assertEqual(self.order, [])
        self.o.command.assert_not_called()
        self.assertNotIn('purgeShortfall', self.o.state)
        self.assertEqual(
            self.deferred(),
            [
                'b fits only after clearing macOS’s file cache, and macOS file cache was cleared '
                'less than a minute ago; not again yet; keeping the current model.'
            ],
        )

    def test_rule_5_the_purge_limit_six_an_hour_holds_it(self):
        budget = self.budget()
        for minutes in (55, 45, 35, 25, 15, 5):
            self.assertIsNone(budget.purge('x', now=self.now - minutes * 60))
        self.switch()
        self.assertEqual(self.order, [])
        self.assertIn('cleared 6 times in the last hour', self.deferred()[0])

    def test_rule_5_within_the_limit_the_purge_is_counted(self):
        budget = self.budget()
        self.switch()  # still short afterwards: this only checks that the purge was counted
        self.assertEqual(self.order, ['purge'])
        self.assertEqual([p['who'] for p in budget.state['purges']], ['optimizer.switch-purge'])

    def test_rule_6_g10_disagreeing_holds_it_before_any_purge(self):
        fit = types.ModuleType('guardian_fit')
        fit.darkbloom_figures = Mock(return_value={'headroomGB': 6.5})
        fit.memory_terms = Mock(return_value={'disputed': True})
        fit.load_error = Mock(return_value=None)
        fit.refused_need = Mock(return_value=None)
        fit.headroom_agrees = Mock(return_value=True)
        self.addCleanup(sys.modules.pop, 'guardian_fit', None)
        sys.modules['guardian_fit'] = fit
        self.switch()
        self.assertEqual(self.order, [])
        self.assertNotIn('purgeShortfall', self.o.state)
        self.assertIn('Darkbloom’s memory figures don’t agree', self.deferred()[0])
        i = fit.memory_terms.call_args.args[0]
        self.assertEqual((i['reserve'], sorted(i['rows'])), (4, ['a', 'b']))
        # Agreeing figures let it go on to the purge.
        fit.memory_terms.return_value = {'disputed': False}
        self.assertIsNotNone(self.o.clearing_needed('b', self.raw, self.now))
        fit.headroom_agrees.return_value = False  # Darkbloom's load headroom disagrees
        self.assertTrue(self.o.memory_disputed(self.raw, self.o.live, [], self.now))
        fit.memory_terms.side_effect = KeyError('changed')  # a broken G10 withholds the credit
        self.assertTrue(self.o.memory_disputed(self.raw, self.o.live, [], self.now))

    def test_without_guardian_fit_nothing_is_disputed(self):
        sys.modules.pop('guardian_fit', None)
        self.addCleanup(sys.modules.pop, 'guardian_fit', None)
        sys.modules['guardian_fit'] = None  # import raises ImportError, as in the public build
        self.assertFalse(self.o.memory_disputed(self.raw, self.o.live, [], self.now))

    def test_a_move_that_fits_without_the_credit_still_switches_without_a_cleanup(self):
        self.o.live['hardware'].update(memoryAvailableGB=20)  # 30 GB after the unload
        self.o.manual_selection.permission_status.return_value = {'status': 'required'}
        self.assertIsNone(self.o.clearing_needed('b', self.raw, self.now))


class DecisionTests(unittest.TestCase):
    """Optimizer.demand_decision leaves one credit per row for every manager check."""

    tearDown = fixtures.ControllerTests.tearDown

    def setUp(self):
        fixtures.ControllerTests.setUp(self)
        self.o.manual_selection.permission_status = Mock(return_value={'status': 'ready'})
        self.o.live['hardware'].update(memoryAvailableGB=10, cachedFilesGB=8, at=self.now)
        self.o.state.update(mode='demand')
        self.rows = {}

        def evaluate(account, device, rows, *args, **kwargs):
            self.rows = {r['id']: r for r in rows}
            raise StopDecision

        self.o.demand_auto.evaluate = Mock(side_effect=evaluate)

    def budget(self, **hardware):
        self.o.live['hardware'].update(hardware)
        try:
            self.o.demand_decision(self.now)
        except StopDecision:
            pass
        return self.rows['b']['loadBudget']

    def test_fits_after_clearing(self):
        b = self.budget()
        self.assertEqual((b['reclaimableGB'], b.get('fitsAfterClearing')), (6.4, True))
        self.assertIsNone(manager.admission(self.rows['b'], {'memoryHeadroomGB': 1}))
        self.assertNotIn('reclaimableGB', self.rows['a']['loadBudget'])  # the current model

    def test_withheld_when_pressure_after_the_load_would_pass_075(self):
        b = self.budget(cachedFilesGB=5.5)  # 4.4 GB covers 24.3 (24.4), pressure 0.75+
        self.assertEqual((b['reclaimableGB'], b['cacheCreditWithheld']), (0, 'pressure'))
        self.assertNotIn('cleanupCouldFreeGB', b)  # not a permission problem
        text = manager.admission(self.rows['b'], {'memoryHeadroomGB': 1})
        self.assertIn('memory pressure would then be too high', text)

    def test_off_says_what_turning_it_on_could_free(self):
        self.o.manual_selection.permission_status.return_value = {'status': 'required'}
        b = self.budget()
        self.assertEqual((b['reclaimableGB'], b['cleanupCouldFreeGB']), (0, 6.4))

    def test_after_a_cleanup_that_didnt_free_enough_the_hold_is_named(self):
        self.o.state['purgeShortfall'] = {'model': 'b', 'at': self.now - 60}
        b = self.budget()
        self.assertEqual(b['reclaimableGB'], 0)
        self.assertEqual(
            (b['cacheShortfallAt'], b['cacheShortfallUntil']), (self.now - 60, self.now + 3540)
        )  # a repair's (reload, restore) record: the hour, as before
        # A switch's first short cleanup holds 10 minutes; a second in a row, the hour
        # (Andrew, Oct 4; BK Guardian's no-loop bar).
        self.o.state['purgeShortfall'] = {'model': 'b', 'at': self.now - 60, 'kind': 'switch', 'count': 1}
        b = self.budget()
        self.assertEqual(b['cacheShortfallUntil'], self.now + 540)
        again = optimizer.shortfall_record(self.o.state['purgeShortfall'], 'b', self.now + 600)
        self.assertEqual((again['count'], optimizer.shortfall_hold(again)), (2, 3600))
        later = optimizer.shortfall_record(again, 'b', self.now + 600 + 3600 + 601)
        self.assertEqual((later['count'], optimizer.shortfall_hold(later)), (1, 600))
        other = optimizer.shortfall_record(again, 'c', self.now + 700)
        self.assertEqual(other['count'], 1)


class StopDecision(Exception):
    pass


MINUTE = 60
PURGE = ['/usr/bin/sudo', '-n', '/usr/sbin/purge']


class Sep30JourneyTests(unittest.TestCase):
    """Tonight on a simulated M5 Pro 48 GB (fake_darkbloom), manager on, home gemma: the Manager
    proposes Qwen 3.6 (23.78 GB of weights: 35.08 GB needed) once it is busy while the Mac has
    34.26 GB after the unload and 9.8 GB of file cache. The fake's cache is all active (a purge
    frees all of it) unless memory is hidden from BloomGauge (`hidden_cache_gb`)."""

    def tonight(self, purge=True):
        from unittest import mock

        import fake_darkbloom as fd
        from history import History
        from optimizer_store import OptimizerStore

        patch = mock.patch.dict(fd.MODELS, {Q36: fd.Model(Q36, 23.78, 36, 45)})
        patch.start()
        self.addCleanup(patch.stop)
        kept = mock.patch.object(optimizer, 'SWITCHING_OFF_ONCE', False)  # switching kept on
        kept.start()
        self.addCleanup(kept.stop)
        G = fd.GEMMA
        mac = fd.user_mac(
            models=[G],
            preload=[G],
            traffic_seconds=60,
            downloaded=(G, fd.GPT, Q36),
            purge=purge,
        )
        self.addCleanup(mac.stop)
        mac.darkbloom.owner_api_key = 'owner-api-key'  # the fake's self-route API
        mac.restart_budget = True
        mac.base_used_gb = 3.94  # 48 - 3.94 - 9.8 = 34.26 GB after gemma's unload
        mac.darkbloom.file_cache_gb = 9.8
        usual = {G: (30, 150), Q36: (10, 60), fd.GPT: (20, 80)}
        now = mac.clock.now
        h = History(mac.home / 'history.sqlite3')
        OptimizerStore(h)
        with h.lock:
            for day in range(1, 8):
                base = int(now - day * 86400)
                h.db.executemany(
                    'INSERT OR IGNORE INTO opt_network VALUES(?,?,?,?,?,?)',
                    [
                        (at, model, a, 0, w, w)
                        for at in range(base - 3 * 3600, base + 5 * 3600, 30)
                        for model, (a, w) in usual.items()
                    ],
                )
            h.db.commit()
        h.close()
        mac.network.demand = dict(usual)

        def gather(*args, **kwargs):
            """What Recommended reads (recommend.gather), stood in for: Qwen 3.6 pays far more once
            it is busy (80 active on 60 warm), so this journey tests the move and its cache
            clearing, not the estimates (test_recommend). Since 1.66 the Manager's move is
            Recommended's (it was an evidence-lane excursion)."""
            active, _ = mac.network.demand.get(Q36, (0, 1))
            busy = active >= 80
            return {
                G: {'usdPerHour': 0.05, 'tier': 'own', 'switchable': True},
                Q36: {'usdPerHour': 0.5 if busy else 0.01, 'tier': 'own', 'switchable': True},
            }

        rule = mock.patch('recommend.gather', side_effect=gather)
        rule.start()
        self.addCleanup(rule.stop)
        mac.launch()
        mac.run(120)
        self.assertIsNone(mac.ui_on())
        self.assertTrue(mac.run(20 * MINUTE, until=mac.holding), mac.app.detail)
        mac.run(30 * MINUTE)
        self.assertEqual(mac.raw()['advertised_models'], [G])
        b = self.budget(mac)
        self.assertEqual((round(b['afterUnloadGB'], 2), round(b['requiredGB'], 2)), (34.26, 35.08))
        self.mac, self.G = mac, G
        return mac

    def budget(self, mac):
        with mac.app.lock:
            live, raw = copy.deepcopy(mac.app.live), copy.deepcopy(mac.app.raw)
        return mac.app.selection_budget(Q36, live, raw)

    def statuses(self, text):
        return [s[2] for _, kind, s in self.mac.log if kind == 'status' and text in (s[2] or '')]

    def commands(self, since):
        return [
            'purge' if argv == PURGE else 'start ' + argv[argv.index('--model') + 1]
            for at, argv in self.mac.darkbloom.commands
            if at >= since
            and (argv == PURGE or argv[1:2] in (['start'], ['switch']) and '--model' in argv)
        ]  # a move is `darkbloom switch` on a provider that can (1.64); the label stays 'start'

    def test_the_trip_clears_the_cache_first_and_goes_ahead(self):
        # Replays a `start`, as the journey did (a live switch, 1.64, takes the same path).
        saved, optimizer.LIVE_SWITCH = optimizer.LIVE_SWITCH, False
        self.addCleanup(setattr, optimizer, 'LIVE_SWITCH', saved)
        mac = self.tonight()
        spike_at = mac.clock.now
        mac.network.demand[Q36] = (80, 60)
        on = lambda: mac.raw().get('advertised_models') == [Q36] and mac.holding()
        self.assertTrue(mac.run(45 * MINUTE, until=on), mac.app.detail)
        self.assertEqual(mac.app.state['manager']['recommended']['target']['model'], Q36)
        # It said why it could go: the credit, not free memory.
        confirming = self.statuses('It fits after clearing macOS’s file cache')
        self.assertTrue(confirming, [s for _, k, s in mac.log if k == 'status'][-5:])
        self.assertIn(manager.display_names(Q36, [Q36]), confirming[0])
        # Cleared before the load, then loaded: once.
        self.assertEqual(self.commands(spike_at), ['purge', 'start ' + Q36])
        self.assertEqual(mac.app.state['switchPurge']['status'], 'cleared')
        self.assertNotIn('purgeShortfall', mac.app.state)
        self.assertEqual(mac.darkbloom.refusals, [])
        self.assertEqual(mac.errors, [])

    def test_when_clearing_frees_too_little_it_holds_and_says_so(self):
        """What happened at 16:29:55: the cleanup ran, but most of the cache was inactive pages
        (already counted as free), so the re-measure was still short. No load is tried; the
        switch is deferred with the reason, and the hold lasts 10 minutes (it held for an hour)."""
        mac = self.tonight()
        stays = []

        def purge_gains_little(argv):
            if argv == PURGE and not stays:
                stays.append(9.0)
                mac.base_used_gb += 9.0  # of the 9.8 GB only 0.8 GB comes free

        mac.darkbloom.on_command = purge_gains_little
        spike_at = mac.clock.now
        mac.network.demand[Q36] = (80, 60)
        held = lambda: 'purgeShortfall' in mac.app.state
        self.assertTrue(mac.run(45 * MINUTE, until=held), mac.app.detail)
        deferred = [e[3] for e in mac.events(('switch-deferred',)) if e[0] >= spike_at]
        self.assertEqual(len(deferred), 1)
        self.assertIn('even after clearing macOS’s file cache', deferred[0])
        mac.run(5 * MINUTE)
        self.assertEqual(self.commands(spike_at), ['purge'])  # no load was tried
        self.assertEqual(mac.darkbloom.refusals, [])
        self.assertEqual(mac.raw()['advertised_models'], [self.G])
        # The hold itself (its words are ManagerTextTests' test_why_the_credit_isnt_counted_is_plain).
        self.assertEqual(mac.app.state['purgeShortfall']['model'], Q36)
        self.assertEqual(mac.errors, [])
        # The hold is 10 minutes, not an hour (Andrew, Oct 4): then the cleanup counts again.
        self.assertEqual(optimizer.PURGE_SHORTFALL_HOLD, 600)

    def test_with_cache_cleanup_off_it_still_doesnt_fit(self):
        mac = self.tonight(purge=False)
        spike_at = mac.clock.now
        mac.network.demand[Q36] = (80, 60)
        mac.run(45 * MINUTE)
        self.assertEqual(mac.raw()['advertised_models'], [self.G])
        self.assertNotEqual(mac.app.state.get('expectedModel'), Q36)  # admission said no
        self.assertEqual(self.commands(spike_at), [])
        self.assertEqual(mac.errors, [])

    def test_refused_after_clearing_goes_back_to_gemma(self):
        mac = self.tonight()
        # 12 GB BloomGauge counts as free but Darkbloom's load gate doesn't, and a purge can't
        # free (Sep 29-30 night): Darkbloom refuses Qwen 3.6 even after the cleanup.
        mac.darkbloom.hidden_purgeable = False
        mac.darkbloom.hidden_cache_gb = 12
        spike_at = mac.clock.now
        mac.network.demand[Q36] = (80, 60)
        left = lambda: any(argv[1:2] in (['start'], ['switch']) and Q36 in argv for _, argv in mac.darkbloom.commands)
        self.assertTrue(mac.run(45 * MINUTE, until=left), mac.app.detail)
        home = lambda: mac.raw().get('advertised_models') == [self.G] and mac.holding()
        self.assertTrue(mac.run(30 * MINUTE, until=home), mac.app.detail)
        self.assertTrue(any(model == Q36 for _, model, _ in mac.darkbloom.refusals))
        self.assertEqual(self.commands(spike_at)[:2], ['purge', 'start ' + Q36])
        self.assertEqual(self.commands(spike_at)[-1], 'start ' + self.G)
        self.assertIn(Q36, mac.app.state['manager'].get('blocked') or {})
        self.assertEqual(mac.errors, [])


if __name__ == '__main__':
    unittest.main()
