"""Guardian G4: the restart budget, its never-act gates, quarantine and settlement timing."""

import pathlib
import tempfile
import threading
import unittest
from datetime import datetime, timezone

import guardian_budget as gb
from history import History

NOW = 1790690400.0  # a 5-minute UTC boundary (NOW % 300 == 0), Sep 29 2026
ACCOUNT, DEVICE = 'acct', 'mac'


def serving(now=NOW, started=NOW - 3600, **changes):
    """daemon-state.json of a healthy, authorized, warm provider."""
    raw = {
        'written_at': now - 2,
        'started_at': started,
        'version': '0.9.11',
        'warm_models': ['gemma'],
        'advertised_models': ['gemma'],
        'lifecycle': {'outcome': 'serving', 'remaining': 0},
        'model_switch': {'outcome': 'serving', 'remaining': 0},
        'trust': {
            'status': 'online',
            'trust_level': 'hardware',
            'authorization': {'path': 'legacy', 'reason': 'legacy_verification_active'},
        },
    }
    raw.update(changes)
    return raw


def watchdog_line(at, text):
    """A line of ~/.darkbloom/watchdog.log as Darkbloom's watchdog writes it (UTC)."""
    stamp = datetime.fromtimestamp(at, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    return '[%s] watchdog: %s\n' % (stamp, text)


class Store:
    def __init__(self):
        self.events = []

    def event(self, account, device, at, kind, model, detail, *extra):
        self.events.append((account, device, at, kind, model, detail))


class FakeOptimizer:
    def __init__(self, home, raw=None, mode='demand'):
        self.lock = threading.RLock()
        self.raw = raw if raw is not None else serving()
        self.state = {'mode': mode, 'account': ACCOUNT, 'device': DEVICE, 'expectedModel': 'gemma'}
        self.network_health = None
        self.home = pathlib.Path(home)
        self.store = Store()


class Outage:
    def __init__(self, scope='network', key=None, until=float('inf')):
        self.value = {'since': NOW - 600, 'scope': scope, 'key': key, 'dropPct': 60, 'detail': ''}
        self.until = until
        self.asked = []

    def outage(self, now=None, model=None):
        self.asked.append(model)
        if now >= self.until:
            return None
        if self.value['scope'] == 'model' and model != self.value['key']:
            return None
        return dict(self.value)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.o = FakeOptimizer(self.tmp.name)
        self.budget = self.new_budget()

    def new_budget(self, rng=lambda: 1.0):
        b = gb.RestartBudget(self.h, self.o, rng=rng)
        b.paid_work = lambda start, end, account: None
        b.awake = lambda start, end: True
        b.health = lambda at, account: None
        return b

    def admit(self, kind='recovery', at=NOW, who='manager.watchdog', **kw):
        return self.budget.admit(who, kind, why='test', target='gemma', now=at, **kw)


class SettlementTimingTests(unittest.TestCase):
    def test_offset_is_the_median_phase_of_the_newest_rows(self):
        # Sep 28 regime: the ticker at 172.1 s, rows landing 0-20 s after it.
        rows = [NOW - 900 + 172.1, NOW - 600 + 178.1, NOW - 300 + 190.6]
        self.assertEqual(gb.settlement_offset(rows), 178.1)
        # One slow run (+52 s) does not move it.
        self.assertEqual(gb.settlement_offset([NOW - 600 + 172.1, NOW - 300 + 224.5, NOW + 172.3]), 172.3)

    def test_a_coordinator_restart_moves_it_within_two_rows(self):
        old = [NOW - 1200 + 106.6, NOW - 900 + 106.6]
        new = [NOW - 600 + 225.1, NOW - 300 + 225.9]
        self.assertEqual(gb.settlement_offset(old + new[:1]), 106.6)
        self.assertEqual(gb.settlement_offset(old + new), 225.1)

    def test_offsets_near_the_boundary_wrap(self):
        rows = [NOW - 600 + 295.0, NOW - 300 + 299.0, NOW + 3.0]
        self.assertEqual(gb.settlement_offset(rows), 299.0)

    def test_too_few_or_disagreeing_rows_give_no_offset(self):
        self.assertIsNone(gb.settlement_offset([NOW + 100]))
        self.assertIsNone(gb.settlement_offset([]))
        self.assertIsNone(gb.settlement_offset([NOW - 600 + 10, NOW - 300 + 110, NOW + 210]))

    def test_the_quiet_window_opens_twenty_seconds_after_the_check(self):
        # Check at 106.6 s: a window from 126.6 s, 45 s long (a 100 s restart still ends before
        # the epoch boundary at 300 s).
        self.assertEqual(gb.next_quiet_instant(NOW + 126.6, 106.6), NOW + 126.6)
        self.assertEqual(gb.next_quiet_instant(NOW + 171.0, 106.6), NOW + 171.0)
        self.assertAlmostEqual(gb.next_quiet_instant(NOW + 172.0, 106.6), NOW + 426.6)
        self.assertAlmostEqual(gb.next_quiet_instant(NOW + 100.0, 106.6), NOW + 126.6)
        self.assertAlmostEqual(gb.next_quiet_instant(NOW + 110.0, 106.6), NOW + 126.6)

    def test_a_late_check_leaves_a_short_window_so_the_outage_straddles_least(self):
        # Check at 225 s: 245 + 100 s of restart crosses the boundary anyway, so the window is the
        # 20-second minimum (a 15-second control tick always lands in it).
        self.assertEqual(gb.next_quiet_instant(NOW + 265.0, 225.0), NOW + 265.0)
        self.assertAlmostEqual(gb.next_quiet_instant(NOW + 266.0, 225.0), NOW + 545.0)
        # Past the boundary: check at 290 s, window from 10 s into the next epoch.
        self.assertAlmostEqual(gb.next_quiet_instant(NOW + 200.0, 290.0), NOW + 310.0)

    def test_no_offset_means_now(self):
        self.assertEqual(gb.next_quiet_instant(NOW + 7, None), NOW + 7)

    def test_the_fallback_reads_base_reward_rows_from_the_credits_table(self):
        h = History(':memory:')
        self.addCleanup(h.close)
        rows = [NOW - 900 + 145.6, NOW - 600 + 150.8, NOW - 300 + 145.6]
        with h.lock:
            for i, at in enumerate(rows):
                h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)', (ACCOUNT, i, at, 'base_reward', 1852, 0))
            h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)', (ACCOUNT, 9, NOW - 60, 'gemma', 900, 180))
            h.db.commit()
        self.assertEqual(gb.settlement_offset_from_credits(h, ACCOUNT, NOW), 145.6)
        self.assertIsNone(gb.settlement_offset_from_credits(h, 'other', NOW))
        # Rows older than 30 minutes are another regime's, or a Mac that stopped earning.
        self.assertIsNone(gb.settlement_offset_from_credits(h, ACCOUNT, NOW + 3600))


