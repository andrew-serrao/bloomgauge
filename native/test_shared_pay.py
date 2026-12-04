import json
import unittest

import shared_pay as sp
import test_remote

HOUR = 3600
H = 1793000000 // HOUR * HOUR


def body(types=None, min_macs=5, schema=1):
    if types is None:
        types = {'M5 Pro|48': {'gemma-4-31b': [[H, 5, 0.0068, 2.5], [H - HOUR, 6, 0.01, 3.0]]}}
    return json.dumps(
        {'schema': schema, 'generatedAt': H, 'minMacs': min_macs, 'types': types}
    ).encode()


class Cache:
    def __init__(self, saved=None):
        self.saved = {} if saved is None else saved

    def cache(self, key, data=None):
        if data is not None:
            self.saved[key] = data
            return data
        return self.saved.get(key)


class CellTests(unittest.TestCase):
    def test_chip_and_exact_memory(self):
        self.assertEqual(sp.cell_of({'chip': 'Apple M5 Pro', 'memoryTotalGB': 48.0}), 'M5 Pro|48')
        self.assertEqual(sp.cell_of({'chip': 'Apple M4', 'memoryTotalGB': 15.9}), 'M4|16')

    def test_unread_or_odd_hardware_is_none(self):
        self.assertIsNone(sp.cell_of(None))
        self.assertIsNone(sp.cell_of({'chip': 'Apple M5 Pro'}))
        self.assertIsNone(sp.cell_of({'chip': 'Intel', 'memoryTotalGB': 16}))


class ParseTests(unittest.TestCase):
    def test_rows_by_type_model_and_hour(self):
        out = sp.parse(body())
        self.assertEqual(out['M5 Pro|48']['gemma-4-31b'][H], (0.0068, 5, 2.5))
        self.assertEqual(out['M5 Pro|48']['gemma-4-31b'][H - HOUR], (0.01, 6, 3.0))

    def test_not_the_file(self):
        self.assertIsNone(sp.parse(b'nope'))
        self.assertIsNone(sp.parse(body(schema=2)))
        self.assertIsNone(sp.parse(body(min_macs=2)))

    def test_rows_that_dont_fit_are_left_out(self):
        rows = [
            [H, 4, 0.01, 1],
            [H + 1, 5, 0.01, 1],
            [H, 5, -1, 1],
            [H, 5, 0.01, 0],
            [H, 5, 'x', 1],
            [H, 5, 0.01],
        ]
        out = sp.parse(body({'M5 Pro|48': {'m': rows}, 'bad cell': {'m': [[H, 5, 0.01, 1]]}}))
        self.assertEqual(out, {})


def with_chips(chips, floor=3):
    data = json.loads(body())
    data.update(chips=chips, chipMinMacs=floor)
    return json.dumps(data).encode()


class ChipTests(unittest.TestCase):
    CHIPS = {'M5 Pro': {'gemma-4-31b': [[H, 9, 0.02, 7.0], [H + HOUR, 3, 0.03, 2.0]]}}

    def test_chip_groups_of_3_beside_the_types(self):
        out = sp.parse(with_chips(self.CHIPS))
        self.assertEqual(out['M5 Pro']['gemma-4-31b'][H + HOUR], (0.03, 3, 2.0))
        self.assertEqual(out['M5 Pro|48']['gemma-4-31b'][H], (0.0068, 5, 2.5))

    def test_chips_under_a_floor_below_3_or_odd_rows_are_left_out(self):
        self.assertNotIn('M5 Pro', sp.parse(with_chips(self.CHIPS, floor=2)))
        odd = {'M5 Pro|48': {'m': [[H, 9, 0.01, 1]]}, 'M5 Pro': {'m': [[H, 2, 0.01, 1]]}}
        self.assertEqual(set(sp.parse(with_chips(odd))), {'M5 Pro|48'})

    def test_each_hour_from_the_exact_type_else_its_chip(self):
        s = sp.SharedPay(Cache(), transport=lambda etag: (200, with_chips(self.CHIPS), None))
        s.refresh()
        hours = s.hours('M5 Pro|48', 'gemma-4-31b')
        self.assertEqual(hours[H], (0.0068, 5, 2.5))
        self.assertEqual(hours[H + HOUR], (0.03, 3, 2.0))
        self.assertEqual(s.hours('M5 Pro|64', 'gemma-4-31b')[H], (0.02, 9, 7.0))
        self.assertEqual(s.hours('M4 Pro|48', 'gemma-4-31b'), {})


