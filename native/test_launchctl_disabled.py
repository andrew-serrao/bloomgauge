"""`launchctl print-disabled gui/<uid>` read for the provider's launch agent (Oct 1).

macOS 27 prints an override as `"io.darkbloom.provider" => disabled` / `=> enabled`; older macOS
printed `=> true` / `=> false`. BloomGauge matched only `=> true`, so on Andrew's Mac (27.0.1) a
user's stop (Darkbloom's Pause, `darkbloom stop`) never read as disabled. Only the provider's own
label counts: Andrew's Mac lists dev.darkbloom.provider as disabled while io.darkbloom.provider
runs.
"""

import os
import subprocess
import unittest
from unittest.mock import Mock, patch

from optimizer import Optimizer, launch_agent_disabled

ANDREW = (
    'disabled services = {\n'
    '\t\t"io.darkbloom.provider" => enabled\n'
    '\t\t"io.darkbloom.watchdog" => enabled\n'
    '\t\t"dev.darkbloom.provider" => disabled\n'
    '\t}\n'
)


def listing(*rows):
    return 'disabled services = {\n%s\t}\n' % ''.join('\t\t"%s" => %s\n' % r for r in rows)


class ParseTests(unittest.TestCase):
    def test_andrew_s_mac_reads_enabled(self):
        # Exactly what Andrew's Mac printed on Oct 1, Darkbloom running and earning.
        self.assertIs(launch_agent_disabled(ANDREW), False)

    def test_the_modern_form(self):
        self.assertIs(launch_agent_disabled(listing(('io.darkbloom.provider', 'disabled'))), True)
        self.assertIs(launch_agent_disabled(listing(('io.darkbloom.provider', 'enabled'))), False)
        stopped = ANDREW.replace('provider" => enabled', 'provider" => disabled')
        self.assertIs(launch_agent_disabled(stopped), True)

    def test_the_legacy_form(self):
        self.assertIs(launch_agent_disabled(listing(('io.darkbloom.provider', 'true'))), True)
        self.assertIs(launch_agent_disabled(listing(('io.darkbloom.provider', 'false'))), False)
        # Without the tabs, and with a trailing comma, as some releases print it.
        self.assertIs(launch_agent_disabled('"io.darkbloom.provider" => true,\n'), True)

    def test_words_in_any_case(self):
        self.assertIs(launch_agent_disabled(listing(('io.darkbloom.provider', 'Disabled'))), True)
        self.assertIs(launch_agent_disabled(listing(('io.darkbloom.provider', 'FALSE'))), False)

    def test_no_override_is_enabled(self):
        # launchd lists only labels with an override; a job without one is enabled.
        self.assertIs(launch_agent_disabled('disabled services = {\n\t}\n'), False)
        self.assertIs(launch_agent_disabled(''), False)
        self.assertIs(launch_agent_disabled(listing(('com.apple.ftpd', 'disabled'))), False)

    def test_only_the_provider_s_own_label_counts(self):
        for label in (
            'dev.darkbloom.provider',
            'io.darkbloom.watchdog',
            'io.darkbloom.provider.helper',
            'xio.darkbloom.provider',
            'io-darkbloom-provider',
        ):
            with self.subTest(label=label):
                for word in ('disabled', 'true'):
                    text = listing((label, word), ('io.darkbloom.provider', 'enabled'))
                    self.assertIs(launch_agent_disabled(text), False)
                    self.assertIs(launch_agent_disabled(listing((label, word))), False)

    def test_unknown_word_reads_as_enabled_and_is_logged_once(self):
        # Callers treat None as "hold" (no reloads, restores or Resume), so a future macOS word
        # must not read as unknown: enabled, as before Oct 1, and one warning per word.
        import optimizer
        optimizer.UNKNOWN_WORDS_LOGGED.clear()
        for word in ('maybe', '1', '0', '', 'off'):
            with self.subTest(word=word), patch.object(optimizer, 'log') as log:
                text = '\t\t"io.darkbloom.provider" => %s\n' % word
                self.assertIs(launch_agent_disabled(text), False)
                self.assertIs(launch_agent_disabled(text), False)
                self.assertEqual(log.warning.call_count, 1)
        # A word missing at the end of the line never borrows the next line's.
        cut = '\t\t"io.darkbloom.provider" =>\n\t\t"io.darkbloom.watchdog" => disabled\n'
        self.assertIs(launch_agent_disabled(cut), False)

    def test_text_that_cannot_say_is_unknown(self):
        self.assertIsNone(launch_agent_disabled(None))
        self.assertIsNone(launch_agent_disabled(b'"io.darkbloom.provider" => disabled'))

    def test_lines_that_disagree_are_unknown(self):
        text = listing(('io.darkbloom.provider', 'enabled'), ('io.darkbloom.provider', 'true'))
        self.assertIsNone(launch_agent_disabled(text))
        same = listing(('io.darkbloom.provider', 'disabled'), ('io.darkbloom.provider', 'true'))
        self.assertIs(launch_agent_disabled(same), True)


class ServiceDisabledTests(unittest.TestCase):
    """Optimizer.service_disabled runs the read-only `launchctl print-disabled` only."""

    def disabled(self, stdout=None, error=None):
        o = Optimizer.__new__(Optimizer)
        o.runner = Mock(
            side_effect=error,
            return_value=subprocess.CompletedProcess([], 0, stdout=stdout, stderr=''),
        )
        value = o.service_disabled()
        [call] = o.runner.call_args_list
        self.assertEqual(call.args[0], ['/bin/launchctl', 'print-disabled', 'gui/%d' % os.getuid()])
        self.assertTrue(call.kwargs['check'])
        return value

    def test_both_forms(self):
        self.assertIs(self.disabled(ANDREW), False)
        self.assertIs(self.disabled(listing(('io.darkbloom.provider', 'disabled'))), True)
        self.assertIs(self.disabled(listing(('io.darkbloom.provider', 'true'))), True)
        self.assertIs(self.disabled(listing(('io.darkbloom.provider', 'false'))), False)

    def test_launchctl_that_fails_is_unknown(self):
        for error in (
            subprocess.CalledProcessError(1, 'launchctl'),
            subprocess.TimeoutExpired('launchctl', 5),
            OSError('no launchctl'),
        ):
            with self.subTest(error=type(error).__name__):
                self.assertIsNone(self.disabled(error=error))
        self.assertIsNone(self.disabled(stdout=None))


class FakeFormTests(unittest.TestCase):
    """The simulator prints what macOS 27 prints by default; 'legacy' keeps the old form."""

    def fake(self, form=None):
        from fake_darkbloom import FakeDarkbloom

        db = FakeDarkbloom.__new__(FakeDarkbloom)
        db.disabled_form = form or 'modern'
        return db

    def test_modern_by_default_with_andrew_s_other_labels(self):
        db = self.fake()
        db.disabled = False
        self.assertEqual(db.print_disabled(), ANDREW)
        db.disabled = True
        text = db.print_disabled()
        self.assertIn('"io.darkbloom.provider" => disabled', text)
        self.assertIs(launch_agent_disabled(text), True)

    def test_the_legacy_switch(self):
        db = self.fake('legacy')
        for disabled in (False, True):
            db.disabled = disabled
            text = db.print_disabled()
            self.assertIn('=> %s' % ('true' if disabled else 'false'), text)
            self.assertIs(launch_agent_disabled(text), disabled)


if __name__ == '__main__':
    unittest.main()