class GateTests(unittest.TestCase):
    def test_manual_actions_pass_every_gate(self):
        self.assertIsNone(gb.gate('manual', serving(), NOW, service_disabled=True, outage={'since': NOW}))

    def test_a_stopped_provider_with_a_disabled_launch_agent_is_the_users_stop(self):
        stopped = serving(written_at=NOW - 600)
        code, reason = gb.gate('recovery', stopped, NOW, service_disabled=True)
        self.assertEqual(code, 'user-stopped')
        self.assertIn('its Pause or a stop', reason)
        # A drain also disables the agent, but the provider still runs: BloomGauge's own failure.
        drained = serving(lifecycle={'outcome': 'drained', 'remaining': 0}, warm_models=[])
        self.assertIsNone(gb.gate('recovery', drained, NOW, service_disabled=True))
        self.assertIsNone(gb.gate('recovery', stopped, NOW, service_disabled=False))

    def test_automatic_switching_off_holds_voluntary_moves_only(self):
        self.assertEqual(gb.gate('voluntary', serving(), NOW, app_paused=True)[0], 'app-paused')
        self.assertIsNone(gb.gate('recovery', serving(), NOW, app_paused=True))

    def test_a_darkbloom_outage_holds_everything(self):
        outage = {'since': NOW - 600, 'scope': 'network', 'key': None, 'dropPct': 55}
        for kind in ('voluntary', 'recovery'):
            code, reason = gb.gate(kind, serving(), NOW, outage=outage)
            self.assertEqual(code, 'outage')
            self.assertIn('55% of Macs', reason)

    def test_draining_holds_everything(self):
        for field in ('lifecycle', 'model_switch'):
            raw = serving(**{field: {'outcome': 'draining', 'remaining': 2}})
            self.assertEqual(gb.gate('recovery', raw, NOW)[0], 'draining')
        # A provider that stopped mid-drain (its relaunch failed) left that state behind: repair it.
        dead = serving(written_at=NOW - 120, lifecycle={'outcome': 'draining', 'remaining': 0})
        self.assertIsNone(gb.gate('recovery', dead, NOW))

    def test_a_new_session_being_verified_is_left_alone_for_one_challenge_window(self):
        pending = {'status': 'online', 'trust_level': 'self_signed',
                   'authorization': {'path': 'none', 'reason': 'app_attest_qualification_required'}}  # fmt: skip
        young = serving(started=NOW - 300, trust=pending)
        code, reason = gb.gate('recovery', young, NOW)
        self.assertEqual(code, 'verifying')
        self.assertIn('5 min ago', reason)
        # Not trusted at all yet, or the provider's own verification step: the same.
        self.assertEqual(gb.gate('recovery', serving(started=NOW - 60, trust={}), NOW)[0], 'verifying')
        verifying = serving(started=NOW - 60, lifecycle={'outcome': 'verifying', 'remaining': 0})
        self.assertEqual(gb.gate('recovery', verifying, NOW)[0], 'verifying')
        # After 16 minutes a still-unauthorized session is a problem to repair, not to wait out.
        self.assertIsNone(gb.gate('recovery', serving(started=NOW - 16 * 60, trust=pending), NOW))
        # An authorized young session is fine.
        self.assertIsNone(gb.gate('recovery', serving(started=NOW - 60), NOW))

    def test_a_self_update_holds_everything_for_ten_minutes(self):
        update = {'at': NOW - 300, 'what': 'v0.9.12 replaced v0.9.11'}
        code, reason = gb.gate('recovery', serving(), NOW, update=update)
        self.assertEqual((code, reason), ('updating', gb.UPDATING_TEXT))
        self.assertIsNone(gb.gate('recovery', serving(), NOW + 301, update=update))

    def test_a_self_update_holds_every_automatic_command_until_its_sign_ends(self):
        """B19: update_hold's 'until' (the watchdog's promotion, or its cap) ends the hold, for
        every automatic command: a switch, a restart, a start and a bootstrap. One plain status
        line; the sign itself goes in the decision's evidence. Your own commands pass."""
        update = {'at': NOW - 900, 'what': 'Darkbloom’s watchdog: v0.9.12 failed start 1/3',
                  'until': NOW + 60}  # fmt: skip
        stopped = serving(written_at=NOW - 600)
        for kind, action, raw in (
            ('voluntary', 'switch', serving()),
            ('recovery', 'restart', serving()),
            ('recovery', 'start', stopped),
            ('recovery', 'bootstrap', stopped),
        ):
            with self.subTest(action=action):
                held = gb.gate(kind, raw, NOW, update=update, action=action)
                self.assertEqual(held, ('updating', gb.UPDATING_TEXT))
                self.assertIsNone(gb.gate(kind, raw, NOW + 60, update=update, action=action))
        self.assertIsNone(gb.gate('manual', serving(), NOW, update=update))
        # It says it's updating rather than draining or verifying: the update is why.
        draining = serving(lifecycle={'outcome': 'draining', 'remaining': 1}, started=NOW - 60)
        self.assertEqual(gb.gate('recovery', draining, NOW, update=update)[0], 'updating')

    def test_the_update_lasts_until_the_watchdog_promotes_the_new_version(self):
        """update_hold (B19): a version change or a failed start holds until the watchdog
        promotes that version (at most UPDATE_MAX_SECONDS), the promotion UPDATE_HOLD_SECONDS
        more; with no readable log a version change holds UPDATE_HOLD_SECONDS, as before."""
        hold, most = gb.UPDATE_HOLD_SECONDS, gb.UPDATE_MAX_SECONDS
        change = {'at': NOW, 'what': 'v0.9.12 replaced v0.9.11', 'version': '0.9.12'}
        failed = (NOW - 60, 'v0.9.12 failed start 1/3')
        promoted = (NOW + 700, 'v0.9.12 passed 600s stabilization; promoted')
        old = (NOW - 86400, 'v0.9.11 passed 600s stabilization; promoted')
        until = lambda *args: gb.update_hold(*args)['until']
        self.assertEqual(until(change, [], False), NOW + hold)  # nothing can say when it's done
        self.assertEqual(until(change, [old], True), NOW + most)  # not promoted yet
        self.assertEqual(until(change, [old, failed], True), NOW + most)
        self.assertEqual(until(None, [old, failed], True), NOW - 60 + most)
        self.assertEqual(until(change, [old, failed, promoted], True), NOW + 700 + hold)
        # Another version's promotion doesn't end it; an unnamed one after it does.
        other = (NOW + 700, 'v0.9.13 passed 600s stabilization; promoted')
        self.assertEqual(until(change, [failed, other], True), NOW + most)
        unnamed = (NOW + 700, 'passed 600s stabilization; promoted')
        self.assertEqual(until(None, [failed, unnamed], True), NOW + 700 + hold)
        # BloomGauge was closed through the update: the promotion came before it saw the change.
        late = {**change, 'at': NOW + 5000}
        self.assertEqual(until(late, [old, failed, promoted], True), NOW + 5000 + hold)
        self.assertEqual(gb.update_hold(late, [promoted], True)['what'], 'v0.9.12 replaced v0.9.11')
        self.assertIsNone(gb.update_hold(None, [], True))
        self.assertEqual(gb.watchdog_version('v0.9.12 failed start 1/3'), (0, 9, 12))
        self.assertIsNone(gb.watchdog_version('provider appears down'))
        self.assertEqual(gb.version_key('0.9.12'), (0, 9, 12))

    def test_starting_a_stopped_provider_is_not_held_for_an_outage(self):
        """Review A2: a provider that isn't running can't reconnect when a Darkbloom outage ends,
        so starting it (a start BloomGauge's own command left owed, or loading its launch agent
        again) waits for no outage; restarting a running one does."""
        outage = {'since': NOW - 600, 'scope': 'network', 'key': None, 'dropPct': 55}
        stopped = serving(written_at=NOW - 600)
        for action in ('start', 'bootstrap'):
            self.assertIsNone(gb.gate('recovery', stopped, NOW, outage=outage, action=action))
        self.assertEqual(gb.gate('recovery', serving(), NOW, outage=outage)[0], 'outage')

    def test_autopilot_holds_every_model_command_whatever_the_scope(self):
        """Review C/A9: daemon-state's own Autopilot flag holds every automatic model command,
        also when G1's scope says otherwise (Keep this Mac earning off, or a stale scope on the
        first tick after a relaunch). Loading the launch agent again stays a repair."""
        pilot = serving(autopilot={'enabled': True, 'active': True})
        for kind, scope in (('recovery', 'manual'), ('voluntary', 'manager')):
            code, reason = gb.gate(kind, pilot, NOW, scope={'scope': scope, 'keepWarm': True})
            self.assertEqual(code, 'autopilot')
            self.assertIn('sends no model commands', reason)
        self.assertIsNone(gb.gate('recovery', pilot, NOW, action='bootstrap'))
        self.assertIsNone(gb.gate('manual', pilot, NOW))

    def test_watchdog_log_lines_that_mean_an_update(self):
        text = '\n'.join([
            '[2026-09-27T05:25:52Z] watchdog: provider appears down — will restart in 300s if it stays down',
            'Warning: This Mac is running macOS 26.6.0. Upgrade to macOS 27 or later.',
            '[2026-09-09T22:10:53Z] watchdog: v0.9.1 failed start 1/3',
            '[2026-09-28T04:06:11Z] watchdog: v0.9.11 passed 600s stabilization; promoted',
            '[2026-09-02T00:28:35Z] watchdog: provider down > 300s — restart issued',
        ])  # fmt: skip
        events = gb.watchdog_events(text)
        self.assertEqual([m for _, m in events], ['v0.9.1 failed start 1/3', 'v0.9.11 passed 600s stabilization; promoted'])
        self.assertEqual(events[1][0], 1790568371.0)  # 2026-09-28T04:06:11Z