def with_spread(spread):
    data = json.loads(with_chips(ChipTests.CHIPS))
    data['spread'] = spread
    return json.dumps(data).encode()


class SpreadTests(unittest.TestCase):
    SPREAD = {
        'M5 Pro': {'gemma-4-31b': [2.7, 14, 95], 'few': [2.0, 4, 60], 'wide': [40.0, 9, 90]},
        'M5 Pro|48': {'gemma-4-31b': [2.0, 9, 90]},  # chips only
        'M4 Pro': {'odd': [2.0, 9], 'nan': ['x', 9, 90]},
    }

    def test_only_spreads_that_fit_are_kept(self):
        spread = {}
        sp.parse(with_spread(self.SPREAD), spread)
        self.assertEqual(spread, {'M5 Pro': {'gemma-4-31b': 2.7}})
        self.assertIsNotNone(sp.parse(with_spread('nope'), {}))  # a bad spread never costs the file

    def test_by_this_macs_chip_kept_across_restarts(self):
        cache = Cache()
        s = sp.SharedPay(cache, transport=lambda etag: (200, with_spread(self.SPREAD), '"s"'))
        s.refresh()
        self.assertEqual(s.spread('M5 Pro|48', 'gemma-4-31b'), 2.7)
        self.assertEqual(s.spread('M5 Pro|64', 'gemma-4-31b'), 2.7)
        self.assertIsNone(s.spread('M5 Pro|48', 'other'))
        self.assertIsNone(s.spread('M4 Pro|48', 'gemma-4-31b'))
        self.assertIsNone(s.spread(None, 'gemma-4-31b'))
        self.assertEqual(sp.SharedPay(cache).spread('M5 Pro|48', 'gemma-4-31b'), 2.7)
        s.transport = lambda etag: (200, body(), '"t"')  # a file without spreads drops them
        s.refresh()
        self.assertIsNone(s.spread('M5 Pro|48', 'gemma-4-31b'))


def with_range(rng):
    data = json.loads(with_chips(ChipTests.CHIPS))
    data['range'] = rng
    return json.dumps(data).encode()


class RangeTests(unittest.TestCase):
    RANGE = {
        'M5 Pro': {
            'gemma-4-31b': [0.089, 3.0, 12, 275],
            'few': [0.1, 3.0, 4, 60],  # under 5 Macs
            'above': [1.2, 3.0, 9, 90],  # misses the figure itself
            'tight': [0.95, 1.05, 9, 90],
            'odd': [0.1, 3.0, 9],
        },
        'M5 Pro|48': {'gemma-4-31b': [0.1, 3.0, 9, 90]},  # chips only
    }

    def test_only_ranges_that_fit_are_kept(self):
        self.assertEqual(sp.parse_range(with_range(self.RANGE)), {'M5 Pro': {'gemma-4-31b': (0.089, 3.0)}})
        self.assertEqual(sp.parse_range(with_range('nope')), {})
        self.assertEqual(sp.parse_range(b'not json'), {})

    def test_by_this_macs_chip_kept_across_restarts(self):
        cache = Cache()
        s = sp.SharedPay(cache, transport=lambda etag: (200, with_range(self.RANGE), '"r"'))
        s.refresh()
        self.assertEqual(s.range('M5 Pro|48', 'gemma-4-31b'), (0.089, 3.0))
        self.assertIsNone(s.range('M4 Pro|48', 'gemma-4-31b'))
        self.assertIsNone(s.range(None, 'gemma-4-31b'))
        self.assertEqual(sp.SharedPay(cache).range('M5 Pro|64', 'gemma-4-31b'), (0.089, 3.0))
        s.transport = lambda etag: (200, body(), '"t"')
        s.refresh()
        self.assertIsNone(s.range('M5 Pro|48', 'gemma-4-31b'))


