"""Darkbloom 0.9.18 (#1344): base rewards need macOS 27 and App Attest (guardian_verdict
base_outside, verdict.outside 'base-macos27' / 'base-app-attest').

A Mac below macOS 27 (or on 27 without App Attest: the legacy MDM cohort) whose base reward has
stopped gets one outside line with the real macOS version, and nothing that restarts or tells:
not the stall ladder's lost-base restart and notice (B23), not G11's not_eligible restart and
notice. A base reward still arriving says nothing (enforcement isn't verified)."""

import copy
import pathlib
import subprocess
import types
import unittest
from unittest.mock import patch

import guardian_shadow
import guardian_shadow_plan as gsp
import guardian_verdict as gv
import stall_recovery as sr
import test_guardian_shadow_plan as tgp
import test_guardian_verdict as tgv
import test_stall_recovery as tsr

T0, H, M, OFFSET = tgv.T0, tgv.H, tgv.M, tgv.OFFSET
START = T0 - 3 * H
# The last base row is T0 + OFFSET; paid jobs go on until FLOW_END, past the base stopping (as
# under #1344), and LATER is ~22 min after the last of them: not earning, base missing for 8 epochs.
FLOW_END = T0 + 1100
LATER = T0 + 40 * M + OFFSET + gv.SETTLE_LAG_SECONDS


def raw(now, path='legacy', reason='mdm_verified', attest=None):
    """daemon-state of a serving Mac: online, hardware trust, the model loaded."""
    state = tgv.daemon(now, START)
    state['trust']['authorization'] = {'path': path, 'reason': reason}
    if attest:
        state['app_attest'] = {'availability_reason': attest}
    return state


