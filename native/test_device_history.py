"""One history across Darkbloom device-key changes (DESIGN-NEXT §2): when the provider roster
verifies a new key on this Mac, this Mac's rows move from its earlier keys to the new one, so the
30-day home rule, learning, excursions and the ledger read the whole history, in any mode. A new
Mac set up from another Mac's backup (also a new key, same account) starts its own."""

import pathlib
import re
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import optimizer
import test_field_reports as field
from history import History
from optimizer_store import OptimizerStore, device_id, device_tables

ACCOUNT, OLD, NEW, HOST = 'acct', 'old-key', 'new-key', 'this-mac'
T0 = 1_790_000_000 // 60 * 60

# Every history table keyed by one Mac's device key. A new table with account and device
# columns joins the move automatically; add it here once its device column is confirmed to be
# this Mac's key (DESIGN-NEXT §2).
DEVICE_TABLES = {
    'autopilot_enrollments',
    'autopilot_minutes',
    'autopilot_picks',
    'concurrency_observations',
    'demand_alert_events',
    'demand_alert_state',
    'demand_curve_observations',
    'demand_observed',
    'demand_switch_runs',
    'earnings_forecast_observations',
    'energy_minutes',
    'manager_excursions',
    'model_switch_alerts',
    'opportunity_observations',
    'opt_events',
    'opt_minutes',
    'opt_ready_minutes',
    'opt_residency',
    'optimizer_decisions',
    'predictive_observations',
    'pulse_connections',
}
# Older databases also hold projection_mix_minutes (no code writes it since 8cb7ebf); it moves
# too, harmlessly, since device_tables() reads the live schema.


def minute(store, device, at, model='a', account=ACCOUNT):
    store.sample(account, device, at, at + 30, model, 1, 10, True, all_warm=True)
    store.sample(account, device, at + 30, at + 60, model, 0, 0, False, all_warm=True)
    store.h.db.commit()


def rows_under(store, device, account=ACCOUNT, table='opt_ready_minutes'):
    return store.h.db.execute(
        'SELECT COUNT(*) FROM "%s" WHERE account=? AND device=?' % table, (account, device)
    ).fetchone()[0]


class TableListTests(unittest.TestCase):
    def test_the_tables_that_move_are_the_known_ones(self):
        found = set()
        for path in pathlib.Path(__file__).parent.glob('*.py'):
            if path.name.startswith('test_'):
                continue
            text = path.read_text()
            for match in re.finditer(r'CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\(', text):
                depth, end = 1, match.end()
                while depth:  # the column list, up to its balancing parenthesis
                    depth += {'(': 1, ')': -1}.get(text[end], 0)
                    end += 1
                columns = re.sub(r'\([^()]*\)', '', text[match.end() : end - 1])
                names = {c.split()[0] for c in columns.split(',') if c.split()}
                if {'account', 'device'} <= names:
                    found.add(match.group(1))
        self.assertEqual(found, DEVICE_TABLES)

    def test_device_tables_reads_the_schema(self):
        store = OptimizerStore(History(':memory:'))
        tables = set(device_tables(store.h.db))
        self.assertTrue({'opt_minutes', 'opt_ready_minutes', 'opt_events', 'opt_residency'} <= tables)
        self.assertFalse({'opt_identity', 'opt_device_keys', 'opt_key_merges'} & tables)