def with_accuracy(accuracy):
    data = json.loads(with_chips(ChipTests.CHIPS))
    data['accuracy'] = accuracy
    return json.dumps(data).encode()


class AccuracyTests(unittest.TestCase):
    PICK = {'hit': 0.69, 'stay': 0.86, 'lost': 1.7, 'best': 8.2, 'macs': 8, 'hours': 100}
    RANGE = {'held': 0.63, 'macs': 7, 'hours': 132}
    FILE = {
        'since': H - 3 * 86400,
        'until': H,
        'minMacs': 5,
        'chipMinMacs': 3,
        'minHours': 40,
        'types': {
            'M5 Max|64': {'pick': PICK, 'range': {**RANGE, 'held': 1.5}},  # range doesn't fit
            'M5 Pro|64': {'pick': {**PICK, 'macs': 4}},  # under the type floor
            'bad cell': {'pick': PICK},
        },
        'chips': {
            'M5 Pro': {'pick': {**PICK, 'macs': 3}, 'range': RANGE},
            'M4 Pro': {'range': {**RANGE, 'hours': 39}},  # under 40 hours
        },
    }

    def test_only_scores_that_fit_are_kept(self):
        scores = {}
        sp.parse(with_accuracy(self.FILE), accuracy=scores)
        self.assertEqual(scores['types'], {'M5 Max|64': {'pick': self.PICK}})
        self.assertEqual(
            scores['chips'], {'M5 Pro': {'pick': {**self.PICK, 'macs': 3}, 'range': self.RANGE}}
        )
        for odd in ('nope', {**self.FILE, 'minMacs': 2}, {**self.FILE, 'minHours': 10}):
            scores = {}
            # a bad score never costs the file
            self.assertIsNotNone(sp.parse(with_accuracy(odd), accuracy=scores))
            self.assertEqual(scores, {})

    def test_this_macs_type_else_its_chip_kept_across_restarts(self):
        cache = Cache()
        s = sp.SharedPay(cache, transport=lambda etag: (200, with_accuracy(self.FILE), '"a"'))
        self.assertIsNone(s.accuracy('M5 Max|64'))  # no file yet
        s.refresh()
        mine = s.accuracy('M5 Max|64')
        self.assertEqual(
            (mine['scope'], mine['name'], mine['pick'], mine['range']),
            ('type', 'M5 Max|64', self.PICK, None),
        )
        self.assertEqual((mine['since'], mine['until']), (H - 3 * 86400, H))
        chip = s.accuracy('M5 Pro|48')
        self.assertEqual(
            (chip['scope'], chip['name'], chip['range']), ('chip', 'M5 Pro', self.RANGE)
        )
        self.assertEqual(s.accuracy('M3|8')['scope'], None)
        self.assertIsNone(s.accuracy(None))
        self.assertEqual(sp.SharedPay(cache).accuracy('M5 Pro|48'), chip)
        s.transport = lambda etag: (200, body(), '"t"')  # a file without scores drops them
        s.refresh()
        self.assertIsNone(s.accuracy('M5 Pro|48'))


def with_network(network):
    data = json.loads(with_chips(ChipTests.CHIPS))
    data['network'] = network
    return json.dumps(data).encode()


