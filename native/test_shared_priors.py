"""Shared starting curves and pay summaries (optimizer redesign Phase 3)."""

import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock

import demand_curves as curves
import pay_sharing as sharing
import shared_priors
import test_support_reports as base
from test_demand_curves import NOW, history, signal

PRIOR = {'qwen-big': {'level': 0.30, 'exponent': 0.6, 'range': (0.7, 1.3)}}


class SharedPriorFileTests(unittest.TestCase):
    def test_bundled_file_parses(self):
        loaded = shared_priors.load()
        self.assertTrue(loaded)
        for curve in loaded.values():
            self.assertTrue(0 < curve['level'] < 5 and 0 <= curve['exponent'] <= 2)

    def test_malformed_entries_and_files_are_ignored(self):
        good = {'level': 0.1, 'exponent': 0.5, 'range': [0.8, 1.2]}
        data = {
            'schema': 1,
            'models': {
                'ok': good,
                'nan': {**good, 'level': float('nan')},
                'huge': {**good, 'level': 50},
                'bad-range': {**good, 'range': [2, 1]},
                '': good,
                'no-range': {**good, 'range': None},
            },
        }
        self.assertEqual(set(shared_priors.parse(data)), {'ok', 'no-range'})
        self.assertEqual(shared_priors.parse({'schema': 2, 'models': {'ok': good}}), {})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'p.json'
            path.write_text('{not json')
            self.assertEqual(shared_priors.load(path), {})


