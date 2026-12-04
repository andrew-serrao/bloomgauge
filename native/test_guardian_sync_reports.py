"""tools/sync_reports.py: the daily digest's G11 line (diagnostics.guardianShadow, codes only).

Fixture reports only: the feed and the Keychain are replaced, and the digest goes to a temporary
folder. Reports without the field must give the same digest as before G11."""

import contextlib
import copy
import datetime as dt
import io
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

TOOLS = pathlib.Path(__file__).resolve().parent.parent / 'tools'
if not (TOOLS / 'sync_reports.py').exists():
    # The release check runs these tests on a copy of native/ alone.
    raise unittest.SkipTest('tools/ is not in this copy')
sys.path.insert(0, str(TOOLS))
import sync_reports  # noqa: E402

SHADOW = {
    'v': 'g11.1',
    'on': True,
    'days': 12,
    'steps': 66240,
    'agree': 9,
    'timing': 3,
    'shadowOnly': 4,
    'liveOnly': 2,
    'different': 1,
    'excluded': 17,
    'top': [
        ['health.dark', 4],
        ['gate.outage', 2],
        ['health.ready_idle', 2],
        ['phase.loading.open', 1],
        ['notify.memory_pressure', 1],
    ],
    'p99ms': 14,
    'autoOff': False,
}


NONE = object()  # no guardianShadow key at all


def entry(n, shadow=NONE, received='2026-10-01T14:00:00Z'):
    diagnostics = {
        'available': True,
        'osMajor': 26,
        'chipFamily': 'M4',
        'memoryBand': '32-63',
        'providerOnline': True,
        'providerVersion': '0.3.9',
        'optimizerMode': 'manager',
        'optimizerStatus': 'optimizing',
        'failureCode': 'none',
        'recoveryCode': 'none',
        'sources': [{'name': 'earnings', 'status': 'ok', 'error': 'none'}],
    }
    if shadow is not NONE:
        diagnostics['guardianShadow'] = shadow
    return {
        'id': f'{n:032x}',
        'receivedAt': received,
        'status': 'new',
        'report': {
            'schema': 1,
            'appVersion': '1.36.64',
            'surface': 'mac',
            'category': 'earnings',
            'context': 'overview',
            'description': '',
            'contact': '',
            'diagnostics': diagnostics,
        },
    }


