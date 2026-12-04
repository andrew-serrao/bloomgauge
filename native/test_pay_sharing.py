"""Pay summaries' consent (pay_sharing.py; Andrew, Oct 3 11:48): part of "anonymous usage data",
on with a new install's Agree on the setup screen, on for an updated Mac without its own choice
while anonymous usage data is on (Andrew, Oct 7), else asked once (together with anonymous usage
data, or on its own, never after a No thanks to usage data), the switch in More → Help &
feedback, a test build and the setup preview; what a summary counts (loaded and serving minutes
only, Andrew Oct 3); replies the website didn't accept and the chip family it accepts; plus the
Models screen's "built from N Macs" line and where N comes from.
Temporary history and files only. Nothing reaches the network: every send goes through a stub,
and urllib's opener fails the test if anything tries the real one."""

from contextlib import ExitStack
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
from unittest.mock import patch
import urllib.error
import urllib.request

import build_priors
import feature_counts as fc
from history import History
import installation
from optimizer_store import OptimizerStore
import pay_sharing
import shared_priors
import test_remote
import test_usage_http
from ttft_history import TtftHistory

TOKEN = 'a' * 36 + '-' + 'b' * 36
CLASS = 'M5 Pro|33-64'
CURVE = {'level': 0.16, 'exponent': 0.6, 'range': [0.8, 1.2], 'hours': 200, 'periods': 400}
DAY = 86400
# A Mac that shared before beta 52 (from the old card or More → Help → About): sent at least once.
OLD_OPT_IN = {
    'enabled': True,
    'id': 'a' * 32,
    'secret': 'b' * 64,
    'lastSentAt': 1_790_000_000,
    'attemptAt': 1_790_000_000,
    'models': 2,
}


def no_network(*args, **kwargs):
    raise AssertionError('pay summaries tried the real network')


def priors_file(folder, counts=None, **extra):
    """A shared-priors.json with one curve and, unless None, a macsByHardware record."""
    data = {
        'schema': 1,
        'models': {'gemma': {'level': 0.1, 'exponent': 0.5, 'range': [0.8, 1.2]}},
        **extra,
    }
    if counts is not None:
        data['macsByHardware'] = counts
    path = Path(folder) / ('priors-%d.json' % len(list(Path(folder).iterdir())))
    path.write_text(json.dumps(data))
    return path


class Site:
    """The stubbed website: answers by method, and every request it got, decoded."""

    def __init__(self):
        self.answers = {'POST': 200, 'DELETE': 204}
        self.requests = []

    def __call__(self, method, url, body, headers, timeout):
        self.requests.append((method, json.loads(body), headers['Authorization']))
        return self.answers[method]

    def methods(self):
        return [method for method, _, _ in self.requests]


