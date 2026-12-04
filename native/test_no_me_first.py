"""BloomGauge's `darkbloom start` keeps Darkbloom serving while BloomGauge pre-warms (me first, 0.10.11)."""
import json
import pathlib
import tempfile
import unittest

import manager
from model_combinations import default_config_path

OPTS = ['--local-endpoint', '--port', '8000', '--bind', '127.0.0.1']


class NoMeFirst(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def mac(self, version='0.10.13', toml="[local]\nmode = 'both'\nport = 8000\n"):
        state = self.home / '.darkbloom/daemon-state.json'
        state.parent.mkdir(parents=True, exist_ok=True)
        if version is not None:
            state.write_text(json.dumps({'version': version}))
        if toml is not None:
            path = default_config_path(self.home)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(toml)

    def test_adds_flag_on_affected_mac(self):
        # Andrew's Mac, Nov 16: 0.10.13, [local] mode both, no me_first.
        self.mac()
        self.assertEqual(manager.start_options(self.home, OPTS), OPTS + ['--no-me-first'])

    def test_older_provider_gets_no_unknown_flag(self):
        self.mac(version='0.10.10')
        self.assertEqual(manager.start_options(self.home, OPTS), OPTS)

    def test_unknown_version_unchanged(self):
        self.mac(version=None)
        self.assertEqual(manager.start_options(self.home, OPTS), OPTS)

    def test_without_local_endpoint_unchanged(self):
        self.mac()
        self.assertEqual(manager.start_options(self.home, ['--port', '8000']), ['--port', '8000'])

    def test_saved_choice_respected(self):
        for value in ('true', 'false'):
            self.mac(toml="[local]\nmode = 'both'\nme_first = %s\n" % value)
            self.assertEqual(manager.start_options(self.home, OPTS), OPTS, value)

    def test_unreadable_toml_unchanged(self):
        self.mac(toml=None)
        self.assertEqual(manager.start_options(self.home, OPTS), OPTS)

    def test_idle_timeout_path_also_adds(self):
        self.mac(toml="[backend]\nidle_timeout_mins = 30\n[local]\nmode = 'both'\n")
        got = manager.start_options(self.home, OPTS + ['--idle-timeout', '60'])
        self.assertEqual(got, OPTS + ['--no-me-first'])


if __name__ == '__main__':
    unittest.main()
