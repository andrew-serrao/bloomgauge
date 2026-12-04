"""Stay in touch's saved contact (beta 56 and earlier): removed once on start, website first;
the page and /api/contact are gone (58)."""

import json
import unittest
import urllib.error
import urllib.request
from unittest.mock import Mock, patch

import test_support_reports as base
import user_contact as contact

SAVED = {'contact': 'andrew@example.com', 'id': 'a' * 32, 'secret': 'b' * 64, 'savedAt': 1790000000}


class FakeHistory:
    def __init__(self):
        self.data = {}

    def cache(self, key, data=None):
        if data is not None:
            self.data[key] = json.loads(json.dumps(data))
            return data
        return self.data.get(key)


class UserContactTests(unittest.TestCase):
    def setUp(self):
        self.history = FakeHistory()
        self.calls = []
        self.code = {'DELETE': 204}
        self.user = contact.UserContact(self.history, transport=self.transport)

    def transport(self, method, url, body, headers, timeout):
        self.calls.append((method, url, json.loads(body), headers))
        code = self.code[method]
        if isinstance(code, Exception):
            raise code
        return code

    def save(self):
        """A contact saved by Stay in touch before beta 56."""
        self.history.cache(contact.CACHE_KEY, SAVED)

    def test_only_a_well_formed_saved_contact_counts(self):
        for bad in ({}, {**SAVED, 'contact': 'nope'}, {**SAVED, 'id': 'x'}, {**SAVED, 'secret': 'y'}, 'x'):
            with self.subTest(bad=bad):
                self.history.cache(contact.CACHE_KEY, bad)
                self.assertEqual(self.user.retire(), 'none')
        self.assertEqual(self.calls, [])
        self.assertEqual((contact.kind('@copyfax'), contact.kind('a@b.co'), contact.kind('x')), ('slack', 'email', None))

    def test_a_saved_contact_is_removed_once_on_start_now_stay_in_touch_is_gone(self):
        # Beta 56 dropped Stay in touch from the UI, so nothing else could delete it.
        self.assertEqual(self.user.retire(), 'none')
        self.assertEqual(self.calls, [])
        self.save()
        ident, secret = SAVED['id'], 'Bearer ' + SAVED['secret']
        with self.assertLogs('bloom.contact', 'INFO') as logged:
            self.assertEqual(self.user.retire(), 'removed')
        self.assertEqual(self.calls, [('DELETE', contact.ENDPOINT, {'schema': 1, 'id': ident}, self.calls[0][3])])
        self.assertEqual(self.calls[0][3]['Authorization'], secret)
        self.assertEqual(self.history.data[contact.CACHE_KEY], {})
        self.assertNotIn('andrew@example.com', '\n'.join(logged.output))
        # Once: nothing saved any more, nothing sent at the next start.
        self.assertEqual(self.user.retire(), 'none')
        self.assertEqual(len(self.calls), 1)

    def test_an_unconfirmed_removal_keeps_it_and_the_next_start_tries_again(self):
        self.save()
        for failure in (503, OSError('offline')):
            self.code['DELETE'] = failure
            with self.subTest(failure=failure), self.assertLogs('bloom.contact', 'INFO'):
                self.assertEqual(self.user.retire(), 'failed')
            self.assertEqual(self.history.data[contact.CACHE_KEY]['contact'], 'andrew@example.com')
        self.code['DELETE'] = 404  # the website no longer has it: gone here too
        self.assertEqual(self.user.retire(), 'removed')
        self.assertEqual(self.history.data[contact.CACHE_KEY], {})
        # A copy that can't reach the website (setup preview) sends nothing.
        self.save()
        sent = len(self.calls)
        self.user.network_enabled = False
        self.assertEqual(self.user.retire(), 'unavailable')
        self.assertEqual(len(self.calls), sent)

    def test_transport_identifies_bloom_and_never_follows_redirects(self):
        response = Mock(status=200)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(contact.urllib.request, 'build_opener', return_value=opener) as build:
            self.assertEqual(
                contact._transport(
                    'DELETE', contact.ENDPOINT, b'{}', {'Authorization': 'Bearer x'}, 8
                ),
                200,
            )
        request = opener.open.call_args.args[0]
        self.assertTrue(request.get_header('User-agent').startswith('Bloom'))
        self.assertEqual(build.call_args.args[0].proxies, {})
        self.assertIsInstance(build.call_args.args[1], contact._NoRedirect)
        response.read.assert_not_called()
        for method, url in (('DELETE', 'https://example.com/'), ('POST', contact.ENDPOINT)):
            with self.assertRaises(ValueError):
                contact._transport(method, url, b'{}', {}, 8)




class ContactHTTPTests(unittest.TestCase):
    setUp = base.SupportHTTPTests.setUp
    tearDown = base.SupportHTTPTests.tearDown
    url = base.SupportHTTPTests.url

    def test_the_route_is_gone(self):
        for data in (None, b'{"action": "remove"}'):
            request = urllib.request.Request(
                self.url(self.local, '/api/contact'),
                data=data,
                headers={'Content-Type': 'application/json', 'X-Bloom-Action': 'contact'},
            )
            with self.subTest(post=data is not None), self.assertRaises(urllib.error.HTTPError) as result:
                urllib.request.urlopen(request, timeout=3)
            self.assertIn(result.exception.code, (403, 404, 501))  # an unknown route
            result.exception.close()

    def test_collector_start_removes_a_saved_contact_once_after_startup(self):
        started = []
        with patch('collector.threading.Thread') as thread, patch.object(
            self.collector.contact, 'retire', side_effect=lambda: started.append(1)
        ), patch.object(self.collector.stop, 'wait', return_value=False) as wait, patch.multiple(
            self.collector, network=Mock(), optimizer=Mock(), web_push=Mock(),
            outside_alarm=None, darkbloom_setup=None,
        ):
            self.collector.contact.network_enabled = True
            self.collector.start()
            # The last thread started is the one-shot removal: run it here.
            thread.call_args_list[-1].kwargs['target']()
        self.assertEqual(started, [1])
        wait.assert_called_with(30)


if __name__ == '__main__':
    unittest.main()
