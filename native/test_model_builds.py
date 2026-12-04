"""model_builds: a public model's build from /v1/models and the catalog, a move, and the
Network news line for a Mac still on the old build. Temporary history only."""

import tempfile
import unittest

import model_builds as mb
import model_catalog_watch as mcw
from history import History

T0 = 1_790_000_000
# As Darkbloom's lists on Nov 10 2026: the public gemma-4-26b carries the QAT build's time.
CATALOG = [
    {'id': 'gemma-4-26b', 'created': 100, 'active': True},
    {'id': 'gemma-4-26b-qat-4bit', 'created': 200, 'active': True},
    {'id': 'gpt-oss-20b', 'created': 300, 'active': True},
    {'id': 'Qwen3.5-9B', 'created': 400, 'active': True},
]


def models(created):
    return {'data': [{'id': m, 'created': c} for m, c in created.items()]}


PUBLIC = {'gemma-4-26b': 200, 'gpt-oss-20b': 300, 'Qwen3.5-9B': 400}


class PublicBuilds(unittest.TestCase):
    def test_a_name_is_the_one_build_with_its_created_time(self):
        self.assertEqual(
            mb.public_builds(models(PUBLIC), CATALOG),
            {
                'gemma-4-26b': 'gemma-4-26b-qat-4bit',
                'gpt-oss-20b': 'gpt-oss-20b',
                'Qwen3.5-9B': 'Qwen3.5-9B',
            },
        )

    def test_no_match_two_matches_and_bad_input_say_nothing(self):
        twice = CATALOG + [{'id': 'other', 'created': 300, 'active': True}]
        got = mb.public_builds(models({**PUBLIC, 'new-name': 999}), twice)
        self.assertNotIn('new-name', got)
        self.assertNotIn('gpt-oss-20b', got)
        retired = [dict(c, active=False) if c['id'] == 'Qwen3.5-9B' else c for c in CATALOG]
        self.assertNotIn('Qwen3.5-9B', mb.public_builds(models(PUBLIC), retired))
        for bad in (None, [], {'data': 'x'}, {'data': [None, {'id': 5}, {'id': 'a b'}]}):
            self.assertEqual(mb.public_builds(bad, CATALOG), {})
        self.assertEqual(mb.public_builds(models(PUBLIC), None), {})
        self.assertEqual(mb.public_builds(models({'gpt-oss-20b': True}), CATALOG), {})


