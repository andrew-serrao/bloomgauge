import copy
import json
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch
import urllib.error

from collector import Collector
from machines import (
    LIMIT,
    Machines,
    NoRedirect,
    fetch_summary,
    local_summary,
    origin,
    validate_summary,
)
import test_remote


class MachineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.c = Collector(Path(self.tmp.name))
        self.now = 1800000030
        self.c.machines.clock = lambda: self.now
        self.c.account = 'private-account'
        self.c.optimizer.live = {'account': 'private-account', 'device': 'private-device'}
        self.c.optimizer.store.identity('private-device', 'provider-one')
        self.c.snapshot = {
            'at': self.now,
            'hardware': {
                'chip': 'M5 Pro',
                'memoryTotalGB': 48,
                'cpuTemp': 50,
                'gpuTemp': 70,
                'gpuPercent': 90,
            },
            'provider': {'tracking': {'counting': True}},
            'earnings': {'status': 'ok', 'balance': 9999},
            'pulse': {
                'updatedAt': self.now,
                'status': 'live',
                'models': ['gemma'],
                'windows': {
                    '60': {'ratePerHour': 0.9},
                    '300': {'ratePerHour': 0.15, 'start': self.now - 300, 'end': self.now},
                },
            },
        }
        self.c.history.db.executemany(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            [
                ('private-account', 1, 'provider-one', self.now - 200, 'gemma', 100000, 100),
                ('private-account', 2, 'provider-other', self.now - 200, 'nemotron', 500000, 100),
                ('private-account', 3, 'provider-one', self.now - 200, 'base_reward', 200000, 0),
                ('other-account', 4, 'provider-one', self.now - 200, 'gemma', 900000, 100),
            ],
        )
        self.c.history.db.execute(
            'INSERT INTO opt_coverage VALUES(?,?,?)',
            ('private-account', self.now - 86400, self.now),
        )
        self.c.history.db.commit()

    def tearDown(self):
        self.c.close()
        self.c.history.close()
        self.tmp.cleanup()

    def report(self, hours=24, installation='1' * 32, device='b' * 64, **updates):
        r = local_summary(self.c, hours, self.now)
        r.update(installation=installation, deviceKey=device, **updates)
        return r

    def connect(self, name='Studio', url='https://studio.test.ts.net:8443'):
        self.c.machines.action({'action': 'add', 'name': name, 'url': url})

    def settled(self, hours=24):
        self.c.machines.snapshot(hours)
        for f in list(self.c.machines.pending.values()):
            f.result(timeout=2)
        return self.c.machines.snapshot(hours)

    def test_device_inference_scope_fahrenheit_and_no_private_payload(self):
        r = local_summary(self.c, 24, self.now)
        self.assertAlmostEqual(r['knownInferenceUsd'], 0.1)
        self.assertEqual(r['coveredSeconds'], 86400 - 120)
        self.assertEqual(r['cpuTempF'], 122)
        self.assertEqual(r['gpuTempF'], 158)
        for secret in ('private-account', 'private-device', 'provider-one', '9999'):
            self.assertNotIn(secret, json.dumps(r))
        self.assertNotIn('balance', r)
        self.assertTrue(r['ready'])
        self.assertEqual(r['ratePerHour'], 0.15)

    def test_identity_missing_is_unknown_not_zero(self):
        self.c.optimizer.live['device'] = 'unknown'
        r = local_summary(self.c, 24, self.now)
        self.assertIsNone(r['knownInferenceUsd'])
        self.assertIsNone(r['deviceKey'])
        self.assertIsNone(self.c.machines.snapshot()['knownInferenceUsd'])

    def test_name_persists_and_updates_current_device_label_immediately(self):
        self.c.machines.action({'action': 'rename', 'name': 'Desk Mac'})
        self.assertEqual(self.c.snapshot['deviceName'], 'Desk Mac')
        loaded = Machines(self.c)
        self.assertEqual(loaded.name, 'Desk Mac')
        loaded.close()

    def test_account_change_does_not_mix_identities(self):
        self.c.account = 'different'
        self.assertIsNone(local_summary(self.c, 24, self.now)['knownInferenceUsd'])

    def test_partial_coverage_signed_credits_and_stale_metrics(self):
        self.c.history.db.execute('DELETE FROM opt_coverage')
        self.c.history.db.execute('UPDATE opt_credits SET micro_usd=-120000 WHERE id=1')
        r = local_summary(self.c, 24, self.now)
        self.assertEqual(r['knownInferenceUsd'], -0.12)
        self.assertEqual(r['coveredSeconds'], 0)
        self.now += 60
        r = local_summary(self.c, 24, self.now)
        self.assertFalse(r['ready'])
        self.assertFalse(r['earningsFresh'])
        self.assertIsNone(r['ratePerHour'])
        self.assertIsNone(r['gpuTempF'])
        self.assertIsNone(self.c.machines.snapshot()['knownInferenceUsd'])

    def test_ranges_validation_and_half_open_bounds(self):
        self.c.history.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            ('private-account', 5, 'provider-one', self.now, 'gemma', 900000, 100),
        )
        for hours in (1, 24, 168):
            self.assertEqual(local_summary(self.c, hours, self.now)['knownInferenceUsd'], 0.1)
        for hours in (0, 2, 169, 24.0, True):
            with self.assertRaises(ValueError):
                local_summary(self.c, hours, self.now)

    def test_restricted_origins_no_credentials_paths_or_public_hosts(self):
        self.assertEqual(
            origin('https://studio.test.ts.net:8443/'), 'https://studio.test.ts.net:8443'
        )
        # Phone access's other ports (remote.allowed_port); no port is HTTPS's 443.
        for value, expected in (
            ('https://studio.test.ts.net', 'https://studio.test.ts.net:443'),
            ('https://studio.test.ts.net:443/', 'https://studio.test.ts.net:443'),
            (' https://Studio.Test.ts.net:10000 ', 'https://studio.test.ts.net:10000'),
            ('https://studio.test.ts.net:12345', 'https://studio.test.ts.net:12345'),
            ('https://studio.test.ts.net:1024', 'https://studio.test.ts.net:1024'),
            ('https://studio.test.ts.net:65535', 'https://studio.test.ts.net:65535'),
        ):
            with self.subTest(value=value):
                self.assertEqual(origin(value), expected)
                self.assertEqual(origin(expected), expected)
        for value in (
            'http://studio.test.ts.net:8443',
            'https://studio.test.ts.net:80',
            'https://studio.test.ts.net:22',
            'https://studio.test.ts.net:1023',
            'https://studio.test.ts.net:5252',
            'https://studio.test.ts.net:0',
            'https://studio.test.ts.net:65536',
            'https://studio.test.ts.net:08443',
            'https://studio.test.ts.net:',
            'https://studio.test.ts.net:port',
            'https://studio.test.ts.net:8443/api',
            'https://user@studio.test.ts.net:8443',
            'https://studio.test.ts.net:8443?key=x',
            'https://studio.test.ts.net:8443#x',
            'https://127.0.0.1:8443',
            'https://evil.com:8443',
            'https://studio.test.ts.net.evil.com:8443',
            'file:///etc/passwd',
            None,
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                origin(value)
        with self.assertRaises(ValueError):
            NoRedirect().redirect_request(None, None, None, None, None, None)

    def test_validation_strips_extras_and_rejects_malformed_reports(self):
        r = self.report()
        r['account'] = 'secret'
        self.assertNotIn('account', validate_summary(r, 24))
        # Peers on 1.36.45 and older send the paid-era 'pro' flag; later ones may not.
        self.assertIs(r['pro'], True)
        self.assertNotIn('pro', validate_summary(r, 24))
        self.assertEqual(
            validate_summary({k: v for k, v in r.items() if k != 'pro'}, 24),
            validate_summary(r, 24),
        )
        for change in (
            {'at': float('nan')},
            {'hours': 168},
            {'schema': 2},
            {'ready': 'yes'},
            {'deviceKey': 'bad'},
            {'models': ['x'] * 6},
            {'coveredSeconds': 86401},
            {'from': -1},
            {'to': self.now - 5},
            {'scope': {'secret': 1}},
            {'modelCount': 0},
            {'modelCount': 65},
            {'modelCount': '11'},
            {'modelRates': {'gemma': 1}},
            {'modelRates': [{'model': 'gemma'}]},
            {'modelRates': [{'model': 'gemma', 'ratePerHour': 1, 'x': 1}]},
            {'modelRates': [{'model': 'a', 'ratePerHour': 1}, {'model': 'a', 'ratePerHour': 1}]},
            {'modelRates': [{'model': str(i), 'ratePerHour': 1} for i in range(9)]},
            {'strategy': 'legacy'},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_summary({**r, **change}, 24)

    def test_large_set_sends_full_count_and_pace_by_credited_model(self):
        models = ['m%02d' % i for i in range(11)]
        self.c.snapshot['pulse']['models'] = models
        self.c.history.db.executemany(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            [
                ('private-account', 10, 'provider-one', self.now - 100, 'm07', 300000, 100),
                ('private-account', 11, 'provider-one', self.now - 50, 'm09', 100000, 100),
                # Outside the 5-minute window, another Mac's provider, another account.
                ('private-account', 12, 'provider-one', self.now - 400, 'm01', 900000, 100),
                ('private-account', 13, 'provider-other', self.now - 50, 'm02', 900000, 100),
                ('other-account', 14, 'provider-one', self.now - 50, 'm03', 900000, 100),
            ],
        )
        r = local_summary(self.c, 24, self.now)
        self.assertEqual(r['modelCount'], 11)
        # Earning models are named first; older peers accept at most four names.
        self.assertEqual(r['models'], ['m07', 'm09', 'm00', 'm01'])
        self.assertEqual([x['model'] for x in r['modelRates']], ['m07', 'm09'])
        self.assertAlmostEqual(r['modelRates'][0]['ratePerHour'], 0.15 * 3 / 4)
        self.assertAlmostEqual(r['modelRates'][1]['ratePerHour'], 0.15 / 4)
        self.assertEqual(validate_summary(r, 24)['modelCount'], 11)
        self.c.machines.fetcher = lambda u, h: self.report(h)
        self.connect()
        rollup = {m['model']: m['ratePerHour'] for m in self.settled()['models']}
        self.assertAlmostEqual(rollup['m07'], 2 * 0.15 * 3 / 4)
        self.assertAlmostEqual(rollup['m00'], 0)
        self.assertAlmostEqual(sum(rollup.values()), 0.3)

    def test_manager_strategy_is_sent_without_breaking_older_peers(self):
        self.c.optimizer.state['mode'] = 'demand'
        r = local_summary(self.c, 24, self.now)
        self.assertEqual((r['optimizer'], r['strategy']), ('demand', 'manager'))
        self.c.optimizer.state['demandPolicy'] = {'managerStrategy': 0}
        self.assertIsNone(local_summary(self.c, 24, self.now)['strategy'])
        self.c.optimizer.state['mode'] = 'observe'
        self.c.optimizer.state.pop('demandPolicy')
        self.assertIsNone(local_summary(self.c, 24, self.now)['strategy'])
        # What older peers check: every old key, four names at most, an old mode.
        old = {
            'schema', 'installation', 'deviceKey', 'at', 'hours', 'from', 'to', 'name',
            'chip', 'memoryGB', 'models', 'ready', 'switching', 'optimizer', 'cpuPercent',
            'gpuPercent', 'cpuTempF', 'gpuTempF', 'ratePerHour', 'knownInferenceUsd',
            'earningsFresh', 'coveredSeconds', 'coverageSeconds', 'scope',
        }  # fmt: skip
        self.c.snapshot['pulse']['models'] = ['m%d' % i for i in range(9)]
        r = local_summary(self.c, 24, self.now)
        self.assertTrue(old <= set(r))
        self.assertLessEqual(len(r['models']), 4)
        self.assertIn(r['optimizer'], ('observe', 'demand', 'week', 'optimize', 'combo'))

    def test_recent_paid_jobs_count_this_macs_paid_credits_in_the_last_ten_minutes(self):
        # setUp: one paid gemma job 200 s ago on this Mac; base reward, another Mac's provider
        # and another account never count.
        self.assertEqual(local_summary(self.c, 24, self.now)['recentPaidJobs'], 1)
        self.c.history.db.executemany(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            [
                ('private-account', 20, 'provider-one', self.now - 599, 'gemma', 1000, 10),
                ('private-account', 21, 'provider-one', self.now - 601, 'gemma', 1000, 10),
                ('private-account', 22, 'provider-one', self.now - 30, 'gemma', -5000, 0),
            ],
        )  # inside the 10 minutes, just outside, a refund
        r = local_summary(self.c, 24, self.now)
        self.assertEqual(r['recentPaidJobs'], 2)
        self.assertEqual(validate_summary(r, 24)['recentPaidJobs'], 2)
        # A stale earnings feed or an unmatched Mac: unknown, never 0.
        self.c.snapshot['earnings']['status'] = 'stale'
        self.assertIsNone(local_summary(self.c, 24, self.now)['recentPaidJobs'])
        self.c.snapshot['earnings']['status'] = 'ok'
        self.c.optimizer.live['device'] = 'unknown'
        self.assertIsNone(local_summary(self.c, 24, self.now)['recentPaidJobs'])

    def test_new_fields_validated_and_older_peers_read_as_unknown(self):
        r = self.report()
        for change in (
            {'recentPaidJobs': -1},
            {'recentPaidJobs': 1.5},
            {'recentPaidJobs': True},
            {'recentPaidJobs': '3'},
            {'recentPaidJobs': 100001},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_summary({**r, **change}, 24)
        # A reason this build doesn't know (a later build's) reads as none, not a broken Mac.
        self.assertIsNone(validate_summary({**r, 'reason': 'brand-new'}, 24)['reason'])
        self.assertEqual(validate_summary({**r, 'reason': 'by-you'}, 24)['reason'], 'by-you')
        old = {k: v for k, v in r.items() if k not in ('recentPaidJobs', 'reason')}
        checked = validate_summary(old, 24)
        self.assertIsNone(checked['recentPaidJobs'])
        self.assertIsNone(checked['reason'])

    def test_a_pause_on_purpose_says_who_holds_darkbloom_and_keeps_the_reason_by_you(self):
        class Guardian:
            def __init__(self, result):
                self.result = result

            def latest(self, now=None):
                return self.result

        def summary(verdict):
            result = {'at': self.now, 'verdict': verdict, 'darkRuns': []}
            with patch.object(self.c, 'guardian_verdict', Guardian(result)):
                return local_summary(self.c, 24, self.now)

        # Every build reads these as Stopped · by you; one that knows `pause` words them (Andrew,
        # Oct 27: "Paused for power") and doesn't count the Mac among those that need a look.
        for why, by in (
            ('guardian_paused_battery', 'battery'),
            ('guardian_paused_user', 'user'),
            ('guardian_paused_addon', 'addon'),
        ):
            r = summary({'code': 'paused', 'reasons': [why]})
            self.assertEqual((r['reason'], r['pause']), ('by-you', by), why)
            checked = validate_summary(r, 24)
            self.assertEqual((checked['reason'], checked['pause']), ('by-you', by), why)
        # Context reasons beside it don't hide it.
        r = summary({'code': 'paused', 'reasons': ['model_not_loaded', 'guardian_paused_battery']})
        self.assertEqual(r['pause'], 'battery')
        # Your own Stop, Darkbloom's schedule, an update and anything that is not a 'paused'
        # verdict say no pause; neither does a verdict that names one without being 'paused'.
        for verdict in (
            {'code': 'paused', 'reasons': ['user_stopped']},
            {'code': 'paused', 'reasons': ['guardian_scope_stopped']},
            {'code': 'paused', 'reasons': []},
            {'code': 'paused', 'reasons': 'guardian_paused_battery'},
            {'code': 'paused', 'reasons': [['guardian_paused_battery'], None, 3]},
            {'code': 'earning', 'reasons': ['guardian_paused_battery']},
            {'code': 'offline', 'reasons': ['guardian_paused_user']},
            {'code': 'unknown', 'reasons': ['darkbloom_updating']},
        ):
            self.assertIsNone(summary(verdict)['pause'], verdict)
        # No Guardian (the public build) and no verdict yet: none, and no error.
        self.assertIsNone(local_summary(self.c, 24, self.now)['pause'])
        with patch.object(self.c, 'guardian_verdict', Guardian(None)):
            self.assertIsNone(local_summary(self.c, 24, self.now)['pause'])
        # While BloomGauge switches models there is no reason to give, and so no pause.
        self.c.optimizer.state['pending'] = {'model': 'x'}
        r = summary({'code': 'paused', 'reasons': ['guardian_paused_battery']})
        self.assertIsNone(r['pause'])
        self.c.optimizer.state.pop('pending')
        # A Mac whose snapshot is stale reads nothing from the verdict.
        self.c.snapshot['at'] = self.now - 60
        r = summary({'code': 'paused', 'reasons': ['guardian_paused_battery']})
        self.assertEqual((r['reason'], r['pause']), (None, None))

    def test_a_peers_pause_is_read_only_when_this_build_knows_it(self):
        r = self.report(reason='by-you')
        # What an older Mac sends: no key at all.
        old = {k: v for k, v in r.items() if k != 'pause'}
        self.assertIsNone(validate_summary(old, 24)['pause'])
        for given, read in (
            ('battery', 'battery'),
            ('user', 'user'),
            ('addon', 'addon'),
            (None, None),
            ('a later build', None),  # read as none rather than refuse the Mac
            ('Battery', None),
            (3, None),
            (True, None),
            ({'by': 'battery'}, None),
            (['battery'], None),
        ):
            self.assertEqual(
                validate_summary({**r, 'pause': given}, 24)['pause'], read, repr(given)
            )
        # Nothing else changes with it: the reason stays what the Mac sent.
        self.assertEqual(validate_summary({**r, 'pause': 'battery'}, 24)['reason'], 'by-you')

    def test_reason_codes_from_guardians_verdict_and_the_load_error(self):
        class Guardian:
            def __init__(self, result):
                self.result = result

            def latest(self, now=None):
                return self.result

        def reason(verdict=None, runs=()):
            result = {'at': self.now, 'verdict': verdict, 'darkRuns': list(runs)}
            with patch.object(self.c, 'guardian_verdict', Guardian(result if verdict else None)):
                return local_summary(self.c, 24, self.now)['reason']

        # No paid job in the last 10 minutes (setUp's one, 200 s ago, goes): reasons apply.
        self.c.history.db.execute("DELETE FROM opt_credits WHERE id=1")
        self.assertEqual(local_summary(self.c, 24, self.now)['recentPaidJobs'], 0)
        self.assertIsNone(reason())
        self.assertIsNone(reason({'code': 'earning', 'reasons': []}))
        self.assertEqual(reason({'code': 'paused', 'reasons': ['user_stopped']}), 'by-you')
        self.assertEqual(
            reason({'code': 'unknown', 'reasons': ['darkbloom_updating']}), 'update'
        )
        self.assertEqual(reason({'code': 'offline', 'reasons': []}), 'not-running')
        self.assertEqual(reason({'code': 'not_eligible', 'reasons': []}), 'not-counted')
        bloomgauge = [{'ongoing': True, 'cause': 'bloomgauge'}]
        self.assertEqual(reason({'code': 'offline', 'reasons': []}, bloomgauge), 'by-bloomgauge')
        # A finished run explains nothing now.
        self.assertEqual(
            reason({'code': 'offline', 'reasons': []}, [{'ongoing': False, 'cause': 'bloomgauge'}]),
            'not-running',
        )
        self.assertEqual(
            reason({'code': 'unknown', 'reasons': ['network_outage']}), 'darkbloom-side'
        )
        routed = {'code': 'base_only', 'reasons': ['demand_held'], 'quiet': {'normal': False}}
        self.assertEqual(reason(routed), 'not-routed')
        # The model's normal quiet (long requests) is no problem; nor is a quiet network.
        self.assertIsNone(reason({**routed, 'quiet': {'normal': True}}))
        self.assertIsNone(reason({'code': 'base_only', 'reasons': ['demand_fell']}))
        # While BloomGauge switches models there is no reason to give.
        self.c.optimizer.state['pending'] = {'model': 'x'}
        self.assertIsNone(reason({'code': 'paused', 'reasons': ['user_stopped']}))
        self.c.optimizer.state.pop('pending')
        stopped = {'code': 'paused', 'reasons': ['user_stopped']}
        offline = {'code': 'offline', 'reasons': []}
        outage = {'code': 'unknown', 'reasons': ['network_outage']}
        uncounted = {'code': 'not_eligible', 'reasons': []}
        # Unknown jobs (a stale credit feed): "not routed", "not counted" and "Darkbloom side" need
        # a count to back them (a paid Mac is earning, whatever the network says); the hard states
        # still say why (Guardian > the pace).
        self.c.snapshot['earnings']['status'] = 'stale'
        self.assertIsNone(local_summary(self.c, 24, self.now)['recentPaidJobs'])
        self.assertIsNone(reason(routed))
        self.assertIsNone(reason(uncounted))
        self.assertIsNone(reason(outage))
        self.assertEqual(reason(stopped), 'by-you')
        self.assertEqual(reason(offline), 'not-running')
        self.c.snapshot['earnings']['status'] = 'ok'
        # A paid job 3 minutes ago (BK Main, Oct 6): a hard state still wins, so stopped by you
        # right after it says so; only Guardian's soft verdicts give way to paid jobs.
        self.c.history.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            ('private-account', 30, 'provider-one', self.now - 180, 'gemma', 1000, 10),
        )
        self.assertEqual(local_summary(self.c, 24, self.now)['recentPaidJobs'], 1)
        self.assertEqual(reason(stopped), 'by-you')
        self.assertEqual(reason(offline), 'not-running')
        self.assertEqual(reason(offline, bloomgauge), 'by-bloomgauge')
        for verdict in (routed, uncounted, outage):
            with self.subTest(verdict=verdict['code']):
                self.assertIsNone(reason(verdict))
        self.c.history.db.execute('DELETE FROM opt_credits WHERE id=30')
        # Darkbloom's last load of the selected model failed (and nothing loaded since).
        self.c.snapshot['provider']['tracking']['counting'] = False
        self.c.optimizer.raw = {
            'advertised_models': ['gemma'],
            'warm_models': [],
            'started_at': self.now - 300,
            'written_at': self.now,
            'last_model_load_error': {'model': 'gemma', 'at': self.now - 60, 'message': 'x'},
        }
        self.assertEqual(reason(), 'load-failed')
        self.assertEqual(reason({'code': 'not_eligible', 'reasons': []}), 'load-failed')
        # An error from before this session's start is old news.
        self.c.optimizer.raw['started_at'] = self.now - 30
        self.assertIsNone(reason())
        # A reason passes through My Macs from a peer's summary.
        self.c.machines.fetcher = lambda u, h: self.report(h, reason='not-routed', recentPaidJobs=0)
        self.connect()
        peer = self.settled()['machines'][1]['report']
        self.assertEqual((peer['reason'], peer['recentPaidJobs']), ('not-routed', 0))

    def test_fleet_names_its_models_from_this_macs_catalog(self):
        # The phone painted a peer's model from its id ("Qwen3.5 9B") while the board used the
        # catalog's name (Oct 6): /api/machines carries the catalog names for every model shown.
        self.c.optimizer.catalog = [
            {'id': 'gemma', 'display_name': 'Gemma 4 26B'},
            {'id': 'qwen3.5-35b-a3b', 'display_name': 'Qwen 3.5 35B A3B'},
            {'id': 'unlisted', 'display_name': 'Not on any Mac'},
            {'id': 'nameless'},
            {'id': 'raw-id', 'display_name': 'raw-id'},
            'not a row',
        ]
        self.assertEqual(self.settled()['names'], {'gemma': 'Gemma 4 26B'})
        self.c.machines.fetcher = lambda u, h: self.report(
            h, models=['qwen3.5-35b-a3b', 'nameless', 'raw-id'], modelCount=3
        )
        self.connect()
        self.assertEqual(
            self.settled()['names'],
            {'gemma': 'Gemma 4 26B', 'qwen3.5-35b-a3b': 'Qwen 3.5 35B A3B'},
        )
        # No catalog yet: no names, and the page names models from their ids.
        self.c.optimizer.catalog = []
        self.assertEqual(self.settled()['names'], {})

    def test_live_pace_is_the_30_minute_window_with_5_from_an_older_mac(self):
        # This build's pulse has the steady 30-minute window: the pace and its split use it.
        self.c.snapshot['pulse']['windows']['1800'] = {
            'ratePerHour': 0.12, 'start': self.now - 1800, 'end': self.now,
        }  # fmt: skip
        self.c.history.db.execute(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            ('private-account', 9, 'provider-one', self.now - 1000, 'm01', 300000, 100),
        )  # outside the 5 minutes, inside the 30
        self.c.snapshot['pulse']['models'] = ['gemma', 'm01']
        r = local_summary(self.c, 24, self.now)
        self.assertEqual((r['ratePerHour'], r['rateWindowSeconds']), (0.12, 1800))
        self.assertEqual([x['model'] for x in r['modelRates']], ['m01', 'gemma'])
        self.assertAlmostEqual(r['modelRates'][0]['ratePerHour'], 0.12 * 3 / 4)
        self.assertEqual(validate_summary(r, 24)['rateWindowSeconds'], 1800)
        # A peer on an older BloomGauge sends no window: its pace was over 5 minutes.
        old = self.report(ratePerHour=0.2)
        del old['rateWindowSeconds']
        self.assertEqual(validate_summary(old, 24)['rateWindowSeconds'], 300)
        self.c.machines.fetcher = lambda u, h: old
        self.connect()
        fleet = self.settled()
        self.assertAlmostEqual(fleet['ratePerHour'], 0.32)
        self.assertEqual(fleet['rateWindows'], [300, 1800])
        self.assertEqual(
            [m['report']['rateWindowSeconds'] for m in fleet['machines']], [1800, 300]
        )
        # An older pulse (no 30-minute window) still reads its 5 minutes, and says so.
        del self.c.snapshot['pulse']['windows']['1800']
        r = local_summary(self.c, 24, self.now)
        self.assertEqual((r['ratePerHour'], r['rateWindowSeconds']), (0.15, 300))
        for odd in ('1800', 1800.0, True, 0, 10**6):
            with self.subTest(odd=odd), self.assertRaises(ValueError):
                validate_summary({**r, 'rateWindowSeconds': odd}, 24)

    def test_older_peer_summary_still_reads_and_its_pair_is_not_split_evenly(self):
        r = self.report(models=['a', 'b'], ratePerHour=0.2)
        for key in ('modelCount', 'modelRates', 'strategy'):
            del r[key]
        v = validate_summary(r, 24)
        self.assertEqual((v['modelCount'], v['modelRates'], v['strategy']), (2, None, None))
        self.c.machines.fetcher = lambda u, h: r
        self.connect()
        models = {m['model']: m for m in self.settled()['models']}
        self.assertEqual(models['a']['macs'], ['1' * 32])
        self.assertIsNone(models['a']['ratePerHour'])  # unknown, never a guessed 50/50
        self.assertAlmostEqual(models['gemma']['ratePerHour'], 0.15)

    def test_pair_persists_and_duplicate_self_rejected(self):
        self.c.machines.fetcher = lambda url, h: self.report(h)
        self.connect()
        loaded = Machines(self.c, clock=lambda: self.now)
        self.assertEqual(loaded.peers, self.c.machines.peers)
        loaded.close()
        with self.assertRaises(ValueError):
            self.connect()
        with self.assertRaises(ValueError):
            self.connect(url='https://second.test.ts.net:8443')
        self.c.machines.fetcher = lambda u, h: self.report(h, installation=self.c.installation)
        with self.assertRaises(ValueError):
            self.connect(url='https://self.test.ts.net:8443')
        self.assertEqual(len(self.c.machines.peers), 1)

    def test_a_mac_on_another_phone_port_pairs_reads_and_reloads_on_that_port(self):
        asked = []
        self.c.machines.fetcher = lambda url, h: asked.append(url) or self.report(h)
        self.connect(url='https://studio.test.ts.net')  # 443 without a port
        self.assertEqual(self.c.machines.peers[0]['url'], 'https://studio.test.ts.net:443')
        self.assertEqual(asked, ['https://studio.test.ts.net:443'])
        self.c.machines.action({'action': 'remove', 'installation': '1' * 32})
        self.connect(url='https://studio.test.ts.net:10000/')
        self.assertEqual(self.c.machines.peers[0]['url'], 'https://studio.test.ts.net:10000')
        loaded = Machines(self.c, clock=lambda: self.now)
        self.assertEqual(loaded.peers, self.c.machines.peers)
        loaded.close()
        for url in ('https://other.test.ts.net:80', 'https://other.test.ts.net:5252'):
            with self.assertRaises(ValueError):
                self.connect('Other', url)

    def test_mac_limit_and_removal_never_changes_optimizer(self):
        self.c.optimizer.state['mode'] = 'demand'
        self.c.machines.fetcher = lambda u, h: self.report(
            h, installation=f'{int(u.split("//")[1].split(".")[0]):032x}'
        )
        for i in range(1, LIMIT):
            self.connect(str(i), f'https://{i}.test.ts.net:8443')
        self.assertEqual(len(self.c.machines.peers), LIMIT - 1)
        with self.assertRaisesRegex(ValueError, f'up to {LIMIT} Macs'):
            self.connect('One too many', f'https://{LIMIT}.test.ts.net:8443')
        self.c.machines.action({'action': 'remove', 'installation': f'{1:032x}'})
        self.assertEqual(len(self.c.machines.peers), LIMIT - 2)
        self.assertEqual(self.c.optimizer.state['mode'], 'demand')

    def test_the_page_accepts_the_limit_the_backend_sends(self):
        # components/dashboard/my-macs.tsx throws away a reply whose `limit` is outside its range.
        root = Path(__file__).resolve().parent.parent
        page = (root / 'components/dashboard/my-macs.tsx').read_text()
        found = re.search(r'd\.limit >= (\d+) &&\s+d\.limit <= (\d+) &&', page)
        self.assertIsNotNone(found, 'the page no longer checks `limit` the way this test reads it')
        self.assertTrue(int(found.group(1)) <= LIMIT <= int(found.group(2)))
        self.assertEqual(self.c.machines.snapshot()['limit'], LIMIT)

    def test_connected_total_and_duplicate_physical_device(self):
        self.c.machines.fetcher = lambda u, h: self.report(h)
        self.connect()
        r = self.settled()
        self.assertEqual(r['included'], 2)
        self.assertEqual(r['knownInferenceUsd'], 0.2)
        self.assertTrue(r['complete'])
        self.c.machines.fetcher = lambda u, h: self.report(
            h, device=local_summary(self.c, h, self.now)['deviceKey']
        )
        self.now += 16
        self.c.snapshot['at'] = self.now
        r = self.settled()
        self.assertEqual(r['included'], 1)
        self.assertEqual(r['machines'][1]['status'], 'duplicate-device')

    def test_failed_connection_keeps_history_but_excludes_total(self):
        self.c.machines.fetcher = lambda u, h: self.report(h)
        self.connect()
        self.settled()
        self.c.machines.fetcher = lambda *args: (_ for _ in ()).throw(ValueError('secret error'))
        self.now += 16
        self.c.snapshot['at'] = self.now
        r = self.settled()
        self.assertEqual(r['machines'][1]['status'], 'unreachable')
        self.assertIsNotNone(r['machines'][1]['report'])
        self.assertFalse(r['complete'])
        self.assertEqual(r['included'], 1)
        self.assertNotIn('secret error', json.dumps(r))

    def test_identity_change_is_not_silently_trusted(self):
        self.c.machines.fetcher = lambda u, h: self.report(h)
        self.connect()
        self.settled()
        self.now += 16
        self.c.snapshot['at'] = self.now
        self.c.machines.fetcher = lambda u, h: self.report(h, installation='2' * 32)
        r = self.settled()
        self.assertEqual(r['machines'][1]['status'], 'identity-changed')
        self.assertEqual(r['included'], 1)

    def test_peer_work_is_read_only_coalesced_and_bounded(self):
        self.c.machines.fetcher = lambda u, h: self.report(h)
        self.connect()
        with patch.object(
            self.c.optimizer, 'runner', side_effect=AssertionError('No provider control')
        ):
            for i in range(25):
                self.c.machines.snapshot((1, 24, 168)[i % 3], remote=True)
            self.assertLessEqual(len(self.c.machines.pending), 4)
            self.assertFalse(self.c.machines.snapshot(remote=True)['canManage'])


class MachineHTTPTests(unittest.TestCase):
    setUp = test_remote.RemoteHTTPTests.setUp
    tearDown = test_remote.RemoteHTTPTests.tearDown
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def test_owner_only_read_local_only_connections_action_header_and_origins(self):
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(server, '/api/machines', headers) as response:
                r = json.load(response)
                self.assertEqual(r['canManage'], server is self.local)
                self.assertEqual(len(r['machines']), 1)
            with self.read(server, '/api/machines/summary', headers) as response:
                self.assertEqual(json.load(response)['schema'], 1)
        for path in ('/api/machines', '/api/machines/summary'):
            self.denied(self.phone, path, {'Host': test_remote.HOST + ':8443'})
            self.denied(
                self.phone, path, {**self.headers, 'Tailscale-User-Login': 'different@example.com'}
            )
        payload = json.dumps({'action': 'rename', 'name': 'Studio'}).encode()
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'machines'}
        self.denied(
            self.phone,
            '/api/machines',
            {**self.headers, **headers, 'Origin': 'https://' + test_remote.HOST + ':8443'},
            payload,
        )
        self.denied(self.local, '/api/machines', {'Content-Type': 'application/json'}, payload)
        self.denied(
            self.local, '/api/machines', {**headers, 'Origin': 'https://evil.example'}, payload
        )
        with self.read(self.local, '/api/machines', headers, payload) as response:
            self.assertTrue(json.load(response)['saved'])
        with self.read(self.local, '/api/machines/summary') as response:
            self.assertEqual(json.load(response)['name'], 'Studio')

    def test_bad_ranges_and_preview_cannot_connect_to_real_peers(self):
        for q in ('hours=2', 'hours=nan', 'hours=24&hours=1', 'url=x'):
            with self.assertRaises(urllib.error.HTTPError) as error:
                self.read(self.local, '/api/machines?' + q)
            self.assertEqual(error.exception.code, 400)
        self.local.RequestHandlerClass.setup_preview = True
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'machines'}
        payload = json.dumps(
            {'action': 'add', 'name': 'Mac', 'url': 'https://test.test.ts.net:8443'}
        ).encode()
        self.denied(self.local, '/api/machines', headers, payload)


if __name__ == '__main__':
    unittest.main()