class Outside(unittest.TestCase):
    def mac(self, base_until=T0 + OFFSET + 1, jobs=None, flow=(START, FLOW_END)):
        """Awake, covered and ready from START; base rows until `base_until` (the last pays
        [T0 - 300, T0) by default); paid jobs every 20 s over `flow`, and over `jobs` too."""
        mac = self.mac_base(base_until)
        if flow:
            mac.jobs(*flow)
        if jobs:
            mac.jobs(*jobs)
        return mac

    def mac_base(self, base_until):
        mac = tgv.Mac(self)
        mac.covered(START, T0 + 2 * H)
        mac.awake(START, T0 + 2 * H)
        mac.ready(START, T0 + 2 * H)
        mac.session(START)
        mac.base(START, base_until)
        return mac

    def analysis(self, mac, now, macos, state=None):
        return mac.verdict(now, raw=state or raw(now), macos=macos).health(now)

    def test_macos_26_with_the_base_missing_says_so_with_its_version(self):
        result = self.analysis(self.mac(), LATER, {'version': '26.4.1', 'build': 'x'})
        verdict = result['verdict']
        self.assertEqual(verdict['code'], 'not_eligible')
        self.assertIn('base_macos27', verdict['reasons'])
        self.assertEqual(
            verdict['outside'],
            {
                'reason': 'base-macos27',
                'code': 'base-macos27',
                'reasonWord': 'macOS 27',
                'since': T0 + OFFSET + 0.4,
                'model': tgv.MODEL,
                'words': 'Darkbloom now pays base rewards only on macOS 27 or later. This Mac is '
                'on macOS 26, so base rewards stopped; request pay is unchanged. Update to '
                'macOS 27 to get them back. Not BloomGauge.',
                'osMajor': 26,
                'osVersion': '26.4.1',
            },
        )
        # The stall ladder reads the flag in its signal (B23 stands down on it).
        guardian = self.mac().verdict(LATER, raw=raw(LATER), macos='26.4.1')
        guardian.health(LATER)
        self.assertIn('base_macos27', guardian.stall_signal(LATER)['reasons'])

    def test_an_earning_mac_still_gets_the_line(self):
        """Base pay, not request work: no paid-in-10-min rule hides it."""
        mac = self.mac(jobs=(LATER - 300, LATER - 30))
        verdict = self.analysis(mac, LATER, '26.4')['verdict']
        self.assertEqual(verdict['code'], 'earning')
        self.assertEqual(verdict['outside']['reason'], 'base-macos27')
        self.assertIn('macOS 26', verdict['outside']['words'])

    def test_paid_a_minute_ago_still_gets_the_line_whatever_outside_says(self):
        """lastJobAt = now - 60 s, macOS 26, base missing: base-macos27. Also with Outside
        returning None for a Mac paid in the last 10 min (beta 57, 12be298), which a merge
        must not let hide the base line; a Darkbloom outage still shows while it lasts."""
        mac = self.mac(jobs=(LATER - 60, LATER - 59))
        verdict = self.analysis(mac, LATER, '26.4')['verdict']
        self.assertEqual(verdict['lastJobAt'], LATER - 60 + 0.7)
        self.assertEqual(verdict['outside']['reason'], 'base-macos27')

        def paid_rule(outside, now, model, ctx, verdict=None, probes=()):
            last = (verdict or {}).get('lastJobAt')
            return None if gv.finite(last) and now - last < 600 else {'reason': 'demand-low'}

        with patch.object(gv.Outside, '__call__', paid_rule):
            verdict = self.analysis(mac, LATER, '26.4')['verdict']
        self.assertEqual(verdict['outside']['reason'], 'base-macos27')
        self.assertIn('macOS 26', verdict['outside']['words'])
        line = {'reason': 'network-outage', 'words': 'x'}
        self.assertIs(gv.with_base(line, {'reason': 'base-macos27'}, tgv.MODEL), line)
        self.assertIsNone(gv.with_base(None, None, tgv.MODEL))

    def test_no_request_pay_either_is_a_lost_session_not_macos(self):
        """Sep 30's shape on macOS 26: jobs stop when the base does (or none for an hour).
        No flag and no line, so B23 and G11 restart as before."""
        for flow, now in (((START, T0 + 100), LATER),  # jobs stopped with the base
                          ((START, FLOW_END), FLOW_END + H + 60)):  # none for an hour  # fmt: skip
            with self.subTest(flow=flow, now=now):
                guardian = self.mac(flow=flow).verdict(now, raw=raw(now), macos='26.4')
                verdict = guardian.current(now)
                self.assertEqual(verdict['code'], 'not_eligible')
                self.assertEqual(verdict['reasons'], ['epochs_missed'])
                self.assertIsNone(verdict['outside'])
                signal = guardian.stall_signal(now)
                # B23 on that signal's reasons (Sep 30's evidence otherwise): its one restart.
                case = tsr.LostBaseTests()
                lost = tsr.lost_signal(case.NOW, reasons=signal['reasons'])
                self.assertEqual(case.lost(signal=lost)['step'], 'restart')
                # G11 on the same: a restart.
                i = tgp.put(
                    tgp.earning(),
                    verdict__code='not_eligible',
                    verdict__link='unknown',
                    verdict__missedEpochs=3,
                    verdict__lastJobAt=tgp.NOW - 20 * M,
                    verdict__reasons=signal['reasons'],
                    verdict__peers={'busy': True, 'quietSeconds': 25 * M},
                    stall__lastProbeAt=tgp.NOW - 6 * M,
                )
                self.assertEqual(tgp.step(i)[0]['action'], 'restart')
        # The window's edges.
        self.assertTrue(gv.paid_after_base(T0 + 900, T0, T0 + 900 + H))
        self.assertFalse(gv.paid_after_base(T0 + 900, T0, T0 + 901 + H))
        self.assertFalse(gv.paid_after_base(T0 + 899, T0, T0 + 1000))
        self.assertFalse(gv.paid_after_base(None, T0, T0 + 1000))

    def test_macos_26_with_the_base_arriving_says_nothing(self):
        mac = self.mac(base_until=T0 + 2 * H)
        verdict = self.analysis(mac, LATER, '26.4')['verdict']
        self.assertNotIn(verdict['code'], ('not_eligible',))
        self.assertNotIn('base_macos27', verdict['reasons'])
        reason = (verdict.get('outside') or {}).get('reason')
        self.assertNotIn(reason, ('base-macos27', 'base-app-attest'))
        # Two epochs late is still too early to say.
        early = T0 + 600 + OFFSET + gv.SETTLE_LAG_SECONDS
        verdict = self.analysis(self.mac(), early, '26.4')['verdict']
        self.assertNotIn('base_macos27', verdict['reasons'])

    def test_macos_27_with_app_attest_falls_through_to_the_usual_verdict(self):
        state = raw(LATER, path='app_attest', reason='app_attest_verified')
        verdict = self.analysis(self.mac(), LATER, '27.0', state)['verdict']
        self.assertEqual(verdict['code'], 'not_eligible')
        self.assertEqual(verdict['reasons'], ['epochs_missed'])
        self.assertIsNone(verdict['outside'])

    def test_macos_27_without_app_attest_is_the_darkbloom_check(self):
        for state in (raw(LATER, path='legacy'), raw(LATER, path='app_attest_pending', reason='x'),
                      raw(LATER, path=None, reason=None, attest='is_supported_false')):  # fmt: skip
            with self.subTest(auth=state['trust']['authorization']):
                verdict = self.analysis(self.mac(), LATER, '27.1', state)['verdict']
                self.assertIn('base_app_attest', verdict['reasons'])
                outside = verdict['outside']
                self.assertEqual(
                    (outside['reason'], outside['code'], outside['reasonWord'], outside['osMajor']),
                    ('base-app-attest', 'base-app-attest', 'Darkbloom check', 27),
                )
                self.assertEqual(
                    outside['words'],
                    'Darkbloom hasn’t confirmed this Mac’s App Attest check yet, so it pays no '
                    'base reward. Request pay continues. Not BloomGauge.',
                )
                self.assertNotIn('Terminal', outside['words'])  # no commands for users
        # Nothing says App Attest is missing (an older Darkbloom): no line.
        state = raw(LATER, path=None, reason=None)
        state['trust']['authorization'] = {}
        verdict = self.analysis(self.mac(), LATER, '27.1', state)['verdict']
        self.assertIsNone(verdict['outside'])

    def test_an_unknown_macos_a_visible_broken_link_or_an_outage_come_first(self):
        # macOS unreadable, but Darkbloom says os_below_27.
        state = raw(LATER, attest='os_below_27')
        verdict = self.analysis(self.mac(), LATER, None, state)['verdict']
        self.assertEqual(verdict['outside']['reason'], 'base-macos27')
        self.assertIn('on an older macOS', verdict['outside']['words'])
        self.assertIsNone(verdict['outside']['osMajor'])
        # Neither: nothing.
        self.assertIsNone(self.analysis(self.mac(), LATER, None)['verdict']['outside'])
        # Memory pressure explains the missing base: not Darkbloom's rule.
        state = raw(LATER)
        state['system'] = {'memory_pressure': 0.95}
        verdict = self.analysis(self.mac(), LATER, '26.4', state)['verdict']
        self.assertEqual(verdict['link'], 'memory_pressure')
        self.assertNotIn('base_macos27', verdict['reasons'])
        # A Darkbloom outage is the line while it lasts.
        mac = self.mac()
        outage = {'scope': 'network', 'since': T0}
        verdict = mac.verdict(LATER, raw=raw(LATER), macos='26.4', outage=outage).current(LATER)
        self.assertEqual(verdict['outside']['reason'], 'network-outage')

    def test_the_macos_reading_is_cached_and_wired_into_the_context(self):
        calls = []

        def read():
            calls.append(1)
            return {'version': '26.4', 'build': 'b', 'extra': None}

        gv._MACOS.update(at=None, reading=None)
        self.addCleanup(gv._MACOS.update, at=None, reading=None)
        with patch('guardian_release_guard.read_macos', read):
            self.assertEqual(gv.macos_now(1000)['version'], '26.4')
            gv.macos_now(1000 + gv.MACOS_READ_SECONDS - 1)
            self.assertEqual(len(calls), 1)
            gv.macos_now(1000 + gv.MACOS_READ_SECONDS)
            self.assertEqual(len(calls), 2)
            collector = type('C', (), {'account': 'a', 'home': None, 'optimizer': None})()
            ctx = gv.collector_context(collector, 1000 + gv.MACOS_READ_SECONDS)
            self.assertEqual(ctx['macos']['version'], '26.4')