class NetworkTests(unittest.TestCase):
    NETWORK = {
        'hours': 24,
        'minMacs': 3,
        'solid': 40,
        'types': {'M5 Pro|48': [6, None], 'M5 Pro|64': [2, 4], 'M5 Pro|x': [9, 9], 'M4 Pro|48': [5.5, 'x']},
        'chips': {'M5 Pro': [12, 5], 'M4 Pro|48': [9, 9]},
    }

    def test_counts_that_fit_are_kept(self):
        network = {}
        self.assertIsNotNone(sp.parse(with_network(self.NETWORK), {}, network=network))
        self.assertEqual(network['types'], {'M5 Pro|48': (6, None), 'M5 Pro|64': (None, 4)})
        self.assertEqual(network['chips'], {'M5 Pro': (12, 5)})
        self.assertEqual((network['solid'], network['hours']), (40, 24))

    def test_a_floor_under_3_or_a_bad_block_drops_the_counts_not_the_file(self):
        for bad in ({**self.NETWORK, 'minMacs': 2}, {**self.NETWORK, 'solid': None}, 'nope'):
            network = {}
            self.assertIsNotNone(sp.parse(with_network(bad), {}, network=network))
            self.assertEqual(network, {})

    def test_what_this_mac_feeds(self):
        cache = Cache()
        s = sp.SharedPay(cache, transport=lambda etag: (200, with_network(self.NETWORK), '"n"'))
        self.assertIsNone(s.network('M5 Pro|48'))  # nothing read yet
        s.refresh()
        mine = s.network('M5 Pro|48')
        self.assertEqual(mine['feeds'], 'type')
        self.assertEqual((mine['type'], mine['chip'], mine['solid']), ((6, None), (12, 5), 40))
        self.assertEqual(s.network('M5 Pro|64')['feeds'], 'chip')  # no 64 GB rows: the chip's
        self.assertIsNone(s.network('M4 Pro|48')['feeds'])
        self.assertEqual(s.network('M4 Pro|48')['type'], (None, None))
        self.assertIsNone(s.network(None))
        self.assertEqual(sp.SharedPay(cache).network('M5 Pro|48')['type'], (6, None))  # cached


def with_few(few, floor=1):
    data = json.loads(with_chips(ChipTests.CHIPS))
    data.update(few=few, fewMinMacs=floor)
    return json.dumps(data).encode()


class FewTests(unittest.TestCase):
    FEW = {
        'types': {'M5 Pro|48': {'gemma-4-31b': [[H + HOUR, 2, 0.04, 2.0]]}, 'M4 Pro|48': {'q': [[H, 1, 0.01, 1.0]]}},
        'chips': {'M4 Pro': {'q': [[H, 2, 0.02, 1.5]]}, 'M3 Max': {'q': [[H, 0, 0.02, 1.5]]}},
    }

    def test_groups_of_one_or_two_join_the_rest(self):
        out = sp.parse(with_few(self.FEW))
        self.assertEqual(out['M5 Pro|48']['gemma-4-31b'][H], (0.0068, 5, 2.5))  # kept beside it
        self.assertEqual(out['M5 Pro|48']['gemma-4-31b'][H + HOUR], (0.04, 2, 2.0))
        self.assertEqual(out['M4 Pro|48']['q'][H], (0.01, 1, 1.0))
        self.assertNotIn('M3 Max', out)  # 0 Macs is no group
        self.assertNotIn('M4 Pro', sp.parse(with_few(self.FEW, floor=0)))  # an odd floor: few unused

    def test_the_exact_type_unless_it_is_small_and_its_chip_has_more(self):
        s = sp.SharedPay(Cache(), transport=lambda etag: (200, with_few(self.FEW), None))
        s.refresh()
        hours = s.hours('M5 Pro|48', 'gemma-4-31b')
        self.assertEqual(hours[H], (0.0068, 5, 2.5))  # 5 by type beats 9 by chip, as before
        self.assertEqual(hours[H + HOUR], (0.03, 3, 2.0))  # 2 by type, 3 by chip: the chip
        self.assertEqual(s.hours('M4 Pro|48', 'q')[H], (0.02, 2, 1.5))  # 1 by type, 2 by chip
        self.assertEqual(s.hours('M4 Pro|64', 'q')[H], (0.02, 2, 1.5))  # the chip's 2