class HardwareMatchTests(unittest.TestCase):
    CURVE = {'level': 0.1, 'exponent': 0.5, 'range': [0.8, 1.2]}

    def test_own_class_curve_wins_and_other_hardware_is_flagged(self):
        data = {
            'schema': 1,
            'models': {
                'gemma': {**self.CURVE, 'hardware': ['M5 Pro|33-64', 'M1 Max|33-64']},
                'qwen': {**self.CURVE, 'hardware': ['M5 Pro|33-64']},
            },
            'byHardware': {'M1 Max|33-64': {'gemma': {**self.CURVE, 'level': 0.2}}},
        }
        m1 = shared_priors.parse(data, 'M1 Max|33-64')
        self.assertEqual((m1['gemma']['level'], m1['gemma']['sameHardware']), (0.2, True))
        self.assertFalse(m1['qwen']['sameHardware'])
        m3 = shared_priors.parse(data, 'M3 Ultra|over-128')
        self.assertEqual(m3['gemma']['level'], 0.1)
        self.assertFalse(m3['gemma']['sameHardware'])
        self.assertTrue(shared_priors.parse(data)['qwen']['sameHardware'])

    def test_other_hardware_widens_a_never_run_range(self):
        same = {'qwen-big': {**PRIOR['qwen-big'], 'sameHardware': True}}
        other = {'qwen-big': {**PRIOR['qwen-big'], 'sameHardware': False}}
        a = curves.build({}, {}, {'qwen-big': signal(2, 1)}, None, NOW, same)['qwen-big']
        b = curves.build({}, {}, {'qwen-big': signal(2, 1)}, None, NOW, other)['qwen-big']
        self.assertAlmostEqual(a['usdPerHour'], b['usdPerHour'])
        self.assertLess(b['lower'], a['lower'])
        self.assertGreater(b['upper'], a['upper'])

    def test_build_priors_merges_summaries_by_hardware(self):
        import build_priors

        base = {
            'gemma': {
                'level': 0.16,
                'exponent': 0.6,
                'range': [0.8, 1.2],
                'hours': 200,
                'periods': 400,
                'macs': 1,
                'hardware': ['M5 Pro|33-64'],
            }
        }
        other = [
            {
                'gemma': {
                    'level': 0.06,
                    'exponent': 0.6,
                    'range': [0.7, 1.3],
                    'hours': 50,
                    'periods': 100,
                    'macs': 1,
                    'hardware': ['M1 Max|33-64'],
                }
            }
        ]
        merged = build_priors.merge(base, other)['gemma']
        self.assertAlmostEqual(merged['level'], 0.16)  # warm-hour-weighted median
        self.assertEqual(
            (merged['macs'], merged['hardware']), (2, ['M1 Max|33-64', 'M5 Pro|33-64'])
        )
        classes = build_priors.by_hardware(base, other)
        self.assertEqual(classes['M1 Max|33-64']['gemma']['level'], 0.06)
        self.assertEqual(classes['M5 Pro|33-64']['gemma']['level'], 0.16)

    def test_opt_in_summaries_cannot_steer_or_invent_curves(self):
        import build_priors

        base = {
            'gemma': {
                'level': 0.16,
                'exponent': 0.6,
                'range': [0.8, 1.2],
                'hours': 30,
                'periods': 60,
                'macs': 1,
                'hardware': ['M5 Pro|33-64'],
            }
        }
        curve = lambda level, hours=150, **k: {
            'level': level,
            'exponent': 0.6,
            'range': None,
            'hours': hours,
            'periods': 10,
            'hardware': ['M1|up-to-16'],
            **k,
        }
        # Two senders claiming huge pay and 150 h each: capped at a day each, and the median holds.
        loud = [{'gemma': curve(4.0)}, {'gemma': curve(4.5)}, {'gemma': curve(0.15, 20)}]
        cleaned, dropped = build_priors.clean(
            loud + [{'gemma': curve(float('nan'))}, {'made-up': curve(0.2)}, {'gemma': curve(9.0)}],
            {'gemma'},
        )
        self.assertEqual(sorted(dropped), ['gemma', 'gemma', 'made-up'])
        self.assertTrue(all(c['hours'] <= 24 for s in cleaned for c in s.values()))
        self.assertLess(build_priors.merge(base, cleaned[:1] + cleaned[2:3])['gemma']['level'], 0.2)
        # A model only opt-ins report needs three Macs.
        solo = build_priors.clean([{'qwen': curve(0.3)}, {'qwen': curve(0.3)}], {'qwen'})[0]
        self.assertNotIn('qwen', build_priors.merge({}, solo))
        self.assertIn(
            'qwen',
            build_priors.merge({}, solo + build_priors.clean([{'qwen': curve(0.3)}], {'qwen'})[0]),
        )
        self.assertIn(
            'No model moved',
            build_priors.compare(
                {'gemma': {'level': 0.16, 'exponent': 0.6}},
                {'gemma': {'level': 0.17, 'exponent': 0.6}},
            ),
        )

    CLASS = 'M5 Pro|33-64'

    def curve(self, level=0.2, hours=20):
        return {
            'level': level,
            'exponent': 0.6,
            'range': None,
            'hours': hours,
            'periods': 40,
            'hardware': [self.CLASS],
        }

    def test_build_priors_caps_heavy_macs_instead_of_dropping_them(self):
        """C3: the app sends raw warm hours over 30 days (up to 720); the builder dropped any
        Mac above 168 of them, so the Macs that earn most were left out of the pool."""
        import build_priors

        heavy = [{'gemma': self.curve(hours=h)} for h in (169, 400, 720, 744)]
        cleaned, dropped = build_priors.clean(heavy, {'gemma'})
        self.assertEqual(dropped, [])
        self.assertEqual([s['gemma']['hours'] for s in cleaned], [24] * 4)
        # More hours than the window holds (or none) is still a malformed summary.
        cleaned, dropped = build_priors.clean(
            [{'gemma': self.curve(hours=h)} for h in (745, 0, -3, float('inf'))], {'gemma'}
        )
        self.assertEqual((cleaned, dropped), ([{}, {}, {}, {}], ['gemma'] * 4))

    def test_build_priors_keeps_a_level_of_zero(self):
        """C3: the site accepts a level of 0 to 5 and the builder only 0 to 5 exclusive of 0, so a
        Mac that reported nothing earned was dropped. It counts in the warm-hour-weighted median;
        one Mac's dead model alone is not a prior."""
        import build_priors

        cleaned, dropped = build_priors.clean(
            [{'qwen': self.curve(0)}, {'qwen': self.curve(0)}, {'qwen': self.curve(0.3)}],
            {'qwen'},
        )
        self.assertEqual(dropped, [])
        pooled = build_priors.merge({}, cleaned)['qwen']
        self.assertEqual((pooled['level'], pooled['macs']), (0, 3))
        # Without the zero-pay Macs the same pool read 0.3.
        self.assertEqual(build_priors.merge({}, cleaned[2:] * 3)['qwen']['level'], 0.3)
        # This Mac and one sender both at zero: two Macs are not enough to call a model dead.
        base = {'qwen': {**self.curve(0), 'macs': 1}}
        self.assertNotIn('qwen', build_priors.merge(base, cleaned[:1]))
        self.assertIn('qwen', build_priors.merge(base, cleaned[:2]))
        # A level above the cap or below zero is still malformed.
        self.assertFalse(build_priors.valid_curve(self.curve(-0.01)))
        self.assertFalse(build_priors.valid_curve(self.curve(5.01)))

    def test_build_priors_says_which_minutes_each_source_counted(self):
        import build_priors

        self.assertEqual(build_priors.DARK_BASIS['andrew'], 'all warm minutes')
        self.assertIn('not reported', build_priors.DARK_BASIS['optInMacs'])