def shadow(**change):
    s = copy.deepcopy(SHADOW)
    s.update(change)
    return s


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = pathlib.Path(self.tmp.name) / 'Bloom Reports'

    def run_sync(self, entries):
        """main() on fixture entries: no Keychain, no network. Returns today's digest."""
        with (
            mock.patch.object(sync_reports, 'feed_key', return_value='0' * 64),
            mock.patch.object(sync_reports, 'fetch_all', return_value=entries) as fetch,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            args = ['--out', str(self.out), '--base-url', 'https://example.invalid']
            self.assertEqual(sync_reports.main(args), 0)
        fetch.assert_called_once()
        return (self.out / 'digests' / f'{dt.date.today().isoformat()}.md').read_text()


class WithoutTheField(Base):
    def test_digest_is_unchanged(self):
        today = dt.date.today().isoformat()
        digest = self.run_sync([entry(1)])
        # The digest as tools/sync_reports.py wrote it before G11 (origin/main 97440ee).
        self.assertEqual(
            digest,
            f'# BloomGauge problem reports — {today}\n'
            '\n'
            '1 new report(s); 1 held on the site (30-day window).\n'
            '\n'
            '## By type\n'
            '\n'
            '- earnings · overview: 1\n'
            '\n'
            '## New reports\n'
            '\n'
            '### earnings · overview — BloomGauge 1.36.64 (mac)\n'
            f'- Received: 2026-10-01T14:00:00Z · ID `{1:032x}` · status new\n'
            '- Mac: M4 · 32-63 GB · macOS 26\n'
            '- Darkbloom provider: online · version 0.3.9\n'
            '- Optimizer: manager / optimizing · failure none · recovery none\n'
            '- Sources: earnings: ok\n'
            '- Note: —\n'
            '- Reply contact: —\n'
            '\n',
        )
        self.assertNotIn('G11', digest)

    def test_no_new_reports(self):
        digest = self.run_sync([])
        self.assertNotIn('G11', digest)
        self.assertIn('0 new report(s); 0 held', digest)

    def test_summary_is_none_without_the_field(self):
        self.assertIsNone(sync_reports.shadow_summary([entry(1), entry(2)]))
        self.assertEqual(sync_reports.shadow_of(entry(1)['report']), (False, None))
        self.assertEqual(sync_reports.shadow_of({'diagnostics': None}), (False, None))
        self.assertEqual(sync_reports.shadow_of({}), (False, None))


class WithTheField(Base):
    def test_one_report(self):
        line = sync_reports.shadow_summary([entry(1, shadow())])
        self.assertEqual(
            line,
            'G11 test (30-day counts per report, added up): 1 of 1 new report(s) have it · running on 1'
            ' · would act 4 · live only 2 · different 1 · agree 9 (+3 later) · set aside 17'
            ' · top health.dark 4, gate.outage 2, health.ready_idle 2 · slowest p99 14 ms.',
        )
        self.assertEqual(
            sync_reports.shadow_line(shadow()),
            'G11 g11.1 on · 12 d · agree 9 · later 3 · would act 4 · live only 2 · different 1'
            ' · set aside 17 · top health.dark 4, gate.outage 2, health.ready_idle 2,'
            ' phase.loading.open 1, notify.memory_pressure 1 · p99 14 ms',
        )

    def test_totals_across_reports_and_ones_without_it(self):
        line = sync_reports.shadow_summary(
            [
                entry(1, shadow()),
                entry(2),  # an older build: no field
                entry(
                    3,
                    shadow(
                        on=False,
                        autoOff=True,
                        shadowOnly=1,
                        liveOnly=5,
                        excluded=3,
                        agree=0,
                        timing=6,
                        different=0,
                        top=[['gate.outage', 3], ['ladder.told', 1]],
                        p99ms=310,
                    ),
                ),
            ]
        )
        self.assertEqual(
            line,
            'G11 test (30-day counts per report, added up): 2 of 3 new report(s) have it · running on 1'
            ' · would act 5 · live only 7 · different 1 · agree 9 (+9 later) · set aside 20'
            ' · turned itself off on 1 (too slow or failing) · top gate.outage 5, health.dark 4,'
            ' health.ready_idle 2 · slowest p99 310 ms (slow on 1).',
        )
        self.assertNotIn('alarm', line.lower())

    def test_empty_top(self):
        line = sync_reports.shadow_summary([entry(1, shadow(top=[]))])
        self.assertNotIn(' top ', line)
        self.assertNotIn(' top ', sync_reports.shadow_line(shadow(top=[])))

    def test_digest_has_the_line_once_and_a_line_per_report(self):
        digest = self.run_sync([entry(1, shadow()), entry(2)])
        lines = digest.splitlines()
        summary = [x for x in lines if x.startswith('G11 test')]
        self.assertEqual(len(summary), 1)
        self.assertIn('1 of 2 new report(s) have it', summary[0])
        # Right under the count line, before the per-type list.
        count = lines.index('2 new report(s); 2 held on the site (30-day window).')
        self.assertEqual(lines.index(summary[0]), count + 2)
        self.assertLess(lines.index(summary[0]), lines.index('## By type'))
        self.assertEqual(sum(x.startswith('- G11 g11.1 on · 12 d') for x in lines), 1)

    def test_already_saved_reports_are_not_counted_again(self):
        self.run_sync([entry(1, shadow())])
        digest = self.run_sync([entry(1, shadow())])
        second = digest.split('# BloomGauge problem reports')[-1]
        self.assertNotIn('G11', second)


class Malformed(Base):
    BAD = [
        None,
        [],
        'x',
        1,
        True,
        {},
        shadow(v='g12.1'),
        shadow(v=11),
        shadow(on=1),
        shadow(autoOff='no'),
        shadow(days=31),
        shadow(steps=-1),
        shadow(agree=1.5),
        shadow(shadowOnly=True),
        shadow(liveOnly='2'),
        shadow(excluded=1_000_001),
        shadow(p99ms=60001),
        shadow(top='health.dark'),
        shadow(top=[['health.dark', 4]] * 2),
        shadow(top=[['health.dark']]),
        shadow(top=[['health.dark', 0]]),
        shadow(top=[['Health Dark', 1]]),
        shadow(top=[('health.dark', 1)]),
        shadow(top=[['a', 1], ['b', 1], ['c', 1], ['d', 1], ['e', 1], ['f', 1]]),
        shadow(extra=1),
    ]

    def test_each_is_unreadable_not_an_error(self):
        missing = shadow()
        del missing['p99ms']
        for bad in [*self.BAD, missing]:
            with self.subTest(bad=bad):
                self.assertEqual(sync_reports.shadow_of(entry(1, bad)['report']), (True, None))
                self.assertEqual(
                    sync_reports.shadow_summary([entry(1, bad), entry(2)]),
                    'G11 test (30-day counts per report, added up): 1 of 2 new report(s) have it · 1 unreadable.',
                )

    def test_unreadable_is_left_out_of_the_totals(self):
        bad = shadow(days=99, shadowOnly=500)
        line = sync_reports.shadow_summary([entry(1, shadow()), entry(2, bad)])
        self.assertIn('2 of 2 new report(s) have it · running on 1 · would act 4 ·', line)
        self.assertTrue(line.endswith(' · 1 unreadable.'))

    def test_digest_still_written(self):
        digest = self.run_sync([entry(1, {'v': 'g11.1'}), entry(2)])
        self.assertIn('1 of 2 new report(s) have it · 1 unreadable.', digest)
        self.assertEqual(digest.count('- G11: counts unreadable'), 1)
        self.assertIn('2 new report(s); 2 held', digest)


if __name__ == '__main__':
    unittest.main()
