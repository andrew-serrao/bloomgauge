"""A copied install forgets the IDs and links that belong to the Mac it came from."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from browser_view import CACHE_KEY as BROWSER_VIEW_KEY
import copied_identities
from collector import Collector
from history import History
from installation import HOST_KEY, KEY
from pay_sharing import AUTO, CACHE_KEY as PAY_KEY
from usage_reporting import STATE_FILENAME

ID, SECRET = 'a' * 32, 'b' * 64


def sharing(enabled=True, **extra):
    return {
        'enabled': enabled,
        'id': ID,
        'secret': SECRET,
        'lastSentAt': 100,
        'tried': True,
        **extra,
    }


class CopiedIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.h = History(':memory:')

    def tearDown(self):
        self.tmp.cleanup()

    def test_pooled_pay_sharing_keeps_its_choice_with_a_new_id_and_nothing_sent(self):
        for choice in (True, AUTO):
            self.h.cache(PAY_KEY, sharing(choice, models=3))
            self.assertEqual(copied_identities.reset(self.h, None, 500), ['pay-sharing'])
            record = self.h.cache(PAY_KEY)
            self.assertEqual(record['enabled'], choice)
            self.assertNotEqual(record['id'], ID)
            self.assertNotEqual(record['secret'], SECRET)
            self.assertRegex(record['id'], r'^[0-9a-f]{32}$')
            self.assertRegex(record['secret'], r'^[0-9a-f]{64}$')
            self.assertIsNone(record['lastSentAt'])
            self.assertNotIn('tried', record)
            self.assertEqual(record['models'], 3)

    def test_an_off_waiting_to_delete_the_original_macs_copy_just_stays_off(self):
        self.h.cache(PAY_KEY, sharing(False, deleteAt=5))
        copied_identities.reset(self.h, None, 500)
        self.assertEqual(self.h.cache(PAY_KEY), {'enabled': False, 'changedAt': 500})

    def test_nothing_chosen_stays_nothing(self):
        self.assertEqual(copied_identities.reset(self.h, None, 500), [])
        self.assertIsNone(self.h.cache(PAY_KEY))
        self.assertIsNone(self.h.cache(BROWSER_VIEW_KEY))

    def test_browser_view_goes_off_and_forgets_the_link_without_revoking_it(self):
        self.h.cache(BROWSER_VIEW_KEY, {'on': True, 'token': 'x' * 43, 'revoke': []})
        self.assertEqual(copied_identities.reset(self.h, None, 500), ['browser-view'])
        self.assertEqual(self.h.cache(BROWSER_VIEW_KEY), {'on': False, 'token': None, 'revoke': []})

    def test_the_usage_report_state_is_removed_and_a_missing_one_is_fine(self):
        directory = self.root / 'usage'
        directory.mkdir()
        (directory / STATE_FILENAME).write_text('{}')
        self.assertEqual(copied_identities.reset(self.h, directory, 500), ['usage-reporting'])
        self.assertFalse((directory / STATE_FILENAME).exists())
        self.assertEqual(copied_identities.reset(self.h, directory, 500), [])

    def test_the_collector_resets_them_when_its_data_came_from_another_mac(self):
        data = self.root / 'history.sqlite3'
        (self.root / 'usage').mkdir()
        (self.root / 'usage' / STATE_FILENAME).write_text('{}')
        h = History(data)
        h.cache(KEY, 'c' * 32)
        h.cache(HOST_KEY, 'z' * 64)
        h.cache(PAY_KEY, sharing())
        h.close()
        with patch('collector.mac_host', lambda: 'y' * 64):
            c = Collector(self.root, data_path=data)
        try:
            self.assertNotEqual(c.installation, 'c' * 32)
            self.assertNotEqual(c.history.cache(PAY_KEY)['id'], ID)
            self.assertFalse((self.root / 'usage' / STATE_FILENAME).exists())
        finally:
            c.close()
            c.history.close()
        # The same Mac again: nothing more is reset.
        h = History(data)
        h.cache(PAY_KEY, sharing())
        h.close()
        with patch('collector.mac_host', lambda: 'y' * 64):
            c = Collector(self.root, data_path=data)
        try:
            self.assertEqual(c.history.cache(PAY_KEY)['id'], ID)
        finally:
            c.close()
            c.history.close()


if __name__ == '__main__':
    unittest.main()