class V1FieldTests(unittest.TestCase):
    """Strategy Lab's v1 file (Oct 3): optional thin / macs / pressureSpan per curve, unknown
    fields ignored, malformed optional fields dropped (never the curve)."""

    CURVE = {'level': 0.1, 'exponent': 0.5, 'range': [0.8, 1.2]}

    def data(self, **extra):
        return {
            'schema': 1,
            'method': 'pressure-curve-v1',
            'models': {
                'gemma': {
                    **self.CURVE,
                    'hardware': ['M5 Pro|33-64', 'M4 Pro|33-64'],
                    'macs': 300,
                    'pressureSpan': [0.07, 1.3],
                    'source': 'public',
                    'levelCI': [0.09, 0.11],
                    'thin': False,
                },
                'solo': {**self.CURVE, 'hardware': ['M5 Pro|33-64'], 'thin': True, 'macs': 1},
            },
            'byHardware': {
                'M4 Pro|33-64': {
                    'gemma': {**self.CURVE, 'level': 0.2, 'thin': True, 'macs': 3, **extra}
                }
            },
            'macsByHardware': {'M4 Pro|33-64': 3},
            'sources': {'public': 'poll', 'keptFromOld': ['solo'], 'since': 0},
        }

    def test_fields_are_read_and_unknown_ones_ignored(self):
        m4 = shared_priors.parse(self.data(), 'M4 Pro|33-64')
        self.assertEqual(
            (m4['gemma']['level'], m4['gemma']['thin'], m4['gemma']['macs']), (0.2, True, 3)
        )
        self.assertTrue(m4['gemma']['sameHardware'])
        self.assertNotIn('source', m4['gemma'])
        # A class with no curve of its own gets the pooled one: "other Macs", with its span.
        m1 = shared_priors.parse(self.data(), 'M1 Max|33-64')
        self.assertFalse(m1['gemma']['sameHardware'])
        self.assertEqual(m1['gemma']['pressureSpan'], (0.07, 1.3))
        self.assertFalse(m1['gemma']['thin'])

    def test_a_pooled_curve_is_like_yours_only_when_measured_on_this_class_alone(self):
        # gemma's pooled curve lists M5 Pro among several classes: other Macs. 'solo' was
        # measured on M5 Pro alone: Macs like yours.
        m5 = shared_priors.parse(self.data(), 'M5 Pro|33-64')
        self.assertFalse(m5['gemma']['sameHardware'])
        self.assertTrue(m5['solo']['sameHardware'])
        self.assertTrue(m5['solo']['thin'])
        bad = self.data()
        bad['models']['gemma']['hardware'] = [{'x': 1}, ['y']]
        self.assertFalse(shared_priors.parse(bad, 'M5 Pro|33-64')['gemma']['sameHardware'])

    def test_malformed_optional_fields_are_dropped_not_the_curve(self):
        for extra, field, expected in (
            ({'thin': 'yes'}, 'thin', True),
            ({'thin': None}, 'thin', True),
            ({'paysRarely': 1}, 'paysRarely', True),
            ({'paysRarely': False}, 'paysRarely', False),
            ({'macs': -1}, 'macs', None),
            ({'macs': 2.5}, 'macs', None),
            ({'pressureSpan': [2, 1]}, 'pressureSpan', None),
            ({'pressureSpan': [0, float('nan')]}, 'pressureSpan', None),
            ({'pressureSpan': 'wide'}, 'pressureSpan', None),
            ({'days': 3}, 'days', 3),
            ({'days': 0}, 'days', None),
            ({'days': 2.5}, 'days', None),
        ):
            data = self.data(**extra)
            curve = shared_priors.parse(data, 'M4 Pro|33-64')['gemma']
            self.assertEqual(curve['level'], 0.2, extra)
            self.assertEqual(curve[field], expected, extra)
        # A malformed core field still means no curve.
        data = self.data(level=float('inf'))
        self.assertEqual(shared_priors.parse(data, 'M4 Pro|33-64')['gemma']['level'], 0.1)

    def test_what_the_app_shows_is_this_class_curves_only(self):
        # Strategy Lab, Oct 3: never the all-hardware curve for display or ranking.
        path = Path(tempfile.mkdtemp()) / 'p.json'
        path.write_text(json.dumps(self.data()))
        m4 = shared_priors.class_curves('M4 Pro|33-64', path)
        self.assertEqual(set(m4), {'gemma'})
        self.assertEqual(m4['gemma']['level'], 0.2)
        # M5 Pro: 'solo' was measured on M5 Pro alone; the pooled gemma curve is left out.
        self.assertEqual(set(shared_priors.class_curves('M5 Pro|33-64', path)), {'solo'})
        self.assertEqual(shared_priors.class_curves('M1 Max|33-64', path), {})
        self.assertEqual(shared_priors.class_curves(None, path), {})
        self.assertEqual(shared_priors.class_curves('', path), {})
        # load() still has them (development backtest).
        self.assertIn('gemma', shared_priors.load(path, 'M1 Max|33-64'))

    def test_the_v1_file_parses_for_every_class_it_lists(self):
        # The bundled file, whichever version ships: every class gets curves, and macs() reads.
        data = json.loads(shared_priors.PATH.read_text())
        for hardware in data.get('byHardware', {}):
            curves_here = shared_priors.parse(data, hardware)
            self.assertTrue(curves_here, hardware)
            self.assertTrue(any(c['sameHardware'] for c in curves_here.values()), hardware)