class BudgetTests(Case):
    def test_three_an_hour_then_a_down_mac_gets_one_repair_past_the_cap(self):
        for i in range(3):
            self.assertTrue(self.admit('voluntary', at=NOW + i * 600, who='manager.excursion')['allowed'])
            self.budget.state['backoff'] = {'count': 0}  # the back-off is tested on its own
        refused = self.admit('voluntary', at=NOW + 1800, who='manager.excursion')
        self.assertEqual(refused['code'], 'hour-cap')
        self.assertIn('3 times in the last hour', refused['reason'])
        self.assertIn(gb.clock(NOW + 3600), refused['reason'])
        # A restart of a Mac that isn't down gets no pass either, a stall restart included (it
        # counts against the same caps: BK Main, Sep 29, G4's original rule).
        self.assertEqual(self.admit(at=NOW + 1800, who='stall.restart')['code'], 'hour-cap')
        repair = self.admit(at=NOW + 1800, down=True)
        self.assertTrue(repair['allowed'])
        self.assertTrue(repair['bypass'])
        self.budget.state['backoff'] = {'count': 0}
        # Once an hour.
        self.assertEqual(self.admit(at=NOW + 2400, down=True)['code'], 'hour-cap')
        self.assertTrue(self.admit(at=NOW + 1800 + 3600, down=True)['allowed'])

    def test_there_is_no_daily_cap_only_the_hourly_one(self):
        """Oct 21 (Andrew): "remove the daily restart limit, keep the hourly one". Eight automatic
        restarts spread over a day all go, a Manager move included; the hour still holds."""
        for i in range(8):
            self.assertTrue(self.admit('voluntary', at=NOW + i * 3700, who='manager.excursion')['allowed'])
            self.budget.state['backoff'] = {'count': 0}
        at = NOW + 8 * 3700
        self.assertTrue(self.admit(at=at, down=True)['allowed'])
        self.budget.state['backoff'] = {'count': 0}
        self.assertEqual(self.budget.view(at)['limits'], {'hour': 3})
        self.assertGreater(gb.caps(self.budget.snapshot(), at)['dayLeft'], 900)

    def test_full_jitter_back_off_between_automatic_attempts(self):
        draws = iter([1.0, 0.5, 1.0, 1.0, 1.0, 1.0, 1.0])
        self.budget.rng = lambda: next(draws)
        self.assertTrue(self.admit(at=NOW)['allowed'])  # the first attempt never waits
        self.assertEqual(self.budget.state['backoff']['retryAt'], NOW + 60)  # random(0, 60 s)
        refused = self.admit(at=NOW + 59)
        self.assertEqual(refused['code'], 'backoff')
        self.assertIn(gb.clock(NOW + 60), refused['reason'])
        self.assertTrue(self.admit(at=NOW + 60)['allowed'])
        self.assertEqual(self.budget.state['backoff']['retryAt'], NOW + 60 + 0.5 * 120)
        # The ceiling doubles to 30 minutes and stays there.
        ceilings = [min(1800, 60 * 2 ** (n - 1)) for n in range(1, 8)]
        self.assertEqual(ceilings, [60, 120, 240, 480, 960, 1800, 1800])

    def test_a_manual_action_is_never_refused_and_does_not_count(self):
        self.budget.state['quarantine'] = {'since': NOW - 60, 'reason': gb.QUARANTINE_TEXT}
        self.o.raw = serving(lifecycle={'outcome': 'draining', 'remaining': 1})
        for i in range(8):
            decision = self.admit('manual', at=NOW + i, who='manual.pick', action='switch')
            self.assertTrue(decision['allowed'])
            self.assertEqual(decision['code'], 'manual')
        self.assertIsNone(self.budget.state['quarantine'])  # a pick lifts it
        self.assertEqual(self.budget.view(NOW + 10)['hour'], 0)
        self.assertEqual(len(self.budget.state['attempts']), 8)

    def test_a_command_darkbloom_refused_before_changing_anything_is_taken_back(self):
        """1.64: Darkbloom's update lock was held (its own update or watchdog), so the command
        exited at once: the attempt and its back-off step are taken back, nothing counts."""
        first = self.admit(at=NOW)
        backoff = dict(self.budget.state['backoff'])
        second = self.admit(at=NOW + 60)
        self.assertEqual(self.budget.state['backoff']['count'], 2)
        self.assertFalse(self.budget.nothing_sent(NOW + 60, 'someone else'))
        self.assertFalse(self.budget.nothing_sent(NOW + 61, second['who']))
        self.assertTrue(self.budget.nothing_sent(second['at'], second['who']))
        self.assertEqual(self.budget.state['backoff'], backoff)  # its step is undone
        self.assertEqual([a['at'] for a in self.budget.state['attempts']], [NOW])
        self.assertFalse(self.budget.nothing_sent(second['at'], second['who']))  # only once
        self.assertEqual(self.budget.view(NOW + 120)['hour'], 1)
        # Taken back after a later restart stepped the back-off again: that step stays.
        third = self.admit(at=NOW + 180)
        self.assertTrue(self.admit(at=NOW + 360)['allowed'])
        stepped = dict(self.budget.state['backoff'])
        self.assertTrue(self.budget.nothing_sent(third['at'], third['who']))
        self.assertEqual(self.budget.state['backoff'], stepped)
        self.assertEqual([a['at'] for a in self.budget.state['attempts']], [NOW, NOW + 360])
        # Your own refused pick goes too (it never counted); it still lifted the back-off.
        pick = self.admit('manual', at=NOW + 400, who='manual.pick', action='switch')
        self.assertTrue(self.budget.nothing_sent(pick['at'], pick['who']))
        self.assertEqual(self.budget.state['backoff'], {'count': 0})
        self.assertEqual(first['who'], 'manager.watchdog')

    def test_the_budget_outlives_an_app_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            h = History(pathlib.Path(tmp) / 'history.sqlite3')
            b = gb.RestartBudget(h, self.o, rng=lambda: 1.0)
            for i in range(3):
                b.admit('manager.watchdog', 'recovery', target='gemma', now=NOW + i * 120)
                b.state['backoff'] = {'count': 0}
            b.save()
            h.close()
            h = History(pathlib.Path(tmp) / 'history.sqlite3')
            again = gb.RestartBudget(h, self.o, rng=lambda: 1.0)
            decision = again.admit('manager.excursion', 'voluntary', target='qwen', now=NOW + 400)
            self.assertEqual(decision['code'], 'hour-cap')
            self.assertEqual(again.view(NOW + 400)['hour'], 3)
            h.close()

    def test_gates_come_from_the_optimizer_readings(self):
        self.o.network_health = Outage('model', key='qwen')
        # A problem with one model holds a restart into it, not a move away from it.
        decision = self.budget.check('manager.excursion', 'voluntary', target='qwen', now=NOW)
        self.assertEqual(decision['code'], 'outage')
        self.assertTrue(self.budget.check('manager.home', 'voluntary', target='gemma', now=NOW)['allowed'])
        self.o.network_health = Outage('network')
        decision = self.budget.check('manager.watchdog', 'recovery', target='gemma', now=NOW, down=True)
        self.assertEqual(decision['code'], 'outage')
        self.assertEqual(decision['evidence']['outage']['scope'], 'network')
        self.o.network_health = None
        with self.o.lock:
            self.o.state['mode'] = 'observe'
        self.assertEqual(self.budget.check('manager.pair', 'voluntary', now=NOW)['code'], 'app-paused')
        self.assertTrue(self.budget.check('optimizer.restore-drained', 'recovery', now=NOW, down=True)['allowed'])

    def test_g1s_scope_decides_what_automatic_control_may_do(self):
        """Integration: G1's scope (Optimizer.guardian.current) replaces "app paused". Voluntary
        moves need the manager; a stop holds everything; Autopilot every model command, but not
        loading Darkbloom's launch agent again; Manual lets repairs through."""

        def scope(name, **extra):
            self.o.guardian = type('G', (), {'current': {'scope': name, 'reason': 'why', **extra}})()

        scope('manager')
        with self.o.lock:
            self.o.state['mode'] = 'observe'  # the scope wins over the saved mode
        self.assertTrue(self.budget.check('manager.pair', 'voluntary', now=NOW)['allowed'])
        scope('manual', keepWarm=True)
        decision = self.budget.check('manager.pair', 'voluntary', now=NOW)
        self.assertEqual(decision['code'], 'app-paused')
        self.assertEqual(decision['evidence']['scope'], 'manual')
        self.assertTrue(self.budget.check('optimizer.restore-drained', 'recovery', now=NOW)['allowed'])
        scope('autopilot')
        self.assertEqual(self.budget.check('guardian.watchdog', 'recovery', now=NOW)['code'], 'autopilot')
        bootstrap = self.budget.check('manager.unloaded', 'recovery', now=NOW, action='bootstrap')
        self.assertTrue(bootstrap['allowed'])
        scope('stopped', reason='Darkbloom was stopped (darkbloom stop).')
        for kind, action in (('recovery', 'bootstrap'), ('recovery', 'restart'), ('voluntary', 'switch')):
            decision = self.budget.check('manager.unloaded', kind, now=NOW, action=action)
            self.assertEqual((decision['code'], decision['reason']), ('stopped', 'Darkbloom was stopped (darkbloom stop).'))
        self.assertTrue(self.budget.check('manual.start', 'manual', now=NOW)['allowed'])  # the user's own
        # Without a Guardian tick yet: the saved mode's rule, as before G1.
        self.o.guardian = type('G', (), {'current': None})()
        self.assertEqual(self.budget.check('manager.pair', 'voluntary', now=NOW)['code'], 'app-paused')

    def test_a_self_update_from_the_version_or_the_watchdog_log(self):
        self.budget.observe(NOW, serving(), ACCOUNT)  # first sight: no change
        self.assertTrue(self.budget.check('manager.watchdog', 'recovery', now=NOW)['allowed'])
        updated = serving(version='0.9.12', started=NOW + 100)
        self.budget.observe(NOW + 120, updated, ACCOUNT)
        self.o.raw = updated
        decision = self.budget.check('manager.watchdog', 'recovery', now=NOW + 400)
        self.assertEqual((decision['code'], decision['reason']), ('updating', gb.UPDATING_TEXT))
        self.assertEqual(decision['evidence']['update']['what'], 'v0.9.12 replaced v0.9.11')
        self.assertTrue(self.budget.check('manager.watchdog', 'recovery', now=NOW + 100 + 601)['allowed'])
        log = pathlib.Path(self.tmp.name) / '.darkbloom' / 'watchdog.log'
        log.parent.mkdir(parents=True)
        log.write_text('[2026-09-29T15:04:00Z] watchdog: v0.9.12 passed 600s stabilization; promoted\n')
        at = 1790694240.0  # 15:04:00Z
        decision = self.budget.check('manager.watchdog', 'recovery', now=at + 300)
        self.assertEqual(decision['code'], 'updating')
        self.assertIn('promoted', decision['evidence']['update']['what'])
        self.assertTrue(self.budget.check('manager.watchdog', 'recovery', now=at + 601)['allowed'])

    def test_b19_a_start_during_the_update_holds_until_the_watchdog_promotes_it(self):
        """G11's sim (seed 1, day 2.60): the new version's first start failed; your On started
        it a minute later, before Darkbloom's watchdog relaunched it; the watchdog counted its
        600-s stabilization from its own relaunch check, 300 s after the failed start. The hold
        ran 10 min from your start, so the manager's home switch went 150 s before the
        promotion. Now the hold lasts until the promotion (then its settle window)."""
        log = pathlib.Path(self.tmp.name) / '.darkbloom' / 'watchdog.log'
        log.parent.mkdir(parents=True)
        log.write_text(watchdog_line(NOW - 86400, 'v0.9.11 passed 600s stabilization; promoted'))
        self.budget.observe(NOW, serving(), ACCOUNT)
        failed = NOW + 120  # after the 120-s drain
        with log.open('a') as f:
            f.write(watchdog_line(failed, 'v0.9.12 failed start 1/3'))
        yours = serving(now=failed + 62, version='0.9.12', started=failed + 61)
        self.budget.observe(failed + 62, yours, ACCOUNT)
        self.o.raw = yours
        promoted = failed + 300 + 600
        for at in (failed + 61 + 601, promoted - 30):  # after the old hold, before the promotion
            decision = self.budget.check('manager.home', 'voluntary', now=at, returning=True)
            self.assertEqual((decision['code'], decision['reason']), ('updating', gb.UPDATING_TEXT))
            self.assertEqual(self.budget.updating(at), gb.UPDATING_TEXT)
        with log.open('a') as f:
            f.write(watchdog_line(promoted, 'v0.9.12 passed 600s stabilization; promoted'))
        decision = self.budget.check(
            'manager.home', 'voluntary', now=promoted + 300, returning=True
        )
        self.assertEqual(decision['code'], 'updating')
        self.assertIn('promoted', decision['evidence']['update']['what'])
        self.assertTrue(self.budget.check('manager.home', 'voluntary', now=promoted + 601,
                                          returning=True)['allowed'])  # fmt: skip
        self.assertIsNone(self.budget.updating(promoted + 601))

    def test_an_update_the_watchdog_never_promotes_holds_at_most_thirty_minutes(self):
        log = pathlib.Path(self.tmp.name) / '.darkbloom' / 'watchdog.log'
        log.parent.mkdir(parents=True)
        log.write_text(watchdog_line(NOW - 86400, 'v0.9.11 passed 600s stabilization; promoted'))
        self.budget.observe(NOW, serving(), ACCOUNT)
        updated = serving(now=NOW + 200, version='0.9.12', started=NOW + 100)
        self.budget.observe(NOW + 200, updated, ACCOUNT)
        self.o.raw = updated
        at = NOW + 100 + gb.UPDATE_MAX_SECONDS
        held = self.budget.check('manager.watchdog', 'recovery', now=at - 60)
        self.assertEqual(held['code'], 'updating')
        self.assertTrue(self.budget.check('manager.watchdog', 'recovery', now=at)['allowed'])

    def test_a_relaunch_after_a_failed_first_start_holds_again(self):
        """The new version's first start failed and Darkbloom's watchdog relaunched it 300 s
        later: its 600-s stabilization starts over, and so does the hold (the guardian sim, seed
        1: the manager switched 12 min into an update, before the promotion)."""
        self.budget.observe(NOW, serving(), ACCOUNT)
        failed = serving(now=NOW, version='0.9.12', started=NOW)  # the stale state it left
        self.budget.observe(NOW + 10, {**failed, 'written_at': NOW + 8}, ACCOUNT)
        relaunched = serving(now=NOW + 300, version='0.9.12', started=NOW + 300)
        self.budget.observe(NOW + 310, relaunched, ACCOUNT)
        self.o.raw = relaunched
        decision = self.budget.check('manager.pair', 'voluntary', now=NOW + 750)
        self.assertEqual(decision['code'], 'updating')
        self.assertTrue(self.budget.check('manager.pair', 'voluntary', now=NOW + 901)['allowed'])
        # A restart long after the update is not one: no new hold.
        later = serving(now=NOW + 5000, version='0.9.12', started=NOW + 5000)
        self.budget.observe(NOW + 5010, later, ACCOUNT)
        self.o.raw = later
        self.assertTrue(self.budget.check('manager.pair', 'voluntary', now=NOW + 5020)['allowed'])