class RefreshTests(unittest.TestCase):
    def test_new_file_is_kept_and_cached_then_304_keeps_it(self):
        calls, cache = [], Cache()
        answers = [(200, body(), '"a"'), (304, None, None)]

        def transport(etag):
            calls.append(etag)
            return answers.pop(0)

        s = sp.SharedPay(cache, transport=transport, now=lambda: 100)
        self.assertTrue(s.refresh())
        self.assertTrue(s.refresh())
        self.assertEqual(calls, [None, '"a"'])
        self.assertEqual(s.hours('M5 Pro|48', 'gemma-4-31b')[H], (0.0068, 5, 2.5))
        self.assertEqual(s.hours('M5 Pro|48', 'other'), {})
        self.assertEqual(s.hours(None, 'gemma-4-31b'), {})
        again = sp.SharedPay(cache, transport=transport)
        self.assertEqual((again.etag, again.fetched_at), ('"a"', 100))
        self.assertEqual(
            again.hours('M5 Pro|48', 'gemma-4-31b'), s.hours('M5 Pro|48', 'gemma-4-31b')
        )

    def test_a_bad_answer_keeps_the_last_good_file(self):
        answers = [(200, body(), '"a"'), (503, None, None), (200, b'{}', None)]
        s = sp.SharedPay(Cache(), transport=lambda etag: answers.pop(0))
        s.refresh()
        self.assertFalse(s.refresh())
        self.assertFalse(s.refresh())
        self.assertEqual(s.failures, 2)
        self.assertIn(H, s.hours('M5 Pro|48', 'gemma-4-31b'))

    def test_a_raising_transport_never_raises(self):
        def transport(etag):
            raise OSError('offline')

        self.assertFalse(sp.SharedPay(Cache(), transport=transport).refresh())

    def test_a_mac_that_cant_send_never_asks(self):
        def transport(etag):
            raise AssertionError('asked')

        self.assertFalse(
            sp.SharedPay(Cache(), network_enabled=False, transport=transport).refresh()
        )


class AccuracyRouteTests(test_remote.RemoteHTTPBase):
    def test_this_macs_score_on_the_mac_and_the_phone(self):
        c = self.local.RequestHandlerClass.collector
        c.hardware = {'chip': 'Apple M5 Pro', 'memoryTotalGB': 48}
        c.shared_pay.transport = lambda etag: (200, with_accuracy(AccuracyTests.FILE), '"a"')
        c.shared_pay.refresh()
        with self.read(self.local, '/api/accuracy') as response:
            mine = json.load(response)
        self.assertEqual((mine['cell'], mine['score']['scope']), ('M5 Pro|48', 'chip'))
        with self.read(self.phone, '/api/accuracy', self.headers) as response:
            self.assertEqual(json.load(response), mine)


if __name__ == '__main__':
    unittest.main()