class SharedCurveTests(unittest.TestCase):
    def test_new_mac_with_no_history_still_predicts_from_shared_curves(self):
        self.assertEqual(curves.build({}, {}, {'qwen-big': signal(2, 1)}, None, NOW), {})
        row = curves.build(
            {}, {}, {'qwen-big': signal(2, 1), 'other': signal(1, 1)}, None, NOW, PRIOR
        )
        self.assertEqual(row['qwen-big']['basis'], 'shared')
        # Not serving: this Mac would be one more warm provider, so pressure 2/(1+1).
        self.assertAlmostEqual(row['qwen-big']['usdPerHour'], 0.30 * (1.01**0.6), places=6)
        self.assertLess(row['qwen-big']['lower'], row['qwen-big']['usdPerHour'] * 0.7 * 0.85 + 1e-9)
        self.assertEqual(row['other']['basis'], 'prior')

    def test_thin_or_out_of_span_shared_curves_widen_a_never_run_range(self):
        def run(**k):
            prior = {'qwen-big': {**PRIOR['qwen-big'], 'sameHardware': True, **k}}
            return curves.build({}, {}, {'qwen-big': signal(2, 1)}, None, NOW, prior)['qwen-big']

        plain, thin = run(), run(thin=True)
        # The row says whose curve it is, for the Models screen's label.
        self.assertEqual(
            (plain['basis'], plain['sameHardware'], plain['thin'], plain['paysRarely']),
            ('shared', True, False, False),
        )
        self.assertEqual((thin['sameHardware'], thin['thin']), (True, True))
        self.assertTrue(run(paysRarely=True)['paysRarely'])
        self.assertFalse(run(sameHardware=False)['sameHardware'])
        self.assertAlmostEqual(plain['usdPerHour'], thin['usdPerHour'])
        self.assertAlmostEqual(thin['lower'], plain['lower'] * curves.THIN_WIDEN[0])
        self.assertAlmostEqual(thin['upper'], plain['upper'] * curves.THIN_WIDEN[1])
        # Pressure 1 (2 requests, this Mac would be the second warm provider).
        inside = run(pressureSpan=(0.05, 1.5))
        outside = run(pressureSpan=(0.05, 0.3))
        self.assertAlmostEqual(inside['upper'], plain['upper'])
        self.assertFalse(inside['extrapolated'])
        self.assertTrue(outside['extrapolated'])
        self.assertGreater(outside['upper'], plain['upper'])
        self.assertLess(outside['lower'], plain['lower'])
        self.assertAlmostEqual(outside['usdPerHour'], plain['usdPerHour'])

    def test_thin_flag_never_moves_a_model_with_own_history(self):
        start = NOW - 6 * 86400
        busy, net = history([0.5, 1.0, 1.5], lambda p: 0.05 * p, start, days=6)
        evidence, network = {'qwen-big': busy}, {'qwen-big': net}
        signals = {'qwen-big': signal(2, 1)}
        same = {'qwen-big': {**PRIOR['qwen-big'], 'sameHardware': True}}
        thin = {'qwen-big': {**same['qwen-big'], 'thin': True, 'pressureSpan': (0.05, 0.1)}}
        a = curves.build(evidence, network, signals, None, NOW, same)['qwen-big']
        b = curves.build(evidence, network, signals, None, NOW, thin)['qwen-big']
        self.assertEqual(a['basis'], 'measured')
        self.assertNotIn('thin', a)
        self.assertEqual(a, b)

    def test_shared_curve_pulls_a_thin_model_and_own_data_wins_with_hours(self):
        start = NOW - 6 * 86400
        busy, net = history([0.5, 1.0, 1.5], lambda p: 0.05 * p, start, days=6)
        thin, thin_net = history([1.0], lambda p: 0.05, start, days=1)
        evidence = {'gemma': busy, 'qwen-big': thin}
        network = {'gemma': net, 'qwen-big': thin_net}
        signals = {'gemma': signal(1, 1), 'qwen-big': signal(2, 1)}
        plain = curves.build(evidence, network, signals, 'gemma', NOW)['qwen-big']['usdPerHour']
        pulled = curves.build(evidence, network, signals, 'gemma', NOW, PRIOR)['qwen-big'][
            'usdPerHour'
        ]
        self.assertGreater(pulled, plain)
        lots, lots_net = history([1.0], lambda p: 0.05, start, days=6)
        evidence['qwen-big'], network['qwen-big'] = lots, lots_net
        heavy = curves.build(evidence, network, signals, 'gemma', NOW, PRIOR)['qwen-big'][
            'usdPerHour'
        ]
        self.assertLess(heavy, pulled)

    def test_summary_holds_only_the_curve_and_its_demand_bands(self):
        busy, net = history([0.5, 1.0, 1.5], lambda p: 0.05 * p, NOW - 6 * 86400, days=6)
        out = curves.summary(
            {'gemma': busy, 'thin': {'minutes': busy['minutes'][:30]}},
            {'gemma': net, 'thin': net},
            NOW,
        )
        self.assertEqual(set(out), {'gemma'})
        self.assertEqual(set(out['gemma']), {'level', 'exponent', 'range', 'hours', 'periods', 'bins'})