class LiveSwitchTests(Case):
    """1.64: a Manager move by `darkbloom switch` restarts nothing. It keeps every gate, but the
    restart cap, the back-off and the quarantine streak do not count it; its own cap does."""

    def live(self, at=NOW, **kw):
        return self.admit('voluntary', at=at, who='manager.excursion', action='switch', live=True, **kw)

    def test_live_switches_do_not_use_the_restart_cap_or_the_back_off(self):
        for i in range(5):
            self.assertTrue(self.live(NOW + i * 60)['allowed'])
        self.assertFalse(self.budget.state['backoff'].get('count'))
        view = self.budget.view(NOW + 400)
        self.assertEqual((view['hour'], view['day']), (0, 0))
        # All three restarts of the hour are still there, and a stall restart too.
        for i in range(3):
            self.assertTrue(self.admit('voluntary', at=NOW + 500 + i, who='manager.excursion')['allowed'])
            self.budget.state['backoff'] = {'count': 0}
        self.assertEqual(self.admit('voluntary', at=NOW + 600)['code'], 'hour-cap')

    def test_a_live_switch_is_not_held_by_the_restarts_back_off(self):
        self.assertTrue(self.admit('voluntary', at=NOW, who='manager.excursion')['allowed'])
        self.assertEqual(self.admit('voluntary', at=NOW + 1)['code'], 'backoff')
        self.assertTrue(self.live(NOW + 2)['allowed'])

    def test_live_switches_have_their_own_hourly_cap(self):
        for i in range(gb.LIVE_MAX_PER_HOUR):
            self.assertTrue(self.live(NOW + i * 100)['allowed'])
        refused = self.live(NOW + 700)
        self.assertEqual(refused['code'], 'live-hour-cap')
        self.assertIn('switched models %d times in the last hour' % gb.LIVE_MAX_PER_HOUR, refused['reason'])
        self.assertIn(gb.clock(NOW + 3600), refused['reason'])
        self.assertTrue(self.live(NOW + 3600)['allowed'])

    def test_the_gates_still_hold_a_live_switch(self):
        self.o.network_health = Outage()
        self.assertEqual(self.live(NOW)['code'], 'outage')
        self.o.network_health = None
        raw = serving(version='0.9.15')  # a Darkbloom whose CLI can't take commands
        refused = self.budget.admit('manager.excursion', 'voluntary', why='t', target='gemma', raw=raw,
                                    action='switch', live=True, now=NOW)
        self.assertFalse(refused['allowed'])

    def test_live_is_only_for_a_voluntary_switch(self):
        # A restore or a repair flagged live is judged as the restart it is.
        for i in range(3):
            self.assertTrue(self.admit('voluntary', at=NOW + i, who='x', action='restart', live=True)['allowed'])
            self.budget.state['backoff'] = {'count': 0}
        self.assertEqual(self.admit('voluntary', at=NOW + 10, action='restart', live=True)['code'], 'hour-cap')
        self.assertEqual(self.budget.view(NOW + 10)['hour'], 3)

    def test_a_repair_flagged_live_is_still_a_restart(self):
        for i in range(3):
            self.assertTrue(self.admit('recovery', at=NOW + i, action='switch', live=True, down=False)['allowed'])
            self.budget.state['backoff'] = {'count': 0}
        self.assertEqual(self.budget.view(NOW + 10)['hour'], 3)
        self.assertEqual(self.admit('recovery', at=NOW + 10, action='switch', live=True)['code'], 'hour-cap')

    def test_a_live_attempt_is_recorded_flagged_and_never_left_open(self):
        d = self.live(NOW)
        self.assertTrue(d['live'])
        (attempt,) = self.budget.state['attempts']
        self.assertTrue(attempt['live'])
        self.assertEqual(attempt['outcome'], 'live')
        self.budget.observe(NOW + 3000, serving(now=NOW + 3000), ACCOUNT)
        self.assertEqual(self.budget.state['attempts'][0]['outcome'], 'live')  # judge() leaves it
        self.assertEqual(self.budget.streak(), 0)

    def test_live_switches_do_not_feed_the_quarantine(self):
        self.budget.paid_work = lambda s, e, account: False
        for i in range(4):
            self.assertTrue(self.live(NOW + i * 3700)['allowed'])
        self.budget.observe(NOW + 4 * 3700 + 3000, serving(), ACCOUNT)
        self.assertIsNone(self.budget.state['quarantine'])
        self.assertEqual(self.budget.streak(), 0)

    def test_a_refused_live_switch_is_taken_back(self):
        self.assertTrue(self.live(NOW)['allowed'])
        self.assertTrue(self.budget.nothing_sent(NOW, 'manager.excursion'))
        self.assertEqual(self.budget.state['attempts'], [])
        self.assertFalse(self.budget.state['backoff'].get('count'))

    def test_a_live_switch_after_a_restart_does_not_step_the_back_off_again(self):
        self.assertTrue(self.admit('voluntary', at=NOW, who='manager.excursion')['allowed'])
        count = self.budget.state['backoff']['count']
        self.assertTrue(self.live(NOW + 120)['allowed'])
        self.assertEqual(self.budget.state['backoff']['count'], count)