class FollowKeyTests(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.store = OptimizerStore(self.h)
        self.verify(OLD, T0)
        self.store.identity(OLD, 'provider-old')
        self.store.credits(
            ACCOUNT,
            [
                {
                    'id': i,
                    'provider_id': 'provider-old',
                    'created_at': datetime.fromtimestamp(T0 + i * 60 + 10, timezone.utc).isoformat(),
                    'model': 'a',
                    'amount_micro_usd': 5000,
                }
                for i in range(30)
            ],
            T0 + 3600,
        )
        for i in range(30):
            minute(self.store, OLD, T0 + i * 60)
        self.store.event(ACCOUNT, OLD, T0 + 5, 'switch', 'a', 'x', downtime=12)

    def verify(self, device, at, host=HOST, **kwargs):
        return self.store.follow_key(ACCOUNT, device, host, at, **kwargs)

    def evidence(self, device):
        return self.store.evidence(ACCOUNT, device, T0, T0 + 3600, T0 + 3600)

    def test_nothing_to_do_while_the_key_stays(self):
        self.assertEqual(self.verify(OLD, T0 + 60), {})
        self.assertEqual(rows_under(self.store, OLD), 30)

    def test_moves_every_table_and_evidence_reads_the_same(self):
        before = self.evidence(OLD)
        self.assertTrue(before)
        moved = self.verify(NEW, T0 + 3600)
        self.assertEqual(moved['opt_ready_minutes'], 30)
        self.assertEqual(moved['opt_events'], 1)
        self.assertEqual(moved['opt_identity'], 1)
        self.assertEqual(self.evidence(NEW), before)
        for table in device_tables(self.h.db):
            self.assertEqual(rows_under(self.store, OLD, table=table), 0, table)
        # Credits still attribute through the old provider id.
        self.store.identity(NEW, 'provider-new')
        providers = {
            r[0] for r in self.h.db.execute('SELECT provider FROM opt_identity WHERE device=?', (NEW,))
        }
        self.assertEqual(providers, {'provider-old', 'provider-new'})

    def test_small_batches_move_everything_and_stop(self):
        minute(self.store, NEW, T0 + 29 * 60)  # the restart minute, under both keys
        moved = self.verify(NEW, T0 + 3600, batch=4)
        self.assertEqual(moved['opt_ready_minutes'], 29)
        self.assertEqual(rows_under(self.store, OLD), 1)  # stays behind
        self.assertEqual(rows_under(self.store, NEW), 30)

    def test_idempotent_chained_and_a_key_that_comes_back(self):
        self.verify(NEW, T0 + 3600)
        self.assertEqual(self.verify(NEW, T0 + 3660), {})
        self.verify('third-key', T0 + 7200)
        self.assertEqual(rows_under(self.store, 'third-key'), 30)
        # Darkbloom can use its keychain key again: the history follows it back.
        self.verify(OLD, T0 + 9000)
        self.assertEqual(rows_under(self.store, OLD), 30)
        self.assertEqual(rows_under(self.store, 'third-key'), 0)

    def test_only_this_account(self):
        minute(self.store, OLD, T0, account='other-account')
        self.verify(NEW, T0 + 3600)
        self.assertEqual(rows_under(self.store, OLD, 'other-account'), 1)

    def test_each_account_follows_its_own_keys(self):
        # Signed in to Y for a while (key B), then back to X (key C), then Y again (key D).
        minute(self.store, 'key-b', T0, account='Y')
        self.store.follow_key('Y', 'key-b', HOST, T0 + 100)
        self.verify('key-c', T0 + 200)
        self.store.follow_key('Y', 'key-d', HOST, T0 + 300)
        self.assertEqual(rows_under(self.store, 'key-c'), 30)  # X's history
        self.assertEqual(rows_under(self.store, 'key-d', 'Y'), 1)  # Y's history
        self.assertEqual(rows_under(self.store, OLD), 0)
        self.assertEqual(rows_under(self.store, 'key-b', 'Y'), 0)

    def test_merge_false_only_records_the_key(self):
        self.assertEqual(self.verify(NEW, T0 + 3600, merge=False), {})
        self.assertEqual(rows_under(self.store, OLD), 30)
        self.assertTrue(self.verify(NEW, T0 + 3660))
        self.assertEqual(rows_under(self.store, NEW), 30)

    def test_another_macs_key_or_an_unrecorded_one_is_not_merged(self):
        # This Mac's data came from another Mac's backup: its key was verified over there.
        self.assertEqual(self.verify(NEW, T0 + 3600, host='new-mac'), {})
        self.assertEqual(rows_under(self.store, OLD), 30)
        # A key used before keys were recorded.
        minute(self.store, 'legacy-key', T0)
        self.verify('another-key', T0 + 3700)
        self.assertEqual(rows_under(self.store, 'legacy-key'), 1)
        # No hardware id: nothing recorded, nothing moved.
        self.assertEqual(self.verify('key-4', T0 + 3800, host=''), {})
        self.assertIsNone(
            self.h.db.execute("SELECT 1 FROM opt_device_keys WHERE device='key-4'").fetchone()
        )

    def test_a_key_first_seen_on_another_mac_takes_nothing(self):
        self.verify('restored-key', T0 + 100, host='old-mac')
        self.assertEqual(self.verify('restored-key', T0 + 3600), {})
        self.assertEqual(rows_under(self.store, OLD), 30)

    def test_a_failed_move_resumes_and_leaves_no_key_behind(self):
        real = OptimizerStore._move_rows
        calls = []

        def flaky(store, table, *args):
            calls.append(table)
            if len(calls) == 3:
                raise RuntimeError('disk')
            return real(store, table, *args)

        with patch.object(OptimizerStore, '_move_rows', flaky):
            with self.assertRaises(RuntimeError):
                self.verify('middle-key', T0 + 3600)
        # Darkbloom changes key again before the next verification: both earlier keys follow.
        moved = self.verify(NEW, T0 + 3700)
        self.assertTrue(moved)
        for key in (OLD, 'middle-key'):
            for table in device_tables(self.h.db):
                self.assertEqual(rows_under(self.store, key, table=table), 0, (key, table))
        self.assertEqual(rows_under(self.store, NEW), 30)

    def test_pending_samples_survive_a_failed_batch(self):
        # sample() leaves its rows for a later commit; a failed batch must not discard them.
        self.store.sample(ACCOUNT, NEW, T0 + 3960, T0 + 3990, 'a', 1, 1, True, all_warm=True)
        with patch('optimizer_store.device_tables', return_value=['missing_table']):
            with self.assertRaises(Exception):
                self.verify(NEW, T0 + 4000)
        self.h.db.rollback()
        self.assertEqual(rows_under(self.store, NEW), 1)


class HostTests(unittest.TestCase):
    def test_a_failed_read_is_retried_later_and_a_good_one_kept(self):
        opt = optimizer.Optimizer.__new__(optimizer.Optimizer)
        with patch('optimizer.mac_host', side_effect=['', 'abc', 'zzz']) as read:
            self.assertEqual(opt.mac_host(0), '')
            self.assertEqual(opt.mac_host(100), '')  # not before 10 minutes
            self.assertEqual(opt.mac_host(700), 'abc')
            self.assertEqual(opt.mac_host(9999), 'abc')
        self.assertEqual(read.call_count, 2)

    def test_ioreg_output(self):
        out = '  "IOPlatformUUID" = "12345678-ABCD-4000-8000-0123456789AB"\n'
        with patch('optimizer._HOST', ''), patch(
            'optimizer.subprocess.run', return_value=type('R', (), {'stdout': out})()
        ):
            self.assertRegex(optimizer.mac_host(), '^[0-9a-f]{64}$')
        with patch('optimizer._HOST', ''), patch('optimizer.subprocess.run', side_effect=OSError):
            self.assertEqual(optimizer.mac_host(), '')


class SwitchInProgressTests(field.Restart):
    """A switch writes its result and events under the key it started with, so the history
    moves only after it finishes, and before the manager adopts the new key."""

    rotate = field.AppUpdateTests.rotate

    def setUp(self):
        super().setUp()
        self.o.host = HOST
        self.old = self.o.state['device']
        self.o.store.follow_key('acct', self.old, HOST, self.now - 86400)
        for i in range(10):
            minute(self.o.store, self.old, int(self.now - 86400) // 60 * 60 + i * 60, account='acct')

    def rows(self, device):
        return rows_under(self.o.store, device, 'acct')

    def test_waits_for_the_switch_then_moves_before_adoption(self):
        self.rotate()
        self.o.state['pending'] = {'model': 'b'}
        self.o.follow_device_key('acct', self.new_device, self.now)  # the refresh, mid-switch
        self.assertEqual(self.rows(self.old), 10)
        self.assertEqual(self.o.key_waiting, ('acct', self.new_device))
        # The switch writes its result under the key it started with, then finishes.
        self.o.store.event('acct', self.old, self.now + 5, 'switched', 'b', 'done')
        self.o.state['pending'] = None
        self.o.device_identity_ok, self.o.identity_device = True, self.new_device
        self.at(15)
        self.assertIsNone(self.o.key_waiting)
        self.assertEqual((self.rows(self.old), self.rows(self.new_device)), (0, 10))
        self.assertEqual(
            self.h.db.execute(
                "SELECT device FROM opt_events WHERE kind='switched'"
            ).fetchone()[0],
            self.new_device,
        )
        self.assertEqual(self.o.state['device'], self.new_device)
        self.assertIn('history carried over', self.events('manager-notice')[-1])


    def test_a_stale_waiting_key_is_dropped(self):
        self.rotate()
        self.o.state['pending'] = {'model': 'b'}
        self.o.follow_device_key('acct', self.new_device, self.now)
        self.o.state['pending'] = None
        self.o.identity_device = 'a-later-key'  # Darkbloom restarted again meanwhile
        self.o.follow_waiting_key(self.now + 5)
        self.assertIsNone(self.o.key_waiting)
        self.assertEqual(self.rows(self.old), 10)  # nothing pulled into the stale key


class ManagerNoticeTests(field.Restart):
    rotate = field.AppUpdateTests.rotate

    def adopt(self):
        self.rotate()
        self.o.device_identity_ok, self.o.identity_device = True, self.new_device
        self.at(0)
        self.assertEqual(self.o.state['device'], self.new_device)
        return self.events('manager-notice')[-1]

    def test_says_the_history_carried_over(self):
        self.o.key_history = {'device': device_id({'attestation_public_key': 'rotated-public-key'})}
        self.assertIn('history carried over', self.adopt())

    def test_says_nothing_about_history_when_it_did_not_move(self):
        self.assertNotIn('history', self.adopt())


if __name__ == '__main__':
    unittest.main()