class LiveTests(unittest.TestCase):
    def file(self):
        data = json.loads(body())
        data['live'] = {'window': 3600, 'maxAge': 900, 'minLoaded': 30,
                        'types': {'M5 Pro|48': {'gemma-4-31b': [H + 3000, 2, 0.012, 1.5, 0.008]}},
                        'chips': {'M5 Pro': {'gemma-4-31b': [H + 3000, 3, 0.011, 2.4, 0.007], 'qwen3.6-35b': [H + 2900, 1, 0.02, 0.9, 0.02]},
                                  'M5 Max': {'bad': [H, 0, 1, 1, 1]}}}
        return json.dumps(data).encode()

    def test_live_rows_join_the_hours_keyed_by_their_start(self):
        now = [H + 3100]
        s = sp.SharedPay(Cache(), transport=lambda etag: (200, self.file(), '"l"'), now=lambda: now[0])
        s.refresh()
        hours = s.hours('M5 Pro|48', 'gemma-4-31b')
        self.assertEqual(hours[H + 3000 - HOUR], (0.012, 2, 1.5))  # the type's, not the chip's
        self.assertIn(H, hours)  # whole hours stay: expected_pay.shared_figure leaves out the overlap
        self.assertEqual(s.hours('M5 Pro|48', 'qwen3.6-35b'), {H + 2900 - HOUR: (0.02, 1, 0.9)})  # the chip's
        self.assertEqual(s.live('M5 Pro|48', 'gemma-4-31b'), (H + 3000, 2, 0.012, 1.5, 0.008))
        self.assertEqual(sp.parse_live(self.file()).get('M5 Max'), None)  # no Macs: left out
        now[0] = H + 3000 + sp.LIVE_AGE + 1
        self.assertNotIn(H + 3000 - HOUR, s.hours('M5 Pro|48', 'gemma-4-31b'))
        self.assertIsNone(s.live('M5 Pro|48', 'gemma-4-31b'))

    def test_a_live_row_never_lands_on_the_hour_and_a_file_without_live_has_none(self):
        data = json.loads(self.file())
        data['live']['types']['M5 Pro|48']['gemma-4-31b'][0] = H + HOUR
        s = sp.SharedPay(Cache(), transport=lambda etag: (200, json.dumps(data).encode(), None), now=lambda: H + HOUR)
        s.refresh()
        self.assertIn(H + 1, s.hours('M5 Pro|48', 'gemma-4-31b'))
        self.assertEqual(sp.parse_live(body()), {})

    def test_the_cached_file_keeps_its_live_rows(self):
        cache = Cache()
        sp.SharedPay(cache, transport=lambda etag: (200, self.file(), None), now=lambda: H + 3100).refresh()
        again = sp.SharedPay(cache, now=lambda: H + 3100)
        self.assertEqual(again.live('M5 Pro|48', 'gemma-4-31b')[0], H + 3000)


class OwnTests(unittest.TestCase):
    def test_this_macs_own_part_is_left_out_and_an_hour_of_only_this_mac_goes(self):
        data = json.loads(LiveTests().file())
        data['generatedAt'] = H + 3050
        data.setdefault('types', {}).get('M5 Pro|48', {}).pop('gemma-4-31b', None)
        data['fewMinMacs'] = sp.FEW_MIN_MACS
        data.setdefault('few', {}).setdefault('types', {}).setdefault('M5 Pro|48', {})['gemma-4-31b'] = [[H, 1, 0.0068, 2.5], [H - HOUR, 2, 0.01, 3.0]]
        s = sp.SharedPay(Cache(), transport=lambda etag: (200, json.dumps(data).encode(), None), now=lambda: H + 3100)
        s.refresh()
        asked = []

        def own(model, generated):
            asked.append(generated)
            return {H: (0.017, 2.5), H - HOUR: (0.01, 1.0)}, (0.006, 1.0)

        s.own = own
        hours = s.hours('M5 Pro|48', 'gemma-4-31b')
        self.assertNotIn(H, hours)  # it was only this Mac
        rate, macs, loaded = hours[H - HOUR]
        self.assertAlmostEqual(rate, (0.01 * 3.0 - 0.01) / 2.0)
        self.assertEqual((macs, loaded), (1, 2.0))
        rate, macs, loaded = hours[H + 3000 - HOUR]  # live: 2 Macs, 0.012 over 1.5 h, less this Mac's
        self.assertAlmostEqual(rate, (0.012 * 1.5 - 0.006) / 0.5)
        self.assertEqual((macs, loaded), (1, 0.5))
        self.assertEqual(asked, [H + 3050])
        s.own = lambda model, generated: ({}, (0.018, 1.5))
        self.assertNotIn(H + 3000 - HOUR, s.hours('M5 Pro|48', 'gemma-4-31b'))  # a live group of only this Mac