class QuarantineTests(Case):
    def restarts(self, n, paid=False, start=NOW, gap=3700):
        self.budget.paid_work = lambda s, e, account: paid
        for i in range(n):
            self.assertTrue(self.admit(at=start + i * gap)['allowed'])
            self.budget.state['backoff'] = {'count': 0}
        return start + (n - 1) * gap

    def test_three_restarts_without_paid_work_stop_automatic_restarts_and_notify(self):
        last = self.restarts(3)
        self.budget.observe(last + 1800 + 121, serving(), ACCOUNT)
        q = self.budget.state['quarantine']
        self.assertIsNotNone(q)
        refused = self.admit(at=last + 2000, down=True)
        self.assertEqual(refused['code'], 'quarantine')
        self.assertIn('without any paid work within 30 minutes', refused['reason'])
        notes = [e for e in self.o.store.events if e[3] == 'manager-notice']
        self.assertEqual(len(notes), 1)
        self.assertIn('ask in Darkbloom’s Slack', notes[0][5])
        # A pick lifts it.
        self.assertTrue(self.admit('manual', at=last + 2100, who='manual.pick')['allowed'])
        self.assertIsNone(self.budget.state['quarantine'])
        self.assertTrue(self.admit(at=last + 2200, down=True)['allowed'])

    def test_a_paid_restart_breaks_the_streak_and_an_asleep_mac_is_no_evidence(self):
        last = self.restarts(2)
        paid_at = last + 3700
        self.budget.paid_work = lambda s, e, account: s == paid_at  # only the third got a job
        self.assertTrue(self.admit(at=paid_at)['allowed'])
        self.budget.state['backoff'] = {'count': 0}
        self.assertTrue(self.admit(at=last + 7400)['allowed'])
        self.budget.observe(last + 7400 + 2000, serving(), ACCOUNT)
        self.assertIsNone(self.budget.state['quarantine'])  # unpaid, paid, unpaid
        outcomes = [a['outcome'] for a in self.budget.state['attempts']]
        self.assertEqual(outcomes, ['unpaid', 'unpaid', 'paid', 'unpaid'])
        # The Mac slept through the next two: unknown, not a failure of the restart (counted,
        # they would make three in a row).
        self.budget.awake = lambda s, e: False
        for i in range(2):
            self.budget.state['backoff'] = {'count': 0}
            self.assertTrue(self.admit(at=last + 11100 + i * 3700)['allowed'])
        self.budget.observe(last + 11100 + 2 * 3700, serving(), ACCOUNT)
        self.assertIsNone(self.budget.state['quarantine'])
        self.assertEqual([a['outcome'] for a in self.budget.state['attempts'][-2:]], ['unknown', 'unknown'])

    def test_an_hour_of_health_lifts_it_and_resets_the_back_off(self):
        last = self.restarts(3)
        self.budget.observe(last + 2000, serving(), ACCOUNT)
        self.assertIsNotNone(self.budget.state['quarantine'])
        self.budget.health = lambda at, account: True
        t = last + 2100
        self.budget.observe(t, serving(), ACCOUNT)  # the health clock starts
        for minute in range(1, 60):
            self.budget.observe(t + minute * 60, serving(), ACCOUNT)
        self.assertIsNotNone(self.budget.state['quarantine'])
        self.budget.observe(t + 3600, serving(), ACCOUNT)
        self.assertIsNone(self.budget.state['quarantine'])
        self.assertEqual(self.budget.state['backoff'], {'count': 0})
        notes = [e[5] for e in self.o.store.events if e[3] == 'manager-notice']
        self.assertIn('earned steadily for an hour', notes[-1])

    def test_one_unhealthy_period_or_a_sleep_restarts_the_health_clock(self):
        self.budget.state['backoff'] = {'count': 3, 'retryAt': NOW + 900}
        self.budget.health = lambda at, account: True
        self.budget.observe(NOW, serving(), ACCOUNT)
        self.budget.health = lambda at, account: False if at == NOW + 1800 else True
        for minute in range(1, 61):
            self.budget.observe(NOW + minute * 60, serving(), ACCOUNT)
        self.assertEqual(self.budget.state['backoff']['count'], 3)  # broken at 30 min
        # A 10-minute gap (sleep) starts the clock over, too.
        self.budget.observe(NOW + 3600 + 600, serving(), ACCOUNT)
        self.assertEqual(self.budget.state['health']['since'], NOW + 4200)