class Watch(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.history = History(self.dir.name + '/h.sqlite')
        self.catalog, self.fetched = list(CATALOG), T0
        self.watch = mb.ModelBuildWatch(self.history, lambda: (self.catalog, self.fetched))

    def feed(self, created, at):
        self.fetched = at
        self.watch.on_network('models', models(created), at)

    def moved(self, offered, now):
        return self.watch.items(offered, now)

    def flip(self):
        """Darkbloom moves the public gemma-4-26b to a new build an hour after the first look."""
        self.feed(PUBLIC, T0)
        self.catalog.append({'id': 'gemma-4-26b-qat2', 'created': 500, 'active': True})
        self.feed({**PUBLIC, 'gemma-4-26b': 500}, T0 + 3600)

    def test_first_look_is_not_a_move(self):
        self.feed(PUBLIC, T0)
        self.assertEqual(self.watch.state['moves'], [])
        self.assertEqual(self.moved(['gemma-4-26b-qat-4bit', 'gpt-oss-20b'], T0 + 60), [])

    def test_a_mac_on_the_old_build_gets_a_line_until_it_offers_the_new_one(self):
        self.flip()
        self.assertEqual(
            self.moved(['gemma-4-26b-qat-4bit', 'gpt-oss-20b'], T0 + 7200),
            [
                {
                    'at': T0 + 3600,
                    'kind': 'moved',
                    'model': 'gemma-4-26b-qat-4bit',
                    'to': 'gemma-4-26b-qat2',
                    'here': 'offered',
                    'current': True,
                }
            ],
        )
        self.assertEqual(self.moved(['gemma-4-26b-qat-4bit', 'gemma-4-26b-qat2'], T0 + 7200), [])
        self.assertEqual(self.moved(['gemma-4-26b-qat2'], T0 + 7200), [])
        self.assertEqual(self.moved(['gpt-oss-20b'], T0 + 7200), [])
        self.assertEqual(self.moved(None, T0 + 7200), [])

    def test_a_move_taken_back_and_an_old_move_say_nothing(self):
        self.flip()
        self.assertEqual(self.moved(['gemma-4-26b-qat-4bit'], T0 + 3600 + 31 * 86400), [])
        self.feed(PUBLIC, T0 + 7200)  # rolled back to the QAT build
        self.assertEqual(self.moved(['gemma-4-26b-qat-4bit'], T0 + 7300), [])
        # ... and the Mac that took the new build is now the one behind.
        self.assertEqual(
            [i['to'] for i in self.moved(['gemma-4-26b-qat2'], T0 + 7300)],
            ['gemma-4-26b-qat-4bit'],
        )

    def test_the_first_build_of_a_name_moved_before_the_watch_began(self):
        self.feed(PUBLIC, T0)
        got = self.moved(['gemma-4-26b'], T0 + 60)
        self.assertEqual(
            [(i['model'], i['to'], i['at']) for i in got],
            [('gemma-4-26b', 'gemma-4-26b-qat-4bit', T0)],
        )
        self.assertEqual(self.moved(['gemma-4-26b', 'gemma-4-26b-qat-4bit'], T0 + 60), [])

    def test_a_stale_catalog_a_partial_list_and_other_fetches_change_nothing(self):
        self.feed(PUBLIC, T0)
        before = dict(self.watch.state['builds'])
        self.catalog.append({'id': 'gemma-4-26b-qat2', 'created': 500, 'active': True})
        self.fetched = T0
        self.watch.on_network('models', models({**PUBLIC, 'gemma-4-26b': 500}), T0 + 7200)
        self.assertEqual(self.watch.state['builds'], before)
        self.feed({'gemma-4-26b': 500}, T0 + 7300)  # 1 of 3 known names
        self.assertEqual(self.watch.state['builds'], before)
        self.fetched = T0 + 7400
        self.watch.on_network('capacity', models({**PUBLIC, 'gemma-4-26b': 500}), T0 + 7400)
        self.assertEqual(self.watch.state['moves'], [])
        self.watch.catalog = lambda: 1 / 0
        self.watch.on_network('models', models({**PUBLIC, 'gemma-4-26b': 500}), T0 + 7500)
        self.assertEqual(self.watch.state['moves'], [])

    def test_state_survives_a_restart_and_drops_bad_rows(self):
        self.flip()
        again = mb.ModelBuildWatch(self.history, lambda: (self.catalog, self.fetched))
        self.assertEqual(again.state, self.watch.state)
        self.history.cache(
            mb.KEY,
            {
                'schema': mb.SCHEMA,
                'since': 'x',
                'builds': {'ok': 'ok', 'bad id': 'x', 'y': 5},
                'moves': [{'at': 1, 'model': 'a', 'from': 'b', 'to': 'c'}, {'at': 'no'}, 7],
            },
        )
        loaded = mb.ModelBuildWatch(self.history).state
        self.assertEqual(loaded['builds'], {'ok': 'ok'})
        self.assertEqual(loaded['moves'], [{'at': 1, 'model': 'a', 'from': 'b', 'to': 'c'}])
        self.assertIsNone(loaded['since'])

    def test_the_line_is_in_network_news(self):
        self.flip()
        news = mcw.ModelCatalogWatch(
            self.history, this_mac=lambda: (['gemma-4-26b-qat-4bit'], ['gemma-4-26b-qat-4bit'])
        )
        self.assertEqual(news.view(T0 + 7200)['items'], [])
        news.builds = self.watch
        items = news.view(T0 + 7200)['items']
        self.assertEqual(
            [(i['kind'], i['model'], i['to']) for i in items],
            [('moved', 'gemma-4-26b-qat-4bit', 'gemma-4-26b-qat2')],
        )


if __name__ == '__main__':
    unittest.main()