def main_reader():
    """BK Main's verdict.outside reader (native/macos27.py at b56-phone-overview ed9cc51), read
    from git without merging it, or None where that commit isn't available."""
    try:
        source = subprocess.run(
            ['git', 'show', 'ed9cc51:native/macos27.py'],
            cwd=pathlib.Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if source.returncode != 0 or 'def outside_code' not in source.stdout:
        return None
    module = types.ModuleType('bk_main_macos27')
    exec(compile(source.stdout, 'ed9cc51:native/macos27.py', 'exec'), module.__dict__)
    return module


class MainReader(unittest.TestCase):
    def test_bk_main_s_reader_parses_this_payload(self):
        reader = main_reader()
        if reader is None:
            self.skipTest('BK Main ed9cc51 not in this repository')
        case = Outside()
        case.addCleanup = self.addCleanup
        verdict = case.analysis(case.mac(), LATER, '26.4')['verdict']
        self.assertEqual(reader.outside_code(verdict), 'base-macos27')
        self.assertEqual(reader.status_reason(verdict, enabled=True), reader.STATUS_REASON)
        self.assertIsNone(reader.status_reason(verdict, enabled=False))
        state = raw(LATER, path='legacy')
        verdict = case.analysis(case.mac(), LATER, '27.1', state)['verdict']
        self.assertEqual(reader.outside_code(verdict), 'base-app-attest')
        self.assertEqual(reader.status_reason(verdict, enabled=True), reader.APP_ATTEST_REASON)


class NoRestart(unittest.TestCase):
    """A macOS 26 Mac whose base stopped: over a simulated hour, no restart, test request or
    notice from the stall ladder (B23 included) or from G11."""

    def test_b23_stands_down_on_the_verdict_s_flag(self):
        """With every bit of B23's evidence (3 missed epochs, a failed test request, the model
        loaded), its restart goes out without the flag and never with it."""
        case = tsr.LostBaseTests()
        now = case.NOW
        self.assertEqual(case.lost()['step'], 'restart')
        for flag in sr.BASE_OUTSIDE_REASONS:
            signal = tsr.lost_signal(now, reasons=['epochs_missed', flag])
            self.assertIsNone(case.lost(signal=signal), flag)
            # After a restart in the spell: no held steps and no notice either.
            done = [{'at': now + 5, 'step': 'restart', 'model': 'gemma'}]
            later = now + 40 * M
            signal = tsr.lost_signal(later, reasons=['epochs_missed', flag])
            self.assertIsNone(case.lost(later, signal=signal, attempts=done), flag)

    def test_the_ladder_neither_restarts_nor_tests_nor_tells_over_an_hour(self):
        """LostBaseControlTests' Sep 30 night (StallControl on a stand-in optimizer), with the
        verdict's base_macos27 flag: ticked every minute for an hour."""
        case = tsr.LostBaseControlTests

        def hour(signal):
            case.setUp(self)
            self.addCleanup(self.h.close)  # this hour's own history
            self.signal = signal
            c = case.control(self)
            for now in range(tsr.T0 + 15 * M, tsr.T0 + 75 * M, M):  # that night's clock
                case.tick(self, c, now)
            return c

        # The control: the same night without the flag gets B23's restart (never confirmed by a
        # switch preflight here, so it counts as one that couldn't start) and its notice.
        hour({})
        self.assertTrue(self.o.dispatch_stall_restart.called)
        self.assertIn('stall-hold', case.kinds(self))
        c = hour({'reasons': ['epochs_missed', 'base_macos27']})
        self.o.dispatch_stall_restart.assert_not_called()
        c.start_nudge.assert_not_called()
        self.assertEqual(case.kinds(self), [])

    def test_g11_neither_restarts_nor_tests_nor_tells_over_an_hour(self):
        """G11 on Sep 30's lost-eligibility evidence (busy peers, a test request with no job):
        a restart without the flag; with it, ready_idle and only waits for an hour."""

        def lost_at(now, flag=True):
            reasons = ['epochs_missed'] + (['base_macos27'] if flag else [])
            return tgp.put(
                tgp.earning(now),
                verdict__code='not_eligible',
                verdict__link='unknown',
                verdict__missedEpochs=3,
                verdict__lastJobAt=tgp.NOW - 20 * M,
                verdict__lastBaseAt=tgp.NOW - 20 * M,
                verdict__reasons=reasons,
                verdict__peers={'busy': True, 'quietSeconds': now - tgp.NOW + 25 * M},
                stall__lastProbeAt=tgp.NOW - 6 * M,
            )

        self.assertEqual(tgp.step(lost_at(tgp.NOW, flag=False))[0]['action'], 'restart')
        mac = tgp.Mac()
        actions = set()
        for now in range(int(tgp.NOW), int(tgp.NOW + H), 15):
            inputs = lost_at(now)
            inputs['verdict']['at'] = now - 20
            d = mac(inputs)
            actions.add(d['action'])
            self.assertEqual(mac.args['health']['state'], 'ready_idle')
            self.assertEqual(mac.args['health']['sub'], 'base_macos27')
        self.assertFalse(actions & {'restart', 'start', 'switch', 'bootstrap', 'probe', 'notify',
                                    'reload', 'purge_reload'}, actions)  # fmt: skip

    def test_g11_still_names_a_visible_broken_link(self):
        for link in ('trust', 'model_not_loaded'):
            i = tgp.put(
                tgp.earning(),
                verdict__code='not_eligible',
                verdict__link=link,
                verdict__reasons=['epochs_missed', 'base_macos27'],
                local__warm=[],
            )
            health = gsp.assess({'run': True}, copy.deepcopy(i), tgp.NOW)
            self.assertEqual(health['state'], 'not_eligible')
        # The runtime the network doesn't verify is a link of its own too.
        i = tgp.put(tgp.earning(), verdict__code='not_eligible', verdict__link='unknown',
                    verdict__reasons=['epochs_missed', 'base_macos27'],
                    network__runtimeVerified=False)  # fmt: skip
        self.assertEqual(gsp.assess({'run': True}, i, tgp.NOW)['link'], 'runtime')

    def test_g11_s_input_carries_the_flag_from_the_verdict(self):
        result = {'verdict': {'code': 'not_eligible', 'reasons': ['epochs_missed', 'base_macos27']}}
        self.assertIn('base_macos27', guardian_shadow.verdict_input(result)['reasons'])
        self.assertEqual(set(gsp.BASE_OUTSIDE_REASONS), set(sr.BASE_OUTSIDE_REASONS))
        self.assertEqual(set(gv.BASE_OUTSIDE_FLAGS.values()), set(sr.BASE_OUTSIDE_REASONS))


if __name__ == '__main__':
    unittest.main()