class DecisionLogTests(Case):
    def test_every_decision_says_who_why_and_the_evidence(self):
        self.admit(at=NOW, who='manager.watchdog')
        rows = self.budget.decisions()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row['who'], row['kind'], row['code'], row['allowed']), ('manager.watchdog', 'recovery', 'ok', True))
        self.assertEqual(row['why'], 'test')
        evidence = row['evidence']
        self.assertEqual(evidence['provider']['version'], '0.9.11')
        self.assertEqual(evidence['provider']['authorization'], 'legacy')
        self.assertEqual(evidence['provider']['warm'], ['gemma'])
        self.assertIn('backoff', evidence)

    def test_a_refusal_repeating_every_tick_is_one_row(self):
        draining = {'outcome': 'draining', 'remaining': 1}
        for i in range(40):
            self.o.raw = serving(now=NOW + 15 * i, lifecycle=draining)  # written every few seconds
            self.budget.check('manager.watchdog', 'recovery', now=NOW + 15 * i)
        rows = self.budget.decisions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['repeats'], 40)
        self.assertEqual(rows[0]['lastAt'], NOW + 15 * 39)
        # Ten quiet minutes later, or another reason: a new row.
        self.o.raw = serving(now=NOW + 15 * 39 + 601, lifecycle=draining)
        self.budget.check('manager.watchdog', 'recovery', now=NOW + 15 * 39 + 601)
        self.assertEqual(len(self.budget.decisions()), 2)


