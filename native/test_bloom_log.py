"""Backend logging: repeats suppressed per handler, warnings kept for diagnostics."""

import logging
import tempfile
import unittest
from pathlib import Path

import bloom_log


class BloomLogTests(unittest.TestCase):
    def test_file_log_recent_warnings_and_repeat_suppression(self):
        root = logging.getLogger('bloom')
        root.handlers.clear()
        root._bloom_configured = False
        bloom_log.recent.clear()
        with tempfile.TemporaryDirectory() as tmp:
            bloom_log.setup(Path(tmp) / 'history.sqlite3')
            log = logging.getLogger('bloom.test')
            for _ in range(5):
                try:
                    raise ValueError('boom')
                except ValueError:
                    log.exception('Loop failed')
            log.warning('Something else')
            for h in root.handlers:
                h.flush()
            text = (Path(tmp) / 'logs' / 'bloom.log').read_text()
            self.assertEqual(text.count('Loop failed'), 1)
            self.assertIn('Something else', text)
            self.assertEqual(
                [w['message'] for w in bloom_log.recent_warnings()],
                ['Loop failed', 'Something else'],
            )
            self.assertEqual(bloom_log.recent_warnings()[0]['error'], 'ValueError')
            for h in list(root.handlers):
                h.close()
                root.removeHandler(h)
            root._bloom_configured = False

    def test_a_module_left_out_is_logged_once_logging_is_set_up(self):
        """BK Main's review of Wave 2: optional Guardian modules are imported before the app
        sets up logging, when 'bloom' drops everything. A module that is there but can't load
        is written when setup() runs (then at once); an absent one is never logged."""
        root = logging.getLogger('bloom')
        saved = (list(root.handlers), getattr(root, '_bloom_configured', False), root.propagate)
        root.handlers.clear()
        root._bloom_configured = False
        bloom_log.recent.clear()
        del bloom_log._early[:]

        def restore():
            for h in list(root.handlers):
                h.close()
                root.removeHandler(h)
            root.handlers.extend(saved[0])
            root._bloom_configured, root.propagate = saved[1], saved[2]
            del bloom_log._early[:]
            bloom_log.recent.clear()

        self.addCleanup(restore)
        log = logging.getLogger('bloom.test')

        def fails(error):
            try:
                raise error
            except Exception as caught:
                return caught

        absent = fails(ModuleNotFoundError("No module named 'guardian_x'", name='guardian_x'))
        bloom_log.left_out(absent, 'guardian_x', log, 'X is off: guardian_x could not load')
        inside = fails(ModuleNotFoundError("No module named 'helper'", name='helper'))
        bloom_log.left_out(inside, 'guardian_y', log, 'Y is off: guardian_y could not load')
        with tempfile.TemporaryDirectory() as tmp:
            bloom_log.setup(Path(tmp) / 'history.sqlite3')
            self.assertEqual(bloom_log._early, [])
            broken = fails(RuntimeError('broken on purpose'))
            bloom_log.left_out(broken, 'guardian_z', log, 'Z is off: guardian_z could not load')
            for h in root.handlers:
                h.flush()
            text = (Path(tmp) / 'logs' / 'bloom.log').read_text()
        self.assertNotIn('X is off', text)  # absent: the public tree
        self.assertIn('Y is off: guardian_y could not load', text)  # from before setup()
        self.assertIn("ModuleNotFoundError: No module named 'helper'", text)
        self.assertIn('RuntimeError: broken on purpose', text)
        self.assertEqual(
            [(w['message'], w['error']) for w in bloom_log.recent_warnings()],
            [
                ('Y is off: guardian_y could not load', 'ModuleNotFoundError'),
                ('Z is off: guardian_z could not load', 'RuntimeError'),
            ],
        )


if __name__ == '__main__':
    unittest.main()