class ConsentTests(unittest.TestCase):
    def setUp(self):
        guard = mock.patch.object(urllib.request, 'build_opener', no_network)
        guard.start()
        self.addCleanup(guard.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.history = History(Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.history.close)
        self.c = SimpleNamespace(history=self.history, hardware_class=lambda: CLASS)
        self.wall = 1_790_000_000
        self.curves = {}  # this Mac's curves: none until it has 2+ steady warm hours
        self.site = Site()
        self.usage_data = False  # anonymous usage data (feature_counts.FeatureCounts.on)

    def make(self, **kwargs):
        options = {
            'transport': self.site,
            'now': lambda: self.wall,
            'curves_source': lambda now: dict(self.curves),
            'priors': priors_file(self.tmp.name, {CLASS: 3}),
            'sharing': lambda: self.usage_data,
            'darkbloom_version': lambda: None,
        }
        options.update(kwargs)
        return pay_sharing.PaySharing(self.c, **options)

    def saved(self):
        return self.history.cache(pay_sharing.CACHE_KEY)

    def test_an_updated_install_without_a_choice_is_off_and_sends_nothing(self):
        share = self.make()
        self.assertIsNone(share.choice())
        self.assertTrue(share.undecided())
        self.assertEqual(
            share.status(),
            {
                'schema': 2,
                'available': True,
                'on': False,
                'macsLikeThis': 3,
                'daysLikeThis': share.days(),
            },
        )
        share.tick()
        self.assertEqual(self.site.requests, [])
        self.assertIsNone(self.saved())  # nothing kept either

    def test_agree_is_on_and_the_first_summary_waits_for_a_model(self):
        share = self.make()
        self.assertTrue(share.agree()['on'])
        saved = self.saved()
        self.assertRegex(saved['id'], r'^[0-9a-f]{32}$')
        self.assertRegex(saved['secret'], r'^[0-9a-f]{64}$')
        self.assertEqual(self.site.requests, [])  # Agree itself sends nothing
        # No model to summarize yet: nothing goes out, looked at again in six hours.
        share.tick()
        self.assertEqual(self.site.requests, [])
        self.wall += pay_sharing.RETRY_AFTER - 1
        self.curves = {'gemma': CURVE}
        share.tick()
        self.assertEqual(self.site.requests, [])
        self.wall += 1
        share.tick()
        method, body, auth = self.site.requests[0]
        self.assertEqual(method, 'POST')
        self.assertEqual(body['id'], saved['id'])
        self.assertEqual(body['models'], {'gemma': CURVE})
        self.assertEqual(auth, 'Bearer ' + saved['secret'])
        # Then weekly.
        self.wall += pay_sharing.SEND_EVERY - 1
        share.tick()
        self.assertEqual(len(self.site.requests), 1)
        self.wall += 1
        share.tick()
        self.assertEqual(len(self.site.requests), 2)

    def test_which_minutes_counted_and_the_darkbloom_version_go_out_when_known(self):
        share = self.make(darkbloom_version=lambda: '0.9.22')
        share.agree()
        self.curves = {'gemma': CURVE}
        share.basis = 'verdict'
        share.tick()
        body = self.site.requests[0][1]
        self.assertEqual((body['basis'], body['darkbloomVersion']), ('verdict', '0.9.22'))

    def test_neither_field_is_sent_when_unknown(self):
        share = self.make()
        share.agree()
        self.curves = {'gemma': CURVE}
        share.tick()
        body = self.site.requests[0][1]
        self.assertNotIn('basis', body)
        self.assertNotIn('darkbloomVersion', body)

    def test_the_default_darkbloom_version_reads_daemon_state_and_never_raises(self):
        with tempfile.TemporaryDirectory() as home:
            Path(home, '.darkbloom').mkdir()
            Path(home, '.darkbloom/daemon-state.json').write_text('{"version": "0.9.22-rc1"}')
            with mock.patch('pathlib.Path.home', return_value=Path(home)):
                self.assertEqual(pay_sharing.PaySharing._darkbloom_version(), '0.9.22')
            with mock.patch('pathlib.Path.home', return_value=Path(home, 'none')):
                self.assertIsNone(pay_sharing.PaySharing._darkbloom_version())

    def test_the_demand_bands_go_out_with_the_curve(self):
        bins = [None, [1.5, 0.02], [3.0, 0.05], None, None, None, None, [0.5, 0.4]]
        share = self.make()
        share.agree()
        self.curves = {'gemma': {**CURVE, 'bins': bins}}
        share.tick()
        self.assertEqual(self.site.requests[0][1]['models'], {'gemma': {**CURVE, 'bins': bins}})

    def test_a_models_ttft_goes_out_with_its_curve(self):
        ttft = {'p50': 480, 'p90': 910, 'hours': 6.5}
        share = self.make()
        share.agree()
        self.curves = {'gemma': {**CURVE, 'ttft': ttft}, 'qwen': CURVE}
        share.tick()
        models = self.site.requests[0][1]['models']
        self.assertEqual(models['gemma']['ttft'], ttft)
        self.assertNotIn('ttft', models['qwen'])

    def test_a_summary_over_the_websites_size_limit_drops_the_models_with_the_fewest_hours(self):
        bins = [[1.0, 0.0123]] * 8
        self.curves = {
            'model-%02d-' % i + 'x' * 185: {**CURVE, 'hours': 300 - i, 'bins': bins} for i in range(32)
        }
        share = self.make()
        share.agree()
        share.tick()
        body = self.site.requests[0][1]
        self.assertLessEqual(len(pay_sharing.PaySharing._encode(body)), pay_sharing.MAX_BODY)
        kept = sorted(body['models'])
        self.assertTrue(0 < len(kept) < 32)
        self.assertEqual(kept, sorted(self.curves)[: len(kept)])  # the most hours are kept

    def test_agree_and_answers_never_change_a_choice(self):
        for record in (OLD_OPT_IN, {'enabled': False, 'changedAt': 1}):
            with self.subTest(record=record):
                self.history.cache(pay_sharing.CACHE_KEY, record)
                share = self.make()
                for change in (
                    share.agree,
                    lambda: share.answer(True),
                    lambda: share.answer(False),
                ):
                    change()
                    self.assertEqual(self.saved(), record)
                self.assertIs(share.undecided(), False)
        self.assertEqual(self.site.requests, [])

    def test_the_old_cards_answer_and_unreadable_records_are_off(self):
        share = self.make()
        # "Not now" to the old "Improve starting estimates" card: off, never asked.
        self.history.cache(
            pay_sharing.LEGACY_INVITATION_KEY,
            {'schema': 1, 'closed': True, 'closedBy': 'dismiss', 'closedAt': 5},
        )
        self.assertEqual(share.choice(), 'off')
        share.agree()
        share.answer(True)
        self.assertIsNone(self.saved())
        self.assertFalse(share.status()['on'])
        # Shared from that card and still on: on.
        self.history.cache(pay_sharing.CACHE_KEY, OLD_OPT_IN)
        self.assertEqual(share.choice(), 'on')
        # A record that can't be read is off (fails closed), and never sends.
        for bad in ({'enabled': True, 'id': 'x', 'secret': 'y'}, [], 'on', {'enabled': 'yes'}):
            with self.subTest(bad=bad):
                self.history.cache(pay_sharing.CACHE_KEY, bad)
                self.assertEqual(share.choice(), 'off')
                share.tick()
        self.assertEqual(self.site.requests, [])

    def test_the_quiet_asks_answer_only_while_there_is_no_choice(self):
        share = self.make()
        self.assertTrue(share.answer(True)['on'])  # Sure
        self.assertTrue(share.answer(False)['on'])  # a second answer changes nothing
        self.history.db.execute('DELETE FROM cache WHERE key=?', (pay_sharing.CACHE_KEY,))
        self.history.db.commit()
        self.assertFalse(share.answer(False)['on'])  # No thanks
        self.assertEqual(self.saved()['enabled'], False)
        self.assertFalse(share.answer(True)['on'])  # never asked again
        self.assertEqual(self.site.requests, [])  # neither sends or deletes anything
        with self.assertRaises(ValueError):
            share.answer('yes')

    def test_the_switch_off_is_off_at_once_and_deletes_the_websites_copy_when_it_answers(self):
        share = self.make()
        share.agree()
        # Never tried to send: nothing on the website, nothing to delete.
        self.assertFalse(share.set_on(False)['on'])
        self.assertEqual(self.site.requests, [])
        self.assertEqual(self.saved(), {'enabled': False, 'changedAt': self.wall})
        # On again from the switch: a new ID, and the first send happens from the tick.
        self.assertTrue(share.set_on(True)['on'])
        self.curves = {'gemma': CURVE}
        self.site.answers['POST'] = 503  # tried, unconfirmed: the website may still have it
        share.tick()
        ident, secret = self.saved()['id'], self.saved()['secret']
        # The website doesn't answer the deletion: off anyway, nothing more is sent, and the ID
        # and secret stay until the website confirms.
        self.site.answers['DELETE'] = 500
        with self.assertLogs('bloom.pay_sharing', 'WARNING'):
            self.assertFalse(share.set_on(False)['on'])
        self.assertEqual(share.choice(), 'off')
        self.assertFalse(share.undecided())
        self.assertTrue(pay_sharing.deleting(self.saved()))
        self.assertEqual((self.saved()['id'], self.saved()['secret']), (ident, secret))
        self.assertEqual(self.site.methods(), ['POST', 'DELETE'])
        # Off again meanwhile: tried again at once (the same reply isn't logged again that day),
        # the ID still kept.
        self.assertFalse(share.set_on(False)['on'])
        self.assertEqual(self.saved()['id'], ident)
        self.assertEqual(self.site.methods(), ['POST', 'DELETE', 'DELETE'])
        # The tick tries again after six hours, never sooner, and never sends a summary.
        self.wall += pay_sharing.RETRY_AFTER - 1
        share.tick()
        self.assertEqual(self.site.methods(), ['POST', 'DELETE', 'DELETE'])
        self.wall += 1
        self.site.answers['DELETE'] = 404  # already gone counts as deleted
        share.tick()
        self.assertEqual(self.site.methods(), ['POST', 'DELETE', 'DELETE', 'DELETE'])
        self.assertEqual(
            self.site.requests[-1][1:], ({'schema': 1, 'id': ident}, 'Bearer ' + secret)
        )
        changed = self.saved()['changedAt']
        self.assertEqual(self.saved(), {'enabled': False, 'changedAt': changed})  # forgotten
        self.assertEqual(share.choice(), 'off')
        self.wall += pay_sharing.SEND_EVERY
        share.tick()
        self.assertEqual(len(self.site.requests), 4)

    def test_the_switch_off_offline_and_on_again_before_the_deletion(self):
        share = self.make(network_enabled=False)  # no website: the deletion waits
        self.history.cache(pay_sharing.CACHE_KEY, OLD_OPT_IN)
        self.assertFalse(share.set_on(False)['on'])
        self.assertTrue(pay_sharing.deleting(self.saved()))
        self.assertEqual(self.site.requests, [])
        # On again: the same ID (its summary on the website is replaced, not doubled).
        self.assertTrue(share.set_on(True)['on'])
        self.assertEqual(self.saved()['id'], OLD_OPT_IN['id'])
        self.assertIsNone(self.saved()['deleteAt'])
        self.assertEqual(share.choice(), 'on')

    def test_the_switch_off_waits_for_a_send_in_progress_then_says_busy(self):
        share = self.make()
        share.agree()
        with patch.object(pay_sharing, 'OFF_WAIT', 0.01):
            with share.lock:  # a send in progress
                for on in (True, False):
                    with self.assertRaises(pay_sharing.SharingError) as busy:
                        share.set_on(on)
                    self.assertEqual(busy.exception.status, 'busy')
            self.assertFalse(share.set_on(False)['on'])

    def test_a_mac_that_shared_before_stays_on_and_off_deletes_its_copy(self):
        self.history.cache(pay_sharing.CACHE_KEY, OLD_OPT_IN)
        share = self.make()
        self.assertTrue(share.status()['on'])
        self.assertFalse(share.undecided())
        self.assertFalse(share.action({'enabled': False})['on'])
        self.assertEqual(
            self.site.requests, [('DELETE', {'schema': 1, 'id': 'a' * 32}, 'Bearer ' + 'b' * 64)]
        )

    def test_the_phone_may_turn_it_off_never_on(self):
        share = self.make()
        with self.assertRaises(pay_sharing.SharingError) as refused:
            share.action({'enabled': True}, remote=True)
        self.assertEqual(refused.exception.status, 'phone')
        self.assertEqual(str(refused.exception), 'Turn this on in BloomGauge on your Mac.')
        self.assertIsNone(share.choice())
        share.agree()
        self.assertFalse(share.action({'enabled': False}, remote=True)['on'])
        for bad in ({'enabled': 'yes'}, {}, {'enabled': True, 'x': 1}, [], None):
            with self.assertRaises(ValueError):
                share.action(bad)

    def test_the_setup_preview_and_a_test_build_keep_and_send_nothing(self):
        folder = Path(self.tmp.name) / 'bundle'
        folder.mkdir()
        config = folder / 'product-config.json'
        config.write_text(json.dumps({'edition': 'personal', 'testBuild': True}))
        with patch.object(installation.test_build, '__defaults__', (config,)):
            test_build = self.make()
        for share in (self.make(enabled=False), test_build):
            with self.subTest(enabled=share.enabled):
                self.assertFalse(share.enabled)
                self.assertFalse(share.undecided())  # never asked
                self.assertEqual(share.agree()['available'], False)
                share.answer(True)
                with self.assertRaises(pay_sharing.SharingError):
                    share.set_on(True)
                self.assertIsNone(self.saved())
        # Even a Mac that shared before sends nothing from a test build.
        self.history.cache(pay_sharing.CACHE_KEY, {**OLD_OPT_IN, 'lastSentAt': 1})
        self.curves = {'gemma': CURVE}
        test_build.tick()
        self.assertFalse(test_build.status()['on'])
        self.assertEqual(self.site.requests, [])

    def test_network_off_sends_nothing(self):
        share = self.make(network_enabled=False)
        share.agree()
        self.curves = {'gemma': CURVE}
        share.tick()
        self.assertEqual(self.site.requests, [])

    # -- anonymous usage data decides when there is no own choice (Andrew, Oct 7) -------------

    def test_the_consent_matrix(self):
        """Effective state and whether the quiet ask may ask, by own choice and anonymous usage
        data. An own choice always wins; without one, anonymous usage data decides."""
        legacy = {'schema': 1, 'closed': True, 'closedBy': 'dismiss', 'closedAt': 5}
        cases = (
            # (own record, legacy "Not now", usage data on) -> (on, choice, asked)
            (None, False, False, (False, None, True)),  # updated Mac, usage data off
            (None, False, True, (True, None, False)),  # updated Mac, usage data on
            (OLD_OPT_IN, False, False, (True, 'on', False)),  # own yes
            (OLD_OPT_IN, False, True, (True, 'on', False)),
            ({'enabled': False, 'changedAt': 1}, False, True, (False, 'off', False)),  # own no
            ({'enabled': False, 'changedAt': 1}, False, False, (False, 'off', False)),
            (None, True, True, (False, 'off', False)),  # "Not now" to the old card
        )
        for record, old_card, usage, expected in cases:
            with self.subTest(record=record, old_card=old_card, usage=usage):
                with self.history.lock:
                    self.history.db.execute(
                        'DELETE FROM cache WHERE key IN (?,?)',
                        (pay_sharing.CACHE_KEY, pay_sharing.LEGACY_INVITATION_KEY),
                    )
                    self.history.db.commit()
                if record is not None:
                    self.history.cache(pay_sharing.CACHE_KEY, record)
                if old_card:
                    self.history.cache(pay_sharing.LEGACY_INVITATION_KEY, legacy)
                self.usage_data = usage
                share = self.make()
                self.assertEqual(
                    (share.status()['on'], share.choice(), share.undecided()), expected
                )
        # The setup preview and a test build: off whatever anonymous usage data says.
        self.assertFalse(self.make(enabled=False).on())
        # An error reading anonymous usage data is off (fails closed).
        self.history.db.execute('DELETE FROM cache')
        self.history.db.commit()

        def broken():
            raise RuntimeError('unreadable')

        self.assertFalse(self.make(sharing=broken).on())
        self.assertFalse(self.make(sharing=lambda: 'yes').on())
        self.assertFalse(self.make(sharing=None).on())

    def test_an_updated_mac_with_usage_data_on_sends_and_gets_its_id_at_the_first_send(self):
        self.usage_data = True
        share = self.make()
        self.assertTrue(share.status()['on'])
        self.assertIsNone(self.saved())  # nothing made before the first send
        share.tick()  # no model yet: an ID, nothing sent, looked at again in six hours
        saved = self.saved()
        self.assertEqual(saved['enabled'], pay_sharing.AUTO)
        self.assertRegex(saved['id'], r'^[0-9a-f]{32}$')
        self.assertRegex(saved['secret'], r'^[0-9a-f]{64}$')
        self.assertIsNone(share.choice())  # still no choice of its own
        self.assertFalse(share.undecided())  # never asked: it is on already
        # An older build reads this record as off (a downgrade fails closed).
        self.assertFalse(pay_sharing.valid_on(saved))
        self.assertEqual(self.site.requests, [])
        self.curves = {'gemma': CURVE}
        self.wall += pay_sharing.RETRY_AFTER
        share.tick()
        method, body, auth = self.site.requests[0]
        self.assertEqual(
            (method, body['id'], auth), ('POST', saved['id'], 'Bearer ' + saved['secret'])
        )
        self.assertEqual(self.saved()['lastSentAt'], self.wall)
        # Weekly, with the same ID.
        self.wall += pay_sharing.SEND_EVERY
        share.tick()
        self.assertEqual([b['id'] for _, b, _ in self.site.requests], [saved['id']] * 2)
        # agree, a Sure or the switch on make it the person's own, keeping the ID.
        share.agree()
        self.assertEqual(share.choice(), 'on')
        self.assertEqual(self.saved()['id'], saved['id'])

    def test_usage_data_turned_off_stops_at_once_and_deletes_the_websites_copy(self):
        self.usage_data = True
        self.curves = {'gemma': CURVE}
        share = self.make()
        share.tick()
        first = self.saved()
        self.assertEqual(self.site.methods(), ['POST'])
        self.usage_data = False
        self.assertFalse(share.status()['on'])  # at once
        self.assertFalse(share.undecided())  # not asked while its copy is still to delete
        self.site.answers['DELETE'] = 503
        with self.assertLogs('bloom.pay_sharing', 'WARNING') as logged:
            share.tick()
        self.assertEqual(self.site.methods(), ['POST', 'DELETE'])
        self.assertEqual(
            self.site.requests[-1][1:],
            ({'schema': 1, 'id': first['id']}, 'Bearer ' + first['secret']),
        )
        self.assertEqual(
            self.saved()['lastError'], {'method': 'DELETE', 'status': 503, 'at': self.wall}
        )
        self.assertEqual(
            logged.output, ['WARNING:bloom.pay_sharing:Pay summary deletion not accepted (503)']
        )
        # Tried again after six hours, never sooner; nothing more is sent meanwhile.
        self.wall += pay_sharing.RETRY_AFTER - 1
        share.tick()
        self.assertEqual(self.site.methods(), ['POST', 'DELETE'])
        self.wall += 1
        self.site.answers['DELETE'] = 404  # already gone counts as deleted
        share.tick()
        self.assertEqual(self.site.methods(), ['POST', 'DELETE', 'DELETE'])
        self.assertEqual(self.saved(), {'enabled': pay_sharing.AUTO, 'changedAt': self.wall})
        self.assertIsNone(share.choice())
        self.assertTrue(share.undecided())  # its ID forgotten: the quiet ask may ask now
        share.tick()
        self.assertEqual(len(self.site.requests), 3)
        # Usage data on again: a new ID.
        self.usage_data = True
        self.wall += pay_sharing.RETRY_AFTER
        share.tick()
        self.assertEqual(self.site.methods()[-1], 'POST')
        self.assertNotEqual(self.site.requests[-1][1]['id'], first['id'])

    def test_usage_data_off_before_anything_was_sent_forgets_without_a_request(self):
        self.usage_data = True
        share = self.make()
        share.tick()  # an ID, nothing to send yet
        self.usage_data = False
        share.tick()
        self.assertEqual(self.saved(), {'enabled': pay_sharing.AUTO, 'changedAt': self.wall})
        self.assertEqual(self.site.requests, [])

    def test_an_own_choice_always_wins_over_usage_data(self):
        # No thanks (own off): usage data on later changes nothing, and nothing is sent.
        share = self.make()
        share.answer(False)
        self.usage_data = True
        self.curves = {'gemma': CURVE}
        share.tick()
        self.assertFalse(share.status()['on'])
        self.assertEqual(self.site.requests, [])
        # Own on: usage data off later changes nothing either.
        self.history.cache(pay_sharing.CACHE_KEY, OLD_OPT_IN)
        self.usage_data = False
        self.wall += pay_sharing.SEND_EVERY
        share.tick()
        self.assertTrue(share.status()['on'])
        self.assertEqual(self.site.methods(), ['POST'])

    def test_the_switch_while_following_usage_data(self):
        self.usage_data = True
        self.curves = {'gemma': CURVE}
        share = self.make()
        share.tick()
        ident = self.saved()['id']
        # On: the person's own now, with the same ID (the website's copy is replaced).
        self.assertTrue(share.set_on(True)['on'])
        self.assertEqual((share.choice(), self.saved()['id']), ('on', ident))
        # Off: the website's copy is deleted first, then off for good, whatever usage data says.
        self.history.cache(pay_sharing.CACHE_KEY, {**self.saved(), 'enabled': pay_sharing.AUTO})
        self.assertFalse(share.set_on(False)['on'])
        self.assertEqual(self.site.methods(), ['POST', 'DELETE'])
        self.assertEqual(share.choice(), 'off')

    def test_a_stale_pages_no_thanks_while_following_is_off_at_once_and_deletes_the_copy(self):
        self.usage_data = True
        self.curves = {'gemma': CURVE}
        share = self.make()
        share.tick()
        ident = self.saved()['id']
        self.site.answers['DELETE'] = 500
        with self.assertLogs('bloom.pay_sharing', 'WARNING'):
            self.assertFalse(share.answer(False)['on'])  # off at once, usage data on or not
        self.assertEqual(share.choice(), 'off')
        self.assertTrue(pay_sharing.deleting(self.saved()))
        self.wall += pay_sharing.SEND_EVERY  # nothing more is sent; the deletion is retried
        self.site.answers['DELETE'] = 204
        share.tick()
        self.assertEqual(self.site.methods(), ['POST', 'DELETE', 'DELETE'])
        self.assertEqual(self.site.requests[-1][1], {'schema': 1, 'id': ident})
        self.assertFalse(pay_sharing.deleting(self.saved()))
        self.assertEqual(share.choice(), 'off')

    def test_a_reply_the_website_didnt_accept_is_kept_and_logged_once_a_day(self):
        share = self.make()
        share.agree()
        saved = self.saved()
        self.curves = {'gemma': CURVE}
        self.site.answers['POST'] = 400
        with self.assertLogs('bloom.pay_sharing', 'WARNING') as logged:
            share.tick()
            for _ in range(3):  # tried again every six hours: one line a day
                self.wall += pay_sharing.RETRY_AFTER
                share.tick()
            self.site.answers['POST'] = 503  # a different reply: logged at once
            self.wall += pay_sharing.RETRY_AFTER
            share.tick()
        self.assertEqual(
            logged.output,
            [
                'WARNING:bloom.pay_sharing:Pay summary upload not accepted (400)',
                'WARNING:bloom.pay_sharing:Pay summary upload not accepted (503)',
            ],
        )
        for line in logged.output:  # never the ID or secret
            self.assertNotIn(saved['id'], line)
            self.assertNotIn(saved['secret'], line)
        self.assertEqual(len(self.site.requests), 5)
        self.assertEqual(
            self.saved()['lastError'], {'method': 'POST', 'status': 503, 'at': self.wall}
        )
        self.assertIsNone(self.saved()['lastSentAt'])
        # No answer at all.
        self.site.answers['POST'] = None
        self.wall += pay_sharing.RETRY_AFTER
        with self.assertLogs('bloom.pay_sharing', 'WARNING') as logged:
            share.tick()
        self.assertEqual(
            logged.output,
            ['WARNING:bloom.pay_sharing:Pay summary upload not accepted (no answer)'],
        )
        self.assertEqual(self.saved()['lastError']['status'], None)
        # Accepted: the error is cleared.
        self.site.answers['POST'] = 200
        self.wall += pay_sharing.RETRY_AFTER
        share.tick()
        self.assertEqual(self.saved()['lastSentAt'], self.wall)
        self.assertIsNone(self.saved()['lastError'])

    def test_the_chip_family_is_one_the_website_accepts_or_other(self):
        share = self.make()
        share.agree()
        for chip, sent in (
            ('M1', 'M1'),
            ('M3 Max', 'M3 Max'),
            ('M4 Pro', 'M4 Pro'),
            ('M2 Ultra', 'M2 Ultra'),
            ('M12 Max', 'M12 Max'),
            ('Other', 'Other'),
            ('Apple M3 Max', 'Other'),
            ('M3 Max (16-core)', 'Other'),
            ('M3 max', 'Other'),
            ('M123', 'Other'),
            ('Intel Core i9', 'Other'),
            ('', 'Other'),
            (None, 'Other'),
            (3, 'Other'),
        ):
            with self.subTest(chip=chip):
                self.c.usage = SimpleNamespace(
                    metadata=lambda chip=chip: {'chipFamily': chip, 'memoryBand': '33-64'},
                    version='1.36.75',
                )
                self.assertEqual(share.payload(self.saved(), self.wall)['chipFamily'], sent)
        del self.c.usage


class LoadedOnlyTests(unittest.TestCase):
    """What a summary counts (BK Main, Oct 3, for Andrew's "only count Mac's ... that have the
    model loaded and can serve with no issues"): minutes the model was loaded and warm on this
    Mac, less the 5-minute epochs Darkbloom's own records call dark (no paid job from this Mac,
    no base reward), an epoch counted or left out whole (BK Guardian's review). Warm minutes
    without work count, at $0. A real history file, read the way the weekly send reads it; only
    the network's per-minute pressure is stubbed. Base rows land LATE seconds after the epoch
    they pay for ends, as real ones do (20-290 s)."""

    NOW = 1_791_000_000 // 1800 * 1800
    RATE = staticmethod(lambda pressure: 0.12 * pressure**0.7)  # $/h
    LATE = 140

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.history = History(Path(self.tmp.name) / 'history.sqlite3')
        self.addCleanup(self.history.close)
        self.store = OptimizerStore(self.history)
        self.store.identity('this-mac', 'provider-1')
        self.c = SimpleNamespace(
            history=self.history,
            demand_identity=lambda: ('acct', 'this-mac'),
            optimizer=SimpleNamespace(store=self.store),
            hardware_class=lambda: None,
        )
        self.pressure, self.serial = {}, 0
        self.sql(
            'INSERT INTO opt_coverage VALUES(?,?,?)', ('acct', self.NOW - 30 * DAY, self.NOW)
        )
        # Eight paid half hours over two days, at four network demands: the curve.
        self.day = self.NOW - 5 * DAY
        for day in range(2):
            for i, pressure in enumerate((0.2, 0.5, 1.0, 1.5)):
                start = self.day + day * DAY + i * 7200
                self.warm(start, pressure, paid=True)
                self.base(start)
        self.spare = self.day + 3 * DAY  # a quiet day for each test's own minutes

    def sql(self, statement, values):
        with self.history.lock:
            self.history.db.execute(statement, values)
            self.history.db.commit()

    def warm(self, start, pressure, paid, seconds=60, minutes=30, every=1):
        """Minutes with the model loaded on this Mac (seconds: of each minute), paid in every
        `every`-th minute when `paid`."""
        for k in range(minutes):
            at = start + k * 60
            self.sql(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'this-mac', at, 'gemma', seconds, 1, 100, seconds),
            )
            self.pressure[at] = pressure
            if paid and k % every == 0:
                self.job(at + 10, self.RATE(pressure) / 60 * every)

    def job(self, at, usd, provider='provider-1'):
        self.serial += 1
        self.sql(
            'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
            ('acct', self.serial, provider, at, 'gemma', round(usd * 1e6), 10),
        )

    def base(self, start, minutes=30, late=None, before=None):
        """A base reward settled for every epoch in [start, start + minutes), each row `late`
        seconds after its epoch ends; only rows already in by `before`."""
        late = self.LATE if late is None else late
        for end in range(start + 300, start + minutes * 60 + 1, 300):
            if before is not None and end + late >= before:
                continue
            self.serial += 1
            self.sql(
                'INSERT INTO credits VALUES(?,?,?,?,?,?)',
                ('acct', self.serial, end + late, 'base_reward', 1000, 0),
            )

    def summary(self, verdict=True):
        network = lambda view, models, start, end: {  # noqa: E731
            m: {at: {'pressure': p} for at, p in self.pressure.items()} for m in models
        }
        with ExitStack() as stack:
            stack.enter_context(patch.object(pay_sharing, 'network_minutes', network))
            if not verdict:
                stack.enter_context(patch.object(pay_sharing, 'guardian_verdict', None))
            share = pay_sharing.PaySharing(self.c, now=lambda: self.NOW)
            curve = share._own_curves(self.NOW)['gemma']
            self.basis = share.basis
            return curve['periods'], curve['hours'], curve['level']

    def dark(self, start=None, end=None):
        return pay_sharing.dark_minutes(
            self.history.db,
            'acct',
            'this-mac',
            self.NOW - 30 * DAY if start is None else start,
            self.NOW if end is None else end,
        )

    def test_the_paid_half_hours_alone(self):
        self.assertEqual(self.summary()[:2], (8, 4.0))

    def test_a_warm_half_hour_without_work_counts_at_zero(self):
        level = self.summary()[2]
        # Right after a paid half hour: loaded, base rewards paid, no job. Ready, not dark.
        self.warm(self.spare, 0.5, paid=True)
        self.base(self.spare)
        self.warm(self.spare + 1800, 0.5, paid=False)
        self.base(self.spare + 1800)
        periods, hours, after = self.summary()
        self.assertEqual((periods, hours), (10, 5.0))
        self.assertLess(after, level)  # its $0 pulls the curve down

    def test_dark_and_unloaded_half_hours_never_count(self):
        start = self.spare
        self.warm(start, 0.5, paid=True)
        self.base(start)
        # Loaded here, but Darkbloom paid no job and settled no base reward: dark.
        self.warm(start + 1800, 0.5, paid=False)
        # Paid jobs while the model wasn't loaded the whole minute (half warm), or at all.
        self.warm(start + 7200, 1.0, paid=True, seconds=30)
        self.base(start + 7200)
        for k in range(30):
            self.job(start + 9000 + k * 60 + 10, 0.002)
        self.base(start + 9000)
        self.assertEqual(self.summary()[:2], (9, 4.5))  # only the paid one
        # Without Darkbloom's verdict (the public build), the warm flag alone decides: the
        # dark half hour counts at $0, and the half warm and unloaded ones still never do.
        self.assertEqual(self.summary(verdict=False)[:2], (10, 5.0))
        self.assertEqual(self.basis, 'all')
        self.summary()
        self.assertEqual(self.basis, 'verdict')

    def test_paid_epochs_without_a_base_row_count_whole(self):
        """BK Guardian's MUST: 5% of Andrew's paid warm minutes sit in epochs with no base row
        (a settlement snapshot under memory pressure, under 90% connected after a restart, a
        late settlement). One job in an epoch keeps all five of its minutes."""
        start = self.spare
        # A job only in the first minute of each epoch, and no base row at all.
        self.warm(start, 0.5, paid=True, every=5)
        dark = self.dark()
        self.assertFalse(dark & set(range(start, start + 1800, 60)))
        self.assertEqual(self.summary()[:2], (9, 4.5))
        # G3's minute rule alone would have called 4 of each epoch's 5 minutes dark.
        first = start // 60
        jobs = [first + k for k in range(0, 30, 5)]
        states = pay_sharing.guardian_verdict.minute_states(first, 30, jobs, [])
        self.assertEqual(states.count('D'), 24)

    def test_late_base_rows_pay_for_their_own_epoch(self):
        """The boundary shift: rows land 20-290 s after their epoch ends. Each is matched to
        that epoch (G3's settlement offset), so a dark half hour between two ready ones is
        exactly its own 30 minutes, whatever the lateness."""
        for late in (20, 140, 290):
            with self.subTest(late=late):
                with self.history.lock:
                    self.history.db.execute("DELETE FROM credits WHERE model='base_reward'")
                    self.history.db.commit()
                start = self.spare
                for half in range(-60, 0):  # a week's settlements fix the offset
                    self.base(start + half * 1800, late=late)
                self.base(start, late=late)
                self.base(start + 3600, late=late)  # start+1800 .. +3600: no row: dark
                dark = self.dark(start, start + 5400)
                self.assertEqual(dark, set(range(start + 1800, start + 3600, 60)))

    def test_a_settlement_phase_change_mid_range(self):
        """Darkbloom's coordinator restarts and its settlement phase moves (BK Guardian: 8 to
        253 s a day). Rows land 40 s after their epoch for days, then 260 s: each row still pays
        for its own epoch, with no epoch counted twice and its neighbour left dark. One phase
        for the whole range (the mean of the two here) would shift the later rows."""
        epoch = pay_sharing.guardian_verdict.EPOCH_SECONDS
        start = self.spare
        with self.history.lock:
            self.history.db.execute("DELETE FROM credits WHERE model='base_reward'")
            self.history.db.commit()
        self.base(start - 2 * DAY, minutes=2 * 24 * 60, late=40)  # two days at one phase
        self.base(start, late=40)
        self.base(start + 3600, minutes=24 * 60, late=260)  # a dark half hour, then the new phase
        rows = [
            r[0]
            for r in self.history.db.execute(
                "SELECT at FROM credits WHERE model='base_reward' ORDER BY at"
            )
        ]
        expected = {int(t - late) // epoch - 1 for t, late in zip(rows, self.lateness(rows))}
        paid = pay_sharing.paid_epochs(rows)
        self.assertEqual(paid, expected)
        self.assertEqual(len(paid), len(rows))  # one epoch per row
        self.assertEqual(
            self.dark(start, start + 5400), set(range(start + 1800, start + 3600, 60))
        )
        # Without per-row phases a single grid misplaces one side of the change.
        one, _ = pay_sharing.guardian_verdict.settlement_offset(rows)
        single = {pay_sharing.guardian_verdict.paid_epoch_end(t, one) // epoch - 1 for t in rows}
        self.assertNotEqual(single, expected)
        # A short range (under 3 rows) has no phase to go by.
        self.assertIsNone(pay_sharing.paid_epochs(rows[:2]))

    def lateness(self, rows):
        """How late each row of test_a_settlement_phase_change_mid_range landed."""
        return [40 if t % 300 == 40 else 260 for t in rows]

    def test_with_a_verdict_the_newest_minutes_wait_for_their_settlement(self):
        # A paid half hour, then a ready one ending now whose last rows aren't in yet.
        self.warm(self.NOW - 3600, 0.5, paid=True)
        self.base(self.NOW - 3600)
        self.warm(self.NOW - 1800, 0.5, paid=False)
        self.base(self.NOW - 1800, before=self.NOW)
        # Up to 10 minutes before now: 20 of the last half hour's minutes count (not 25 with
        # its unsettled epoch called dark, nor all of its settled ones without a verdict).
        self.assertEqual(self.summary()[:2], (10, round(4.5 + 20 / 60, 1)))
        self.assertEqual(self.summary(verdict=False)[:2], (10, round(4.5 + 28 / 60, 1)))
        rows = {'gemma': {'minutes': [{'at': self.NOW - 3600}, {'at': self.NOW - 300}]}}
        self.assertIs(pay_sharing.serving(rows, None, self.NOW), rows)
        kept = pay_sharing.serving(rows, set(), self.NOW)['gemma']['minutes']
        self.assertEqual(kept, [{'at': self.NOW - 3600}])
        dark = pay_sharing.serving(rows, {self.NOW - 3600}, self.NOW)
        self.assertEqual(dark['gemma']['minutes'], [])

    def test_a_dark_run_of_five_minutes_or_more_splits_a_steady_stretch(self):
        """Ten dark minutes inside a warm stretch are a gap: the stretch after them starts over,
        and its first 15 minutes without a paid job are the network's routing ramp
        (demand_curves.steady), not steady pay."""
        start = self.spare
        self.warm(start, 0.5, paid=True)
        self.base(start)
        self.warm(start + 1800, 0.5, paid=False, minutes=10)  # no job, no base row: dark
        self.warm(start + 2400, 0.5, paid=False, minutes=50)
        self.base(start + 2400, minutes=50)
        # The half hour with the dark run keeps 5 minutes (too few); the next counts whole.
        self.assertEqual(self.summary()[:2], (10, 5.0))
        # Without a verdict it is one stretch, paid from its start: all of it counts.
        self.assertEqual(self.summary(verdict=False)[:2], (11, 5.5))

    def test_no_verdict_with_another_mac_on_the_account_or_without_base_rewards(self):
        self.assertIsInstance(self.dark(), set)
        db = self.history.db
        span = self.NOW - 30 * DAY, self.NOW
        self.assertIsNone(pay_sharing.dark_minutes(db, 'other', 'this-mac', *span))
        self.assertIsNone(pay_sharing.dark_minutes(db, 'acct', '', *span))
        with patch.object(pay_sharing, 'guardian_verdict', None):
            self.assertIsNone(self.dark())
        # Two base rows in one settlement: another Mac's, which can't be told apart.
        self.serial += 1
        self.sql(
            'INSERT INTO credits VALUES(?,?,?,?,?,?)',
            ('acct', self.serial, self.day + 300 + self.LATE + 5, 'base_reward', 1000, 0),
        )
        self.assertIsNone(self.dark())

    def test_another_mac_days_ago_is_seen_too(self):
        """BK Guardian's second point: G3 looks for another Mac's jobs over the last day only. A
        second Mac three days ago still makes base rows ambiguous for the whole range."""
        for k in range(pay_sharing.guardian_verdict.SHARED_MIN_JOBS):
            self.job(self.NOW - 3 * DAY + k * 60, 0.001, provider='provider-of-another-mac')
        self.assertIsNone(self.dark())
        for half in range(4):  # a range after it, with its own settlements
            self.base(self.NOW - DAY + half * 1800)
        self.assertIsInstance(self.dark(self.NOW - 2 * DAY), set)


class TtftTests(unittest.TestCase):
    """A model's `ttft` (Andrew, Oct 23): median and p90 of this Mac's one smoothed first-token
    figure, only over minutes that model was the only one loaded (that minute and the one before)
    and served a request, and only with the console sign-in. Same history fixture as above."""

    NOW = LoadedOnlyTests.NOW
    RATE = staticmethod(LoadedOnlyTests.RATE)
    LATE = LoadedOnlyTests.LATE
    setUp = LoadedOnlyTests.setUp
    sql = LoadedOnlyTests.sql
    warm = LoadedOnlyTests.warm
    job = LoadedOnlyTests.job
    base = LoadedOnlyTests.base

    def stretch(self, minutes, ms=lambda k: 200 + 10 * (k % 10), signed_in=True):
        """`minutes` paid warm minutes of gemma on the quiet day, with a figure for each."""
        self.warm(self.spare, 0.5, paid=True, minutes=minutes)
        self.base(self.spare, minutes=minutes)
        if signed_in:
            rows = [('mac', '', self.spare + k * 60, float(ms(k))) for k in range(minutes)]
            TtftHistory(self.store).save(rows, self.NOW)

    def ttft(self):
        network = lambda view, models, start, end: {
            m: {at: {'pressure': p} for at, p in self.pressure.items()} for m in models
        }
        with patch.object(pay_sharing, 'network_minutes', network):
            share = pay_sharing.PaySharing(self.c, now=lambda: self.NOW)
            return share._own_curves(self.NOW)['gemma'].get('ttft')

    def test_a_solo_model_gets_its_median_and_p90_and_the_hours_behind_them(self):
        self.stretch(180)
        # The first minute has no solo minute before it: 179 of the 180 count.
        values = [200 + 10 * (k % 10) for k in range(1, 180)]
        self.assertEqual(
            self.ttft(),
            {
                'p50': round(pay_sharing.quantile(values, 0.5)),
                'p90': round(pay_sharing.quantile(values, 0.9)),
                'hours': 3.0,
            },
        )
        self.assertEqual((self.ttft()['p50'], self.ttft()['p90']), (250, 282))

    def test_no_console_sign_in_leaves_the_field_out(self):
        self.stretch(180, signed_in=False)
        self.assertIsNone(self.ttft())

    def test_no_table_at_all_leaves_the_field_out(self):
        self.warm(self.spare, 0.5, paid=True, minutes=180)
        self.base(self.spare, minutes=180)
        self.assertIsNone(self.ttft())

    def test_under_two_hours_of_minutes_leaves_the_field_out(self):
        self.stretch(100)
        self.assertIsNone(self.ttft())

    def test_minutes_with_another_model_loaded_and_the_minute_after_never_count(self):
        # Slow readings (9999 ms) in the minutes another model was loaded too, and just after.
        blended = set(range(60, 140, 20))
        self.stretch(180, ms=lambda k: 9999 if k in blended or k - 1 in blended else 250)
        for k in blended:
            self.sql(
                'INSERT INTO opt_ready_minutes VALUES(?,?,?,?,?,?,?,?)',
                ('acct', 'this-mac', self.spare + k * 60, 'qwen', 60, 1, 100, 60),
            )
        found = self.ttft()
        self.assertEqual((found['p50'], found['p90']), (250, 250))
        self.assertEqual(found['hours'], round((179 - 2 * len(blended)) / 60, 1))

    def test_minutes_without_a_request_never_count(self):
        # The first 100 minutes served nothing (the figure was stale at 9999 ms).
        self.stretch(240, ms=lambda k: 9999 if k < 100 else 250)
        self.sql('UPDATE opt_ready_minutes SET jobs=0 WHERE at<?', (self.spare + 100 * 60,))
        found = self.ttft()
        self.assertEqual((found['p50'], found['p90'], found['hours']), (250, 250, 2.3))

    def test_a_bad_reading_is_skipped(self):
        self.stretch(180, ms=lambda k: -5 if k == 7 else 250)
        self.assertEqual(self.ttft()['hours'], round(178 / 60, 1))


class StartingEstimatesTests(unittest.TestCase):
    """The Models screen's "built from N Macs" line (GET /api/pay-sharing's macsLikeThis)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def macs(self, counts, hardware=CLASS, **extra):
        return shared_priors.macs(hardware, priors_file(self.tmp.name, counts, **extra))

    def test_the_count_for_this_macs_hardware_class(self):
        counts = {CLASS: 4, 'M1 Max|33-64': 3}
        self.assertEqual(self.macs(counts), 4)
        self.assertEqual(self.macs(counts, 'M1 Max|33-64'), 3)

    def test_zero_when_the_file_does_not_say(self):
        self.assertEqual(self.macs(None), 0)  # built before it recorded this
        self.assertEqual(self.macs({'M1 Max|33-64': 3}), 0)  # no Mac of this class
        self.assertEqual(self.macs({CLASS: 2}, None), 0)  # this Mac's class unknown
        self.assertEqual(self.macs({CLASS: 2}, schema=2), 0)
        for bad in (True, 0, -1, 2.0, '2', None, [2], 10**7):
            self.assertEqual(self.macs({CLASS: bad}), 0, bad)
        self.assertEqual(self.macs([CLASS, 2]), 0)
        broken = Path(self.tmp.name) / 'broken.json'
        broken.write_text('{not json')
        self.assertEqual(shared_priors.macs(CLASS, broken), 0)
        self.assertEqual(shared_priors.macs(CLASS, Path(self.tmp.name) / 'missing.json'), 0)

    def test_the_bundled_file_states_a_count_or_nothing(self):
        data = json.loads(shared_priors.PATH.read_text())
        counts = data.get('macsByHardware', {})
        self.assertIsInstance(counts, dict)
        for hardware, n in counts.items():
            self.assertEqual(shared_priors.macs(hardware), n)
            self.assertTrue(type(n) is int and n > 0)
        self.assertEqual(shared_priors.macs('Not a Mac|unknown'), 0)

    def test_status_carries_it_whatever_the_choice(self):
        path = priors_file(self.tmp.name, {CLASS: 2})
        c = SimpleNamespace(
            history=SimpleNamespace(cache=lambda key, data=None: None),
            hardware_class=lambda: CLASS,
        )
        share = pay_sharing.PaySharing(c, priors=path)
        self.assertEqual(share.status()['macsLikeThis'], 2)
        self.assertEqual(pay_sharing.PaySharing(c, enabled=False, priors=path).macs(), 2)
        c.hardware_class = lambda: None  # hardware not read yet
        self.assertEqual(share.status()['macsLikeThis'], 0)

        def broken():
            raise RuntimeError('no hardware')

        c.hardware_class = broken
        self.assertEqual(share.status()['macsLikeThis'], 0)


class BuildPriorsMacsTests(unittest.TestCase):
    """build_priors.py records how many Macs each hardware class's curves came from."""

    @staticmethod
    def curve(hardware, level=0.1, hours=30, **extra):
        return {
            'level': level,
            'exponent': 0.6,
            'range': [0.8, 1.2],
            'hours': hours,
            'periods': 60,
            'macs': 1,
            'hardware': [hardware],
            **extra,
        }

    def test_each_mac_counts_once_per_class_and_only_when_a_curve_was_kept(self):
        base = {'gemma': self.curve(CLASS, 0.16, 200), 'qwen': self.curve(CLASS, 0.2)}
        m1 = 'M1 Max|33-64'
        summaries, dropped = build_priors.clean(
            [
                # A sharing Mac like Andrew's, two models: counts once.
                {'gemma': self.curve(CLASS, 0.15), 'qwen': self.curve(CLASS, 0.19)},
                # Two M1 Max Macs on a model only sharing Macs report: below the 3-Mac minimum.
                {'gemma': self.curve(m1, 0.06)},
                {'gemma': self.curve(m1, 0.07)},
                # A curve that is dropped as malformed counts for nothing.
                {'gemma': self.curve('M3 Ultra|over-128', float('nan'))},
            ],
            {'gemma', 'qwen'},
        )
        self.assertEqual(dropped, ['gemma'])
        classes = build_priors.by_hardware(base, summaries)
        self.assertEqual(build_priors.macs_by_hardware(base, summaries, classes), {CLASS: 2})
        # A third M1 Max Mac: now its class has curves, built from 3 Macs.
        third = build_priors.clean([{'gemma': self.curve(m1, 0.08)}], {'gemma'})[0]
        classes = build_priors.by_hardware(base, summaries + third)
        self.assertEqual(
            build_priors.macs_by_hardware(base, summaries + third, classes), {CLASS: 2, m1: 3}
        )

    def test_the_built_file_records_it(self):
        """main() end to end, with Andrew's history and the database stubbed out."""
        base = {'gemma': self.curve(CLASS, 0.16, 200)}

        class Store:
            def __init__(self, history):
                self.h = SimpleNamespace(
                    db=SimpleNamespace(execute=lambda sql: [('gemma',), ('qwen',)])
                )

        with tempfile.TemporaryDirectory() as tmp:
            downloaded = Path(tmp) / 'pay-summaries.json'
            downloaded.write_text(
                json.dumps(
                    {
                        'summaries': [
                            {
                                'chipFamily': 'M5 Pro',
                                'memoryBand': '33-64',
                                'models': {'gemma': self.curve(None, 0.15, 20, macs=None)},
                            }
                        ]
                    }
                )
            )
            out = Path(tmp) / 'shared-priors.json'
            argv = ['build_priors.py', 'db', '--summaries', str(downloaded), '--out', str(out)]
            with ExitStack() as stack:
                stack.enter_context(patch('sys.argv', argv))
                stack.enter_context(patch.object(build_priors, 'History', lambda path: None))
                stack.enter_context(patch.object(build_priors, 'OptimizerStore', Store))
                stack.enter_context(
                    patch.object(build_priors, 'local_curves', lambda store, until: base)
                )
                stack.enter_context(patch.object(build_priors, 'chip', lambda: 'M5 Pro'))
                build_priors.main()
            built = json.loads(out.read_text())
        self.assertEqual(built['macsByHardware'], {CLASS: 2})
        self.assertEqual(built['sources']['optInMacs'], 1)
        self.assertEqual(built['byHardware'][CLASS]['gemma']['macs'], 2)


class CollectorTests(test_remote.RemoteHTTPBase):
    """Through the collector's routes, as the page uses them: setup's Agree, GET/POST
    /api/pay-sharing (the switch, on the Mac and the phone), and the quiet ask's state matrix on
    GET/POST /api/feature-counts. No route ever sends: only the opportunity loop's tick does,
    and every sender here is a stub."""

    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.c.history.cache('setup-v1', {'completed': True})
        self.site = Site()
        self.c.pay_sharing.transport = self.site
        self.c.feature_counts.transport = mock.Mock(side_effect=AssertionError('counts sent'))
        # Usage sharing without its website: test_usage_http's stand-in reporter.
        self.c.usage.close()
        self.c.usage.reporter = test_usage_http.FakeReporter()
        # The ask's turn in line (the star card ahead of it) has tests of its own.
        turn = mock.patch.object(fc.one_time_cards, 'waiting', return_value=False)
        turn.start()
        self.addCleanup(turn.stop)
        self.pay_write = {'Content-Type': 'application/json', 'X-Bloom-Action': 'pay-sharing'}
        self.counts_write = {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'feature-counts',
        }
        self.origin = {'Origin': 'https://' + self.headers['Host']}

    def tearDown(self):
        self.local.RequestHandlerClass.session_token = ''
        self.local.RequestHandlerClass.setup_preview = False
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def get(self, path, phone=False):
        server, headers = (self.phone, self.headers) if phone else (self.local, None)
        with self.read(server, path, headers) as response:
            return json.load(response)

    def post(self, path, data, headers, phone=False):
        server = self.phone if phone else self.local
        if phone:
            headers = {**self.headers, **headers, **self.origin}
        with self.read(server, path, headers, json.dumps(data).encode()) as response:
            return json.load(response)

    def agree(self):
        """The setup screen's Agree."""
        setup = {'Content-Type': 'application/json', 'X-Bloom-Action': 'setup'}
        return self.post('/api/setup', {'action': 'complete', 'understood': True}, setup)

    def pay(self, phone=False):
        return self.get('/api/pay-sharing', phone)

    def ask(self):
        view = self.get('/api/feature-counts')
        self.assertIs(view['ask'], bool(view['askFor']))
        return view['askFor']

    def answer(self, on, parts):
        data = {'action': 'answer', 'on': on, 'for': parts}
        return self.post('/api/feature-counts', data, self.counts_write)

    def counts_on(self):
        return self.get('/api/feature-counts')['on']

    # -- a new install -----------------------------------------------------------------------

    def test_a_new_installs_agree_turns_both_on_and_asks_nothing(self):
        self.c.history.cache('setup-v1', {'completed': False})
        self.assertFalse(self.pay()['on'])  # nothing before Agree
        self.agree()
        self.assertTrue(self.pay()['on'])
        self.assertTrue(self.counts_on())
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.site.requests, [])  # no route sends
        # The opportunity loop's tick sends, once this Mac has a model to summarize.
        self.c.pay_sharing.curves_source = lambda now: {'gemma': CURVE}
        self.c.pay_sharing.tick()
        self.assertEqual(self.site.methods(), ['POST'])

    def test_an_updated_install_is_not_turned_on_by_setup(self):
        self.agree()  # setup already finished: an update never agrees for the person
        self.assertFalse(self.pay()['on'])
        self.assertIsNone(self.c.pay_sharing.choice())

    def test_the_setup_preview_records_and_offers_nothing(self):
        handler = self.local.RequestHandlerClass
        handler.setup_preview = True
        self.c.history.cache('setup-v1', {'completed': False})
        self.agree()
        self.assertIsNone(self.c.history.cache(pay_sharing.CACHE_KEY))
        shown = self.pay()
        self.assertEqual((shown['available'], shown['on']), (False, False))
        self.denied(self.local, '/api/pay-sharing', self.pay_write, b'{"enabled":true}')

    # -- the switch --------------------------------------------------------------------------

    def test_the_switch_on_the_mac_and_off_from_the_phone(self):
        self.assertEqual(self.pay(phone=True)['available'], True)
        self.assertTrue(self.post('/api/pay-sharing', {'enabled': True}, self.pay_write)['on'])
        with self.assertRaises(urllib.error.HTTPError) as refused:
            self.post('/api/pay-sharing', {'enabled': True}, self.pay_write, phone=True)
        self.assertEqual(refused.exception.code, 403)
        self.assertEqual(
            json.load(refused.exception)['error'], 'Turn this on in BloomGauge on your Mac.'
        )
        off = self.post('/api/pay-sharing', {'enabled': False}, self.pay_write, phone=True)
        self.assertFalse(off['on'])
        self.assertEqual(self.site.requests, [])  # never sent: nothing to delete

    def test_the_switch_needs_the_session_cookie_its_own_header_and_the_phones_origin(self):
        handler = self.local.RequestHandlerClass
        handler.session_token = TOKEN
        cookie = {'Cookie': 'bloom_session=' + TOKEN}
        on = b'{"enabled":true}'
        self.denied(self.local, '/api/pay-sharing', self.pay_write, on)
        plain = {'Content-Type': 'application/json', **cookie}
        self.denied(self.local, '/api/pay-sharing', plain, on)
        usage = {**self.pay_write, 'X-Bloom-Action': 'usage', **cookie}
        self.denied(self.local, '/api/pay-sharing', usage, on)
        no_origin = {**self.headers, **self.pay_write}
        self.denied(self.phone, '/api/pay-sharing', no_origin, b'{"enabled":false}')
        for bad in (b'{"enabled":"yes"}', b'{}', b'[]', b'{'):
            with self.assertRaises(urllib.error.HTTPError) as invalid:
                self.read(self.local, '/api/pay-sharing', {**self.pay_write, **cookie}, bad)
            self.assertEqual(invalid.exception.code, 400)
        self.assertIsNone(self.c.pay_sharing.choice())

    def test_the_old_cards_route_is_gone(self):
        with self.assertRaises(urllib.error.HTTPError) as gone:
            self.get('/api/pay-invitation')
        self.assertEqual(gone.exception.code, 404)
        self.assertFalse(hasattr(self.c, 'pay_invitation'))

    # -- the quiet ask: the state matrix -----------------------------------------------------

    def test_neither_answered_one_ask_covers_both_and_sure_turns_both_on(self):
        self.assertEqual(self.ask(), ['counts', 'pay'])
        self.assertEqual(self.get('/api/feature-counts', phone=True)['askFor'], [])  # Mac only
        self.answer(True, ['counts', 'pay'])
        self.assertTrue(self.counts_on())
        self.assertTrue(self.pay()['on'])
        self.assertEqual(self.ask(), [])
        self.assertEqual(self.site.requests, [])

    def test_neither_answered_no_thanks_turns_both_off_for_good(self):
        self.answer(False, ['counts', 'pay'])
        self.assertFalse(self.counts_on())
        self.assertEqual(self.c.feature_counts.state['choice'], 'off')
        self.assertEqual(self.c.pay_sharing.choice(), 'off')
        self.assertEqual(self.ask(), [])

    def test_usage_data_answered_yes_turns_pay_summaries_on_without_asking(self):
        # Sure to the beta 50 ask, or a beta 50/51 new install's Agree (its line didn't cover
        # it): pay summaries follow it (Andrew, Oct 7), nothing more to ask.
        self.c.feature_counts.set_on(True)
        self.assertTrue(self.pay()['on'])
        self.assertIsNone(self.c.pay_sharing.choice())
        self.assertEqual(self.ask(), [])
        self.assertTrue(self.c.feature_counts_ask.retired())

    def test_usage_data_answered_no_is_never_asked_about_estimates(self):
        # No thanks to the beta 50 ask, or the switch turned off: one no is never asked again
        # in other words (final review of beta 52), and estimates stay off.
        self.c.feature_counts.set_on(False)
        self.assertEqual(self.ask(), [])
        self.assertTrue(self.c.feature_counts_ask.retired())
        self.answer(True, ['pay'])  # even a stale page's Sure changes nothing
        self.assertIsNone(self.c.pay_sharing.choice())
        self.assertFalse(self.pay()['on'])
        self.assertFalse(self.counts_on())
        self.assertEqual(self.site.requests, [])

    def test_no_thanks_to_usage_data_now_never_brings_the_estimates_ask(self):
        # A No thanks that named usage data alone (a stale page's): estimates stay unanswered and
        # off, and are never asked about.
        self.answer(False, ['counts'])
        self.assertEqual(self.c.feature_counts.state['choice'], 'off')
        self.assertEqual(self.ask(), [])
        self.assertIsNone(self.c.pay_sharing.choice())
        self.assertFalse(self.pay()['on'])
        # Sure to usage data instead (the switch): pay summaries follow it.
        self.c.feature_counts.set_on(True)
        self.assertTrue(self.pay()['on'])
        self.assertEqual(self.ask(), [])

    def test_usage_sharing_on_turns_pay_summaries_on_and_off_without_asking(self):
        # Andrew, Oct 7: "just turn it on for anyone who accepted to share anonymous data".
        self.c.usage.reporter.enabled = True
        self.assertTrue(self.counts_on())
        self.assertTrue(self.pay()['on'])
        self.assertTrue(self.pay(phone=True)['on'])
        self.assertEqual(self.ask(), [])
        # The opportunity loop's tick sends, with an ID made then.
        self.c.pay_sharing.curves_source = lambda now: {'gemma': CURVE}
        self.c.pay_sharing.tick()
        self.assertEqual(self.site.methods(), ['POST'])
        ident = self.site.requests[0][1]['id']
        # Usage sharing turned off (More → About): off at once, its copy deleted at the next tick.
        self.c.usage.reporter.enabled = False
        self.assertFalse(self.pay()['on'])
        self.assertFalse(self.counts_on())
        self.c.pay_sharing.tick()
        self.assertEqual(self.site.methods(), ['POST', 'DELETE'])
        self.assertEqual(self.site.requests[1][1], {'schema': 1, 'id': ident})
        self.assertIsNone(self.c.pay_sharing.choice())

    def test_usage_sharing_on_and_an_earlier_no_to_pay_summaries_stays_off(self):
        self.c.history.cache(pay_sharing.CACHE_KEY, {'enabled': False, 'changedAt': 1})
        self.c.usage.reporter.enabled = True
        self.assertFalse(self.pay()['on'])
        self.assertEqual(self.ask(), [])
        self.c.pay_sharing.curves_source = lambda now: {'gemma': CURVE}
        self.c.pay_sharing.tick()
        self.assertEqual(self.site.requests, [])

    def test_the_switch_off_works_while_the_website_is_unreachable(self):
        self.c.usage.reporter.enabled = True
        self.c.pay_sharing.curves_source = lambda now: {'gemma': CURVE}
        self.c.pay_sharing.tick()
        self.site.answers['DELETE'] = None  # no answer
        with self.assertLogs('bloom.pay_sharing', 'WARNING'):
            off = self.post('/api/pay-sharing', {'enabled': False}, self.pay_write)
        self.assertFalse(off['on'])
        self.assertEqual(self.c.pay_sharing.choice(), 'off')
        self.assertTrue(pay_sharing.deleting(self.c.history.cache(pay_sharing.CACHE_KEY)))
        # Usage sharing still on: pay summaries stay off (the person's own choice now).
        self.assertFalse(self.pay()['on'])

    def test_the_switch_off_from_the_phone_while_following_usage_sharing(self):
        self.c.usage.reporter.enabled = True
        self.c.pay_sharing.curves_source = lambda now: {'gemma': CURVE}
        self.c.pay_sharing.tick()
        off = self.post('/api/pay-sharing', {'enabled': False}, self.pay_write, phone=True)
        self.assertFalse(off['on'])
        self.assertEqual(self.site.methods(), ['POST', 'DELETE'])
        self.assertEqual(self.c.pay_sharing.choice(), 'off')  # the person's own now

    def test_shared_before_stays_on_and_asks_only_about_usage_data(self):
        self.c.history.cache(pay_sharing.CACHE_KEY, OLD_OPT_IN)
        self.assertEqual(self.ask(), ['counts'])
        self.answer(False, ['counts'])  # No thanks covers only what it asked
        self.assertTrue(self.pay()['on'])
        self.assertEqual(self.ask(), [])

    def test_declined_before_is_never_asked_and_stays_off(self):
        for key, record in (
            (pay_sharing.CACHE_KEY, {'enabled': False, 'changedAt': 1}),
            (
                pay_sharing.LEGACY_INVITATION_KEY,
                {'schema': 1, 'closed': True, 'closedBy': 'dismiss', 'closedAt': 1},
            ),
        ):
            with self.subTest(key=key):
                with self.c.history.lock:
                    self.c.history.db.execute(
                        'DELETE FROM cache WHERE key IN (?,?)',
                        (pay_sharing.CACHE_KEY, pay_sharing.LEGACY_INVITATION_KEY),
                    )
                    self.c.history.db.commit()
                self.c.history.cache(key, record)
                self.assertEqual(self.ask(), ['counts'])
                self.answer(True, ['pay'])  # even a stale page's Sure changes nothing
                self.assertFalse(self.pay()['on'])
                self.assertEqual(self.c.pay_sharing.choice(), 'off')

    def test_not_while_the_usage_sharing_invitation_is_still_due(self):
        with mock.patch.object(self.c.usage, 'invitation_eligible', return_value=True):
            self.assertEqual(self.ask(), [])
        self.assertEqual(self.ask(), ['counts', 'pay'])

    def test_after_a_declined_usage_sharing_invitation_only_estimates_are_asked(self):
        self.c.history.cache(fc.USAGE_INVITATION_KEY, {'schema': 1, 'state': 'declined'})
        self.assertEqual(self.ask(), ['pay'])

    def test_not_before_setup_finished_and_answers_are_strict_and_mac_only(self):
        self.c.history.cache('setup-v1', {'completed': False})
        self.assertEqual(self.ask(), [])
        self.c.history.cache('setup-v1', {'completed': True})
        for bad in (
            {'action': 'answer', 'on': True},
            {'action': 'answer', 'on': True, 'for': []},
            {'action': 'answer', 'on': True, 'for': ['pay', 'pay']},
            {'action': 'answer', 'on': True, 'for': ['usage']},
            {'action': 'answer', 'on': 'yes', 'for': ['pay']},
            {'action': 'answer', 'on': True, 'for': 'pay'},
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(urllib.error.HTTPError) as invalid:
                    self.post('/api/feature-counts', bad, self.counts_write)
                self.assertEqual(invalid.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as refused:
            data = {'action': 'answer', 'on': True, 'for': ['counts', 'pay']}
            self.post('/api/feature-counts', data, self.counts_write, phone=True)
        self.assertEqual(refused.exception.code, 403)
        self.assertEqual(self.ask(), ['counts', 'pay'])  # nothing changed

    def test_a_test_build_has_no_ask_and_no_switch(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / 'product-config.json'
            config.write_text(json.dumps({'edition': 'personal', 'testBuild': True}))
            with patch.object(installation.test_build, '__defaults__', (config,)):
                self.c.pay_sharing = pay_sharing.PaySharing(self.c)
                self.c.feature_counts = fc.FeatureCounts(None, enabled=True)
                self.c.feature_counts_ask = fc.Ask(
                    self.c, self.c.feature_counts, pay=self.c.pay_sharing
                )
            self.assertEqual(self.ask(), [])
            self.assertFalse(self.pay()['available'])
            self.c.history.cache('setup-v1', {'completed': False})
            self.agree()  # a new install: still nothing
            self.assertIsNone(self.c.history.cache(pay_sharing.CACHE_KEY))


if __name__ == '__main__':
    unittest.main()
