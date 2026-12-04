"""GET /api/opportunities?view=scores (collector, OpportunityLab.scores): the pay chart's read on
Overview, Analysis and Control (components/dashboard/model-scores.tsx). The phone listener gives the
chart exactly what the Mac's does, the light answer carries the load behind each score and none of
the study the Analysis page keeps, and no view is still the whole report."""

import json
import time
import unittest
import urllib.error

import test_remote
from opportunity_lab import VERSION


class ScoresViewTests(test_remote.RemoteHTTPBase):
    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        self.c.account = 'acct'
        self.c.optimizer.live = {'account': 'acct', 'device': 'mac-1'}
        self.now = int(time.time())
        # A reading a minute for two hours: model a scores 2.0 at load 20, b one and a half times it.
        lab = self.c.opportunity_lab
        with lab.h.lock:
            for at in range(self.now - 7200, self.now, 60):
                payload = {
                    'at': at,
                    'version': VERSION,
                    'selected': ['a'],
                    'ready': True,
                    'mode': 'observe',
                    'leader': 'b',
                    'fixedLeader': 'b',
                    'decision': None,
                    'models': [
                        {'id': m, 'available': m == 'a', 'score': s, 'pressure': p, 'blend': 0.1}
                        for m, s, p in (('a', 2.0, 20.0), ('b', 3.0, 30.0))
                    ],
                }
                lab.h.db.execute(
                    'INSERT OR IGNORE INTO opportunity_observations VALUES(?,?,?,?,?,?)',
                    ('acct', 'mac-1', at, at - 5, VERSION, json.dumps(payload)),
                )
            lab.h.db.commit()
        self.span = f'from={self.now - 7200}&to={self.now}'

    def tearDown(self):
        super().tearDown()
        self.c.close()
        self.c.history.close()

    def get(self, server, path):
        headers = self.headers if server is self.phone else {}
        with self.read(server, path, headers) as response:
            return json.load(response)

    def test_the_phone_gets_the_light_answer_the_mac_gets(self):
        path = f'/api/opportunities?view=scores&{self.span}'
        views = {
            name: self.get(server, path)
            for name, server in (('mac', self.local), ('phone', self.phone))
        }
        for view in views.values():
            view.pop('at')  # The Mac's clock when it answered.
        self.assertEqual(views['phone'], views['mac'])
        light = views['mac']
        for study in ('evaluations', 'switches', 'smoothing'):
            self.assertNotIn(study, light)
        self.assertEqual(light['coverageStart'], self.now - 7200)
        self.assertEqual(light['observations'], 120)
        self.assertEqual(light['latest']['selected'], ['a'])
        # Two hours is a minute a bucket; every bucket holds the same reading.
        self.assertEqual(light['bucketSeconds'], 60)
        full = [row for row in light['history'] if row['scores']]
        self.assertEqual(len(full), 120)
        for row in full:
            self.assertEqual(row['scores'], {'a': 2.0, 'b': 3.0})
            self.assertEqual(row['loads'], {'a': 20.0, 'b': 30.0})

    def test_no_view_is_still_the_whole_report(self):
        for server in (self.local, self.phone):
            whole = self.get(server, f'/api/opportunities?{self.span}')
            for study in ('evaluations', 'switches', 'smoothing'):
                self.assertIn(study, whole)
            self.assertNotIn('loads', whole['history'][0])
            self.assertEqual(whole['history'][0]['scores'], {'a': 2.0, 'b': 3.0})

    def test_a_bad_range_is_refused(self):
        for server in (self.local, self.phone):
            for query in (f'from={self.now}&to={self.now - 60}', 'from=NaN&to=100', 'from=x'):
                with self.assertRaises(urllib.error.HTTPError) as result:
                    self.get(server, f'/api/opportunities?view=scores&{query}')
                self.assertEqual(result.exception.code, 400, query)


if __name__ == '__main__':
    unittest.main()