class FakeHistory:
    def __init__(self):
        self.data = {}

    def cache(self, key, data=None):
        if data is not None:
            self.data[key] = json.loads(json.dumps(data))
            return data
        return self.data.get(key)


class PaySharingTests(unittest.TestCase):
    def setUp(self):
        self.clock = 1790000000
        self.calls = []
        self.code = {'POST': 200, 'DELETE': 204}
        usage = Mock(version='1.36.37')
        usage.metadata.return_value = {'chipFamily': 'M5 Pro', 'memoryBand': '33-64', 'osMajor': 26}
        self.collector = Mock(history=FakeHistory(), usage=usage)
        self.share = sharing.PaySharing(
            self.collector,
            transport=self.transport,
            now=lambda: self.clock,
            darkbloom_version=lambda: None,  # not this Mac's own ~/.darkbloom (a provider there adds the key)
            curves_source=lambda now: {
                'gemma': {
                    'level': 0.16,
                    'exponent': 0.6,
                    'range': [0.8, 1.2],
                    'hours': 200,
                    'periods': 400,
                }
            },
        )

    def transport(self, method, url, body, headers, timeout):
        self.calls.append((method, json.loads(body), headers['Authorization']))
        return self.code[method]

    def test_nothing_before_a_choice_then_only_curves_and_hardware_class(self):
        self.assertFalse(self.share.status()['on'])
        self.share.tick()
        self.assertEqual(self.calls, [])
        # On (the switch here; setup's Agree or the quiet ask alike): the tick sends.
        self.assertTrue(self.share.action({'enabled': True})['on'])
        self.assertEqual(self.calls, [])
        self.share.tick()
        method, body, auth = self.calls[0]
        self.assertEqual(method, 'POST')
        self.assertEqual(
            set(body), {'schema', 'id', 'appVersion', 'chipFamily', 'memoryBand', 'models'}
        )
        self.assertEqual(
            (body['chipFamily'], body['memoryBand'], body['appVersion']),
            ('M5 Pro', '33-64', '1.36.37'),
        )
        self.assertNotIn('account', json.dumps(body))
        self.assertRegex(auth, r'^Bearer [0-9a-f]{64}$')

    def test_weekly_refresh_and_six_hour_retry(self):
        self.share.action({'enabled': True})
        self.share.tick()
        self.clock += 6 * 86400
        self.share.tick()
        self.assertEqual(len(self.calls), 1)
        self.clock += 86400
        self.code['POST'] = 503
        self.share.tick()
        self.share.tick()
        self.assertEqual(len(self.calls), 2)
        self.clock += 6 * 3600
        self.code['POST'] = 200
        self.share.tick()
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(self.calls[2][1]['id'], self.calls[0][1]['id'])

    def test_turning_off_is_off_at_once_and_the_deletion_is_retried(self):
        # Off always works, offline too (review of eb61fd7): the website's copy is deleted when
        # it answers, from the tick every six hours, and only then is the ID forgotten.
        self.share.action({'enabled': True})
        self.code['POST'] = 503
        self.share.tick()  # tried: the website may have a copy
        ident = self.calls[0][1]['id']
        self.code['DELETE'] = 500
        with self.assertLogs('bloom.pay_sharing', 'WARNING'):
            self.assertFalse(self.share.action({'enabled': False})['on'])
        self.assertFalse(self.share.status()['on'])
        self.assertEqual([c[0] for c in self.calls], ['POST', 'DELETE'])
        self.code['DELETE'] = 204
        self.clock += sharing.RETRY_AFTER
        self.share.tick()
        self.assertEqual(self.calls[-1][:2], ('DELETE', {'schema': 1, 'id': ident}))
        self.assertFalse(sharing.deleting(self.collector.history.cache(sharing.CACHE_KEY)))
        self.assertEqual(self.share.choice(), 'off')

    def test_phone_and_bad_input_are_refused(self):
        with self.assertRaises(sharing.SharingError):
            self.share.action({'enabled': True}, remote=True)
        for bad in ({'enabled': 'yes'}, {}, {'enabled': True, 'x': 1}):
            with self.assertRaises(ValueError):
                self.share.action(bad)
        self.assertEqual(self.calls, [])


class PaySharingHTTPTests(unittest.TestCase):
    setUp = base.SupportHTTPTests.setUp
    tearDown = base.SupportHTTPTests.tearDown

    def test_status_and_the_switch_over_http(self):
        self.collector.pay_sharing.enabled = True  # this collector is built as a setup preview
        self.collector.pay_sharing.network_enabled = True
        self.collector.pay_sharing.transport = lambda *a: 200
        url = f'http://127.0.0.1:{self.local.server_port}/api/pay-sharing'
        with urllib.request.urlopen(url, timeout=3) as r:
            self.assertFalse(json.load(r)['on'])
        request = urllib.request.Request(
            url,
            data=b'{"enabled":true}',
            headers={'Content-Type': 'application/json', 'X-Bloom-Action': 'pay-sharing'},
        )
        with urllib.request.urlopen(request, timeout=10) as r:
            self.assertTrue(json.load(r)['on'])
        bad = urllib.request.Request(
            url, data=b'{"enabled":true}', headers={'Content-Type': 'application/json'}
        )
        with self.assertRaises(urllib.error.HTTPError) as result:
            urllib.request.urlopen(bad, timeout=3)
        self.assertEqual(result.exception.code, 403)


if __name__ == '__main__':
    unittest.main()