class PurgeTests(Case):
    def test_the_two_purge_paths_share_one_limit(self):
        self.assertIsNone(self.budget.purge('optimizer.switch-purge', now=NOW))
        self.assertIn('less than a minute ago', self.budget.purge('optimizer.cache-recovery', now=NOW + 30))
        self.assertIsNone(self.budget.purge('manual.start-purge', manual=True, now=NOW + 31))
        self.assertIsNone(self.budget.purge('optimizer.cache-recovery', now=NOW + 61))
        for i in range(4):
            self.assertIsNone(self.budget.purge('optimizer.switch-purge', now=NOW + 200 + 100 * i))
        self.assertIn('6 times in the last hour', self.budget.purge('optimizer.switch-purge', now=NOW + 900))
        self.assertIsNone(self.budget.purge('optimizer.switch-purge', now=NOW + 3601))

    def test_purge_wait_is_only_the_one_a_minute_gap(self):
        self.assertEqual(self.budget.purge_wait(now=NOW), 0)
        self.assertIsNone(self.budget.purge('optimizer.switch-purge', now=NOW))
        self.assertEqual(self.budget.purge_wait(now=NOW + 28), 32)
        self.assertEqual(self.budget.purge_wait(now=NOW + 60), 0)
        # Your own purge never makes the Manager wait.
        self.assertIsNone(self.budget.purge('manual.start-purge', manual=True, now=NOW + 100))
        self.assertEqual(self.budget.purge_wait(now=NOW + 101), 0)


