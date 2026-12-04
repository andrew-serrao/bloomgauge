"""tools/network_report.py: the weekly outage, model-news and trend report for /help articles.

Temporary histories only, with the app's own tables: real outage replays
(network_health_fixture.json), the real Sep 17 model arrival and removal
(model_catalog_fixture.json) and synthetic hourly cell rates."""

import contextlib
import hashlib
import io
import json
import pathlib
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

import test_model_catalog_watch as catalog_tests
import test_network_health as health_tests
from history import History
from model_catalog_watch import ModelCatalogWatch
from network_evidence import NetworkEvidence, hardware_cell
from network_health import NetworkHealth

TOOLS = pathlib.Path(__file__).resolve().parent.parent / 'tools'
if not (TOOLS / 'network_report.py').exists():
    # The release check runs these tests on a copy of native/ alone.
    raise unittest.SkipTest('tools/ is not in this copy')
sys.path.insert(0, str(TOOLS))
import network_report as report  # noqa: E402

CHICAGO = ZoneInfo('America/Chicago')
NOW = datetime(2026, 9, 28, 9, 0, tzinfo=CHICAGO).timestamp()
DAY = 86400


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = pathlib.Path(self.tmp.name) / 'history.sqlite3'
        self.h = History(self.path)

    def tearDown(self):
        self.h.close()

    def build(self, now=NOW, cell='M5 Pro|48', tz=CHICAGO):
        self.h.db.commit()
        db = report.connect(self.path)
        try:
            data = report.build(db, now=now, cell=cell, tz=tz)
        finally:
            db.close()
        json.dumps(data, allow_nan=False)  # the .json file must always serialise
        return data, report.markdown(data, tz)

    def cell_rates(self, hour, groups):
        """{(cell, model, dedicated): (providers, [req/h per window])} for one hour, written
        by the app's own writer."""
        acc = {
            key: {
                'rates': list(rates),
                'req': sum(rates),
                'tok': 100 * sum(rates),
                'prompt': None,
                'providers': providers,
                'windows': 12,
            }
            for key, (providers, rates) in groups.items()
        }
        NetworkEvidence(self.h)._write(int(hour // 3600) * 3600, acc)


class MissingTablesTests(Base):
    def test_an_older_app_gives_no_data_yet_lines_and_still_writes_both_files(self):
        data, md = self.build()
        self.assertEqual(data['outages'], {'status': 'missing', 'items': []})
        self.assertEqual(data['catalog']['status'], 'missing')
        self.assertEqual(data['trends']['status'], 'missing')
        self.assertEqual(md.count('no data yet'), 6)  # at a glance + each section
        out = pathlib.Path(self.tmp.name) / 'out'
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            code = report.main(['--db', str(self.path), '--out', str(out), '--cell', 'M4|32'])
        self.assertEqual(code, 0)
        day = datetime.now().astimezone().strftime('%Y-%m-%d')
        self.assertTrue((out / (day + '.md')).is_file())
        saved = json.loads((out / (day + '.json')).read_text())
        self.assertEqual((saved['schema'], saved['thisCell']), (1, 'M4|32'))
        self.assertIn('Outages: no data yet', printed.getvalue())

    def test_empty_tables_say_nothing_happened(self):
        NetworkHealth(self.h)
        ModelCatalogWatch(self.h)
        NetworkEvidence(self.h)
        data, md = self.build()
        self.assertEqual(data['trends']['status'], 'empty')
        self.assertIn('Outages: none recorded in the last 7 days.', md)
        self.assertIn('Model news: none in the last 7 days.', md)
        self.assertIn("This Mac's cell (M5 Pro|48): no data.", md)


class OutageTests(Base):
    def replay(self, name, errors=None):
        """A real capacity window through NetworkHealth, as test_network_health replays it."""
        window = health_tests.ReplayTests.windows[name]
        health = NetworkHealth(self.h, clock=lambda: window['start'])
        rows = [(window['start'] + dt, warm, active) for dt, warm, active in window['rows']]
        for i, (t, warm, active) in enumerate(rows):
            if errors and i and errors <= t and rows[i - 1][0] < errors:
                for e in range(int(errors), int(t), 30):
                    health.on_error('capacity', 'HTTP 503', e)
                    if (e - errors) % 60 == 0:
                        health.on_error('stats', 'HTTP 503', e + 5)
            payload = health_tests.capacity(warm, models={'all': (warm, active)})
            health.on_network('capacity', payload, t)
        return window

    @classmethod
    def setUpClass(cls):
        health_tests.ReplayTests.setUpClass()

    def test_real_sep11_and_sep27_outages_with_exact_times_and_only_this_week(self):
        at = health_tests.ReplayTests.at
        w11 = self.replay('sep11-partial-drop')
        w27 = health_tests.ReplayTests.windows['sep27-api-outage']
        gap = next(
            w27['start'] + a[0]
            for a, b in zip(w27['rows'], w27['rows'][1:])
            if b[0] - a[0] > 120 and w27['start'] + a[0] >= at(w27, '23:30')
        )
        self.replay('sep27-api-outage', errors=gap + 30)
        end27 = w27['start'] + w27['rows'][-1][0]
        data, md = self.build(now=end27 + 3600, tz=None)
        (item,) = data['outages']['items']  # Sep 11 is more than 7 days before
        self.assertEqual((item['start'], item['scope'], item['key']), (gap + 30, 'network', None))
        self.assertEqual((item['dropPct'], item['apiDown'], item['recent']), (100, True, False))
        self.assertLess(item['minutes'], 15)
        start = report.moment(item['start'])
        self.assertIn('%s %d, %s–' % (start.strftime('%b'), start.day, f'{start:%H:%M}'), md)
        self.assertIn('network-wide · the API stopped answering', md)
        self.assertIn("Darkbloom's API answered HTTP 503", md)
        self.assertRegex(md, r'Outages: 1 \(1 network-wide\); longest: ')

        end11 = w11['start'] + w11['rows'][-1][0]
        data, md = self.build(now=end11 + 3600, tz=None)
        (item,) = data['outages']['items']
        self.assertLess(abs(item['start'] - at(w11, '00:56')), 120)
        self.assertLess(abs(item['end'] - at(w11, '01:34')), 120)
        self.assertAlmostEqual(item['dropPct'], 35, delta=3)
        self.assertFalse(item['apiDown'])
        self.assertIn('%.0f%% of Macs dropped' % item['dropPct'], md)
        self.assertIn('Macs ready to serve: ', md)

    def test_times_scope_and_this_macs_cell(self):
        NetworkHealth(self.h)
        start = datetime(2026, 9, 25, 9, 48, tzinfo=CHICAGO).timestamp()
        rows = [
            (start, start + 420, 'network', None, 1000, 650, 'Online Macs: 1,000 before.'),
            (start + 3600, start + 5400, 'cell', 'M5 Pro|48', 40, 10, ''),
            (start + 7200, start + 7500, 'model', 'gemma-4-26b-qat-4bit', 200, 60, ''),
            (NOW - 8 * DAY, NOW - 8 * DAY + 600, 'network', None, 1000, 10, ''),
            (NOW - 300, NOW - 200, 'network', None, 1000, 400, ''),
        ]
        self.h.db.executemany(
            'INSERT INTO network_incidents(start,end,scope,key,before,during,detail) '
            'VALUES(?,?,?,?,?,?,?)',
            rows,
        )
        data, md = self.build()
        items = data['outages']['items']
        self.assertEqual([i['scope'] for i in items], ['network', 'cell', 'model', 'network'])
        self.assertEqual(items[0]['startLocal'], '2026-09-25T09:48:00-05:00')
        self.assertEqual([i['dropPct'] for i in items], [35, 75, 70, 60])
        self.assertIn(
            '- Fri Sep 25, 09:48–09:55 CDT (7 min) · network-wide · 35% of Macs dropped\n', md
        )
        self.assertIn('- [private, not for /help] Fri Sep 25, 10:48', md)
        self.assertIn("Macs of type M5 Pro|48 (this Mac's type) · 75% of Macs dropped", md)
        # Only this Mac's own cell is recorded, so a cell outage is never the public "longest".
        cell_only = dict(data, outages={'status': 'ok', 'items': [items[1]]})
        self.assertIn('Outages: 1 (0 network-wide).', report.glance(cell_only))
        self.assertIn('Macs serving gemma-4-26b-qat-4bit', md)
        self.assertTrue(items[3]['recent'])
        self.assertIn('may still be going on', md)
        self.assertIn('Outages: 4 (2 network-wide); longest: Fri Sep 25, 09:48–09:55', md)


class CatalogTests(Base):
    def test_the_real_sep17_arrival_and_removal_with_counts_only(self):
        doc = json.loads(catalog_tests.FIXTURE.read_text())
        window = next(w for w in doc['windows'] if w['name'] == 'sep17-arrival-and-removal')
        watch = catalog_tests.fresh_catalog(ModelCatalogWatch(self.h))
        watch.on_network('stats', catalog_tests.stats(), window['start'] - 1)
        for row in window['rows']:
            models = {m: tuple(v) for m, v in zip(window['models'], row[1:]) if v}
            watch.on_network('capacity', catalog_tests.capacity(models), window['start'] + row[0])
        end = window['start'] + window['rows'][-1][0]
        # Stray fields in a detail (never written by the app) stay out of the report.
        self.h.db.execute(
            'INSERT INTO model_catalog_events VALUES(?,?,?,?)',
            (end - 60, 'surge', 'Qwen3.5-9B', json.dumps({
                'before': 20.0, 'after': 45.0, 'minutes': 15,
                'providerIds': ['a1b2c3-provider'], 'note': 'x' * 100,
            })),  # fmt: skip
        )
        self.h.db.execute(
            'INSERT INTO model_catalog_events VALUES(?,?,?,?)',
            (end - 60, 'new', 'not a model id!', '{}'),
        )
        data, md = self.build(now=end + 3600, tz=None)
        items = data['catalog']['items']
        self.assertEqual(
            [(i['kind'], i['model']) for i in items],
            [
                ('new', 'qwen3.8-flash-next'),
                ('left', 'qwen3-vl-30b-a3b-instruct'),
                ('left', 'qwen3.8-flash-next'),
                ('surge', 'Qwen3.5-9B'),
            ],
        )
        self.assertGreaterEqual(items[0]['macs'], 3)
        self.assertEqual(items[1]['macs'], 110)  # routable at its last reading
        text = json.dumps(data) + md
        for stray in ('a1b2c3-provider', 'providerIds', 'xxxxxxxx', 'not a model id'):
            self.assertNotIn(stray, text)
        self.assertIn('qwen3-vl-30b-a3b-instruct left the network (had 110 Macs', md)
        self.assertIn('Warm Macs on Qwen3.5-9B rose from 20 to 45', md)
        self.assertIn(
            'Model news: 4 events (new: qwen3.8-flash-next; left: qwen3-vl-30b-a3b-instruct, '
            'qwen3.8-flash-next; surged: Qwen3.5-9B).',
            md,
        )
        data, _ = self.build(now=end + 8 * DAY)
        self.assertEqual(data['catalog']['items'], [])


class TrendTests(Base):
    def setUp(self):
        super().setUp()
        week = {
            ('M5 Pro|48', 'gemma', True): (6, [120] * 12),
            ('M4 Max|128', 'gemma', True): (8, [300] * 24),
            ('M4 Max|128', 'gpt', False): (2, [0] * 4 + [40] * 4),
            ('M1|16', 'gpt', True): (2, [10] * 3),
            ('*', '*', False): (30, [1000, 3000] * 6),
        }
        self.cell_rates(NOW - 2 * DAY, week)
        self.cell_rates(NOW - DAY, week)
        self.cell_rates(NOW - 9 * DAY, {
            ('M5 Pro|48', 'gemma', True): (6, [160] * 12),
            ('M1|16', 'gpt', True): (2, [10] * 3),
            ('*', '*', False): (28, [1600] * 12),
        })  # fmt: skip
        self.cell_rates(NOW - 20 * DAY, {('M2|8', 'old', True): (9, [5] * 12)})

    def test_models_pool_over_cells_and_compare_with_the_week_before(self):
        data, md = self.build()
        trends = data['trends']
        net = trends['network']
        self.assertEqual((net['reqPerHour'], net['macsMeasured'], net['hours']), (2000, 30, 2))
        self.assertEqual((net['reqPerHourBefore'], net['changePct']), (1600, 25))
        self.assertEqual(len(net['daily']), 2)
        gemma, gpt = trends['models']
        # Observation-weighted: (120 x 24 + 300 x 48) / 72.
        self.assertEqual((gemma['model'], gemma['reqPerMac'], gemma['cells']), ('gemma', 240, 2))
        self.assertEqual((gemma['macs'], gemma['hours']), (14, 2))
        self.assertEqual((gemma['reqPerMacBefore'], gemma['changePct']), (160, 50))
        self.assertEqual((gpt['reqPerMac'], gpt['macs'], gpt['cells']), (17.3, 4, 2))
        self.assertEqual(gpt['idlePct'], 36.4)
        self.assertIsNone(gpt['changePct'])  # 3 windows the week before: too few
        self.assertIn('| gemma | 14 | 2 | 240 | 240 | 0% | +50% |', md)
        self.assertIn('| gpt (under 5 Macs) | 4 | 2 | 17 | 17 | 36% | no data |', md)
        self.assertIn('Network: 2,000 requests/h on average over 2 of 168 hours', md)
        self.assertIn('1,600 the week before (+25%)', md)
        self.assertIn('- Week before: 1,600 requests per hour (+25%, 1 hour of data).', md)
        self.assertNotIn('old', [m['model'] for m in trends['models']])

    def test_cells_ranked_by_requests_per_mac_with_this_mac_marked(self):
        data, md = self.build()
        cells = {c['cell']: c for c in data['trends']['cells']}
        self.assertEqual(set(cells), {'M4 Max|128', 'M5 Pro|48', 'M1|16'})
        self.assertEqual(
            (cells['M4 Max|128']['rank'], cells['M4 Max|128']['reqPerMac']), (1, 230)
        )
        self.assertEqual(cells['M4 Max|128']['mainModel'], 'gemma')
        self.assertEqual((cells['M5 Pro|48']['rank'], cells['M5 Pro|48']['thisMac']), (2, True))
        self.assertIsNone(cells['M1|16']['rank'])  # 2 Macs: under MIN_MACS
        self.assertIn('| 1 | M4 Max\\|128 | 10 | 230 | 12% | gemma |', md)
        self.assertIn('| 2 | **M5 Pro\\|48 (this Mac; private)** | 6 | 120 | 0% | gemma |', md)
        self.assertIn("- [private, not for /help] This Mac's cell (M5 Pro|48): #2 of 2", md)
        self.assertIn('2 ranked cells; 1 with fewer Macs not ranked.', md)
        self.assertIn("This Mac's cell (M5 Pro|48): #2 of 2 by requests per Mac", md)
        data, md = self.build(cell='M1|16')
        self.assertIn("This Mac's cell (M1|16): not ranked (2 Macs in a typical hour", md)


class ThinModelTests(unittest.TestCase):
    def test_a_model_on_a_few_macs_is_never_the_busiest(self):
        def model(name, macs, rate):
            return {'model': name, 'macs': macs, 'reqPerMac': rate}

        base = {
            'outages': {'status': 'missing'},
            'catalog': {'status': 'missing'},
            'thisCell': None,
            'trends': {
                'status': 'ok',
                'network': {'reqPerHour': None, 'hours': 0, 'reqPerHourBefore': None, 'changePct': None},
                'cells': [],
                'models': [model('gemma', 14, 240), model('one-mac-model', 1, 900)],
            },
        }
        lines = report.glance(base)
        self.assertIn('Models: 2 across 0 cells; most requests per Mac: gemma (240/h).', lines)
        base['trends']['models'] = [model('one-mac-model', 1, 900)]
        self.assertIn('Models: 1 across 0 cells.', report.glance(base))


class SafetyTests(Base):
    def test_the_history_is_opened_read_only_and_left_unchanged(self):
        NetworkHealth(self.h)
        self.h.close()
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        db = report.connect(self.path)
        with self.assertRaises(sqlite3.OperationalError):
            db.execute('INSERT INTO network_incidents(start) VALUES(1)')
        db.close()
        out = pathlib.Path(self.tmp.name) / 'out'
        with contextlib.redirect_stdout(io.StringIO()):
            report.main(['--db', str(self.path), '--out', str(out), '--cell', 'M4|32'])
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before)
        self.h = History(':memory:')  # for tearDown

    def test_a_missing_history_writes_nothing(self):
        out = pathlib.Path(self.tmp.name) / 'out'
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code = report.main(['--db', str(out / 'none.sqlite3'), '--out', str(out)])
        self.assertEqual(code, 2)
        self.assertFalse(out.exists())
        self.assertIn('read-only', err.getvalue())

    def test_this_macs_cell_is_named_like_the_app_names_it(self):
        for chip, gib in (('Apple M5 Pro', 48), ('Apple M4', 32), ('Apple M3 Ultra', 512)):
            self.assertEqual(
                report.cell_name(chip, gib * 2**30),
                hardware_cell({'chip': chip, 'memoryTotalGB': float(gib)}),
            )
        self.assertIsNone(report.cell_name('Intel Core i9', 16 * 2**30))


if __name__ == '__main__':
    unittest.main()
