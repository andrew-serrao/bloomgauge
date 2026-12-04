import json
import unittest
import urllib.error

import test_remote


class SupplyDemandHTTPTests(unittest.TestCase):
    setUp = test_remote.RemoteHTTPTests.setUp
    tearDown = test_remote.RemoteHTTPTests.tearDown
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def test_the_card_route_reads_on_the_mac_and_phone_and_refuses_bad_choices(self):
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            for query, measure in (
                ('range=7d', 'tokens'),
                ('range=24h&measure=requests', 'requests'),
            ):
                with self.read(server, '/api/network/supply-demand?' + query, headers) as response:
                    d = json.load(response)
                    self.assertEqual((d['measure'], d['buckets'], d['facts']), (measure, [], None))
            for query in ('range=90d', 'measure=dollars'):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.read(server, '/api/network/supply-demand?' + query, headers)
                self.assertEqual(e.exception.code, 400)
        self.denied(self.phone, '/api/network/supply-demand')

    def test_the_facts_route_answers_empty_without_a_reading_and_refuses_the_phone_without_a_session(
        self,
    ):
        for server, headers in ((self.local, {}), (self.phone, self.headers)):
            with self.read(server, '/api/network/model-facts', headers) as response:
                d = json.load(response)
            self.assertEqual((d['models'], d['fetchedAt']), ({}, None))
        self.denied(self.phone, '/api/network/model-facts')


if __name__ == '__main__':
    unittest.main()