class SharedAccountTests(unittest.TestCase):
    """Review A5: credits carry no device. On an account with several Macs another Mac's base
    rewards and jobs must never count as this Mac's health or paid work: they would reset its
    back-off every hour and keep the quarantine from ever engaging."""

    def setUp(self):
        from optimizer_store import OptimizerStore

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        OptimizerStore(self.h)
        self.o = FakeOptimizer(self.tmp.name)
        self.h.cache('credit-coverage:' + ACCOUNT, {'start': NOW - 86400, 'end': NOW + 86400})
        ids = iter(range(1, 100000))
        with self.h.lock:
            self.h.db.execute('INSERT INTO opt_identity VALUES(?,?)', (DEVICE, 'p-this'))
            # The other Mac earns all day: a job a minute and the base reward every epoch.
            for at in range(int(NOW - 86400), int(NOW + 86400), 60):
                i = next(ids)
                self.h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)', (ACCOUNT, i, at + 7, 'gemma', 90, 40))
                self.h.db.execute('INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)', (ACCOUNT, i, 'p-other', at + 7, 'gemma', 90, 40))
                if at % 300 == 0:
                    self.h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)', (ACCOUNT, next(ids), at + 172, 'base_reward', 1852, 0))
            self.h.db.commit()

    def minute(self, at, jobs=0, seconds=60):
        with self.h.lock:
            self.h.db.execute(
                'INSERT OR REPLACE INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                (ACCOUNT, DEVICE, int(at // 60) * 60, 'gemma', seconds, jobs, 0, 0),
            )
            self.h.db.commit()

    def test_this_mac_s_own_records_decide_health_and_paid_work(self):
        e = gb.CreditsEvidence(self.h)
        self.assertTrue(e.shared(ACCOUNT, DEVICE, NOW))
        # The account's credits say healthy and paid; this Mac's own records say neither.
        self.assertTrue(e.any_credit(ACCOUNT, NOW - 300, NOW))
        self.assertFalse(e.healthy(NOW, ACCOUNT, DEVICE))
        self.assertFalse(e.paid(NOW, NOW + 1800, ACCOUNT, DEVICE))
        self.minute(NOW - 120)  # verified ready, no job
        self.assertTrue(e.healthy(NOW, ACCOUNT, DEVICE))
        self.assertFalse(e.paid(NOW - 300, NOW, ACCOUNT, DEVICE))
        self.minute(NOW + 600, jobs=2)  # its own daemon served work after the restart
        self.assertTrue(e.paid(NOW, NOW + 1800, ACCOUNT, DEVICE))
        # One Mac on the account: the credits, as before.
        with self.h.lock:
            self.h.db.execute("DELETE FROM credits WHERE model!='base_reward' OR at % 600 < 300")
            self.h.db.execute('DELETE FROM opt_credits')
            self.h.db.commit()
        e = gb.CreditsEvidence(self.h)
        self.assertFalse(e.shared(ACCOUNT, DEVICE, NOW))
        self.assertTrue(e.healthy(NOW + 600, ACCOUNT, DEVICE))  # a base row at NOW + 472

    def test_the_quarantine_engages_while_another_mac_earns(self):
        b = gb.RestartBudget(self.h, self.o, rng=lambda: 1.0)
        b.awake = lambda start, end: True
        for i in range(3):
            self.assertTrue(b.admit('manager.watchdog', 'recovery', target='gemma', now=NOW + i * 3700)['allowed'])
            b.state['backoff'] = {'count': 0}
        b.observe(NOW + 2 * 3700 + 1800 + 121, serving(), ACCOUNT)
        self.assertIsNotNone(b.state['quarantine'])
        self.assertEqual([a['outcome'] for a in b.state['attempts']], ['unpaid'] * 3)

    def test_another_mac_s_earnings_never_reset_this_mac_s_back_off(self):
        b = gb.RestartBudget(self.h, self.o, rng=lambda: 1.0)
        b.awake = lambda start, end: True
        b.state['backoff'] = {'count': 4, 'lastAt': NOW - 60, 'retryAt': NOW + 900}
        for minute in range(0, 75):
            b.observe(NOW + minute * 60, serving(), ACCOUNT)
        self.assertEqual(b.state['backoff']['count'], 4)
        self.assertIsNone(b.state['health']['since'])
        # This Mac earning (ready) for an hour does reset it.
        for minute in range(75, 140):
            self.minute(NOW + minute * 60 - 30)
            b.observe(NOW + minute * 60, serving(), ACCOUNT)
        self.assertEqual(b.state['backoff'], {'count': 0})


class CreditsEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.e = gb.CreditsEvidence(self.h)

    def credit(self, at, model='base_reward', i=[0]):
        i[0] += 1
        with self.h.lock:
            self.h.db.execute('INSERT INTO credits VALUES(?,?,?,?,?,?)', (ACCOUNT, i[0], at, model, 1852, 0))
            self.h.db.commit()

    def test_health_is_a_credit_in_the_last_period_and_unknown_without_fresh_credits(self):
        self.assertIsNone(self.e.healthy(NOW, ACCOUNT))
        self.h.cache('credit-coverage:' + ACCOUNT, {'start': NOW - 7200, 'end': NOW})
        self.assertFalse(self.e.healthy(NOW, ACCOUNT))
        self.credit(NOW - 200)
        self.assertTrue(self.e.healthy(NOW, ACCOUNT))
        self.assertIsNone(self.e.healthy(NOW + 600, ACCOUNT))  # earnings not polled since

    def test_paid_work_counts_jobs_not_base_reward(self):
        self.h.cache('credit-coverage:' + ACCOUNT, {'start': NOW - 7200, 'end': NOW + 1000})
        self.credit(NOW + 100)
        self.assertIsNone(self.e.paid(NOW, NOW + 1800, ACCOUNT))  # credits only reach NOW + 1000
        self.assertFalse(self.e.paid(NOW, NOW + 900, ACCOUNT))
        self.credit(NOW + 500, 'gemma')
        self.assertTrue(self.e.paid(NOW, NOW + 1800, ACCOUNT))

    def test_awake_is_most_of_the_window_sampled(self):
        with self.h.lock:
            for s in range(0, 1500):
                self.h.db.execute('INSERT INTO samples(at) VALUES(?)', (int(NOW) + s,))
            self.h.db.commit()
        self.assertTrue(self.e.awake(NOW - 1, NOW + 1799))
        self.assertFalse(self.e.awake(NOW + 1000, NOW + 2800))


if __name__ == '__main__':
    unittest.main()
