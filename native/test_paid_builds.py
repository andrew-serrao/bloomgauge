"""The notice for a $0 build in the Manager list whose paid build is missing (unpaid_builds
paid_swaps / swaps_of): display only."""

import unittest

import unpaid_builds

QAT = 'gemma-4-26b-qat-4bit'
PLAIN = 'gemma-4-26b'
QWEN = 'qwen3.5-35b-a3b'
BUILDS = {PLAIN: QAT, QWEN: QWEN}


class PaidSwapsTests(unittest.TestCase):
    def swaps(self, selected, unpaid=(PLAIN,), earned=(QAT, QWEN), builds=BUILDS):
        return unpaid_builds.paid_swaps(selected, frozenset(unpaid), frozenset(earned), builds)

    def test_the_phd_list(self):
        # Nov 20: plain Gemma and Qwen in the list, the paid QAT build not.
        self.assertEqual(self.swaps([QWEN, PLAIN]), [{'model': PLAIN, 'paid': QAT}])

    def test_paid_build_already_in_list(self):
        self.assertEqual(self.swaps([PLAIN, QAT]), [])

    def test_plain_build_not_unpaid(self):
        self.assertEqual(self.swaps([PLAIN], unpaid=()), [])

    def test_paid_build_not_earning(self):
        self.assertEqual(self.swaps([PLAIN], earned=(QWEN,)), [])
        self.assertEqual(self.swaps([PLAIN], unpaid=(PLAIN, QAT)), [])

    def test_unknown_link_says_nothing(self):
        # gemma-4-26b-8bit is no public name: never guessed from the id.
        self.assertEqual(self.swaps(['gemma-4-26b-8bit'], unpaid=('gemma-4-26b-8bit',)), [])
        self.assertEqual(self.swaps([PLAIN], builds={}), [])
        self.assertEqual(self.swaps([PLAIN], builds=None), [])

    def test_empty_list(self):
        self.assertEqual(self.swaps([]), [])
        self.assertEqual(self.swaps(None), [])


class SwapsOfTests(unittest.TestCase):
    class Watch:
        def __init__(self, unpaid, earned, fail=False):
            self.u, self.e, self.fail = unpaid, earned, fail

        def models(self, now):
            if self.fail:
                raise RuntimeError('boom')
            return self.u

        def paid_models(self, now):
            return self.e

    class Builds:
        def public(self):
            return dict(BUILDS)

    class O:
        pass

    def test_reads_both_watches(self):
        o = self.O()
        o.unpaid_builds = self.Watch(frozenset({PLAIN}), frozenset({QAT}))
        o.model_builds = self.Builds()
        self.assertEqual(unpaid_builds.swaps_of(o, [PLAIN], 0), [{'model': PLAIN, 'paid': QAT}])

    def test_missing_or_failing_watch_is_empty(self):
        o = self.O()
        self.assertEqual(unpaid_builds.swaps_of(o, [PLAIN], 0), [])
        o.unpaid_builds = self.Watch(frozenset({PLAIN}), frozenset({QAT}), fail=True)
        o.model_builds = self.Builds()
        with self.assertLogs('bloom.unpaid_builds', 'ERROR'):
            self.assertEqual(unpaid_builds.swaps_of(o, [PLAIN], 0), [])

    def test_paid_models_follow_the_reading(self):
        w = unpaid_builds.UnpaidBuilds(clock=lambda: 1000.0)
        stats = {
            'models': [{'id': PLAIN}, {'id': QAT}],
            'model_earnings': {
                'window': '7d',
                'models': [
                    {'id': PLAIN, 'earnings_micro_usd': 0},
                    {'id': QAT, 'earnings_micro_usd': 5},
                ],
            },
        }
        w.on_network('stats', stats, 1000.0)
        self.assertEqual(w.paid_models(1000.0), frozenset({QAT}))
        self.assertEqual(w.paid_models(1000.0 + unpaid_builds.STALE_SECONDS + 1), frozenset())


if __name__ == '__main__':
    unittest.main()
