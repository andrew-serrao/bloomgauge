"""Per-install id and edition flag, with temporary history and config only."""

from pathlib import Path
import re
import tempfile
import unittest

from history import History
from installation import HOST_KEY, KEY, installation_id, personal_edition


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_id_is_random_hex_and_survives_reopen(self):
        h = History(self.root / 'history.sqlite')
        first = installation_id(h)
        self.assertRegex(first, r'^[a-f0-9]{32}$')
        self.assertEqual(installation_id(h), first)
        h.close()
        h = History(self.root / 'history.sqlite')
        self.assertEqual(installation_id(h), first)
        self.assertNotEqual(installation_id(History(':memory:')), first)
        h.close()

    def test_invalid_saved_id_is_replaced(self):
        h = History(':memory:')
        for bad in ('short', 'A' * 32, 42, None):
            with self.subTest(bad=bad):
                h.cache(KEY, bad)
                value = installation_id(h)
                self.assertTrue(re.fullmatch(r'[a-f0-9]{32}', value))
                self.assertEqual(h.cache(KEY), value)

    def test_a_disk_image_copied_to_another_mac_gets_a_new_id_there(self):
        path = self.root / 'history.sqlite'
        h = History(path)
        original = installation_id(h, 'a' * 64)
        self.assertEqual(h.cache(HOST_KEY), 'a' * 64)
        self.assertEqual(installation_id(h, 'a' * 64), original)  # the same Mac: kept
        h.close()
        # The image's history arrives on Macs with other hardware: each makes its own, once.
        ids = set()
        for host in ('b' * 64, 'c' * 64, 'd' * 64):
            copy = self.root / (host[0] + '.sqlite')
            copy.write_bytes(path.read_bytes())
            h = History(copy)
            first = installation_id(h, host)
            ids.add(first)
            self.assertNotEqual(first, original)
            self.assertEqual(installation_id(h, host), first)
            self.assertEqual(h.cache(HOST_KEY), host)
            h.close()
        self.assertEqual(len(ids), 3)

    def test_an_id_from_before_the_hardware_was_recorded_is_kept_and_tied_to_this_mac(self):
        h = History(':memory:')
        h.cache(KEY, 'e' * 32)
        self.assertEqual(installation_id(h, 'a' * 64), 'e' * 32)
        self.assertEqual(h.cache(HOST_KEY), 'a' * 64)
        self.assertNotEqual(installation_id(h, 'b' * 64), 'e' * 32)  # now it can tell

    def test_an_unreadable_hardware_id_changes_nothing(self):
        h = History(':memory:')
        first = installation_id(h, 'a' * 64)
        self.assertEqual(installation_id(h, ''), first)
        self.assertEqual(h.cache(HOST_KEY), 'a' * 64)
        fresh = installation_id(History(':memory:'), '')  # never read: an id, no hardware yet
        self.assertRegex(fresh, r'^[a-f0-9]{32}$')

    def test_an_id_copied_from_another_mac_is_replaced_once_the_hardware_can_be_read(self):
        h = History(':memory:')
        installation_id(h, 'a' * 64)
        h.cache(HOST_KEY, 'z' * 64)  # copied here from another Mac
        moved = installation_id(h, '')  # unreadable: kept (nothing to compare)
        again = installation_id(h, 'b' * 64)  # read now: differs from z, so replaced
        self.assertNotEqual(again, moved)
        self.assertEqual(installation_id(h, 'b' * 64), again)

    def test_only_a_personal_config_enables_the_personal_edition(self):
        config = self.root / 'product-config.json'
        self.assertFalse(personal_edition(config))  # dev runs have no config
        for text, expected in (
            ('{"edition": "personal"}', True),
            ('{"edition": "free"}', False),
            ('[]', False),
            ('not json', False),
        ):
            with self.subTest(text=text):
                config.write_text(text)
                self.assertIs(personal_edition(config), expected)


if __name__ == '__main__':
    unittest.main()
