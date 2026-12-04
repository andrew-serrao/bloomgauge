import unittest

from earning_kinds import kind_of, shown_model, split, extra_rows
from history import epoch


def row(i=1, model='gemma-4-26b', amount=100, **extra):
    return {
        'id': i,
        'amount_micro_usd': amount,
        'created_at': '2026-10-30T18:00:00+00:00',
        'model': model,
        'provider_id': 'p1',
        **extra,
    }


class KindTests(unittest.TestCase):
    def test_jobs_and_base_rewards_stay_as_they_are(self):
        self.assertEqual(kind_of(row()), 'job')
        self.assertEqual(kind_of(row(model='EigenLabs/Qwen3.8-27B-4bit-mtp')), 'job')
        self.assertEqual(kind_of(row(model='base_reward')), 'base')
        # A job row's own extra fields are not documented: they never turn it into something else.
        self.assertEqual(kind_of(row(source='openrouter', type='chat.completion')), 'job')
        self.assertEqual(kind_of({k: v for k, v in row().items() if k != 'model'}), 'job')

    def test_sandbox_by_model_or_by_a_kind_field(self):
        self.assertEqual(kind_of(row(model='sandbox')), 'sandbox')
        self.assertEqual(kind_of(row(model='Darkbloom-Sandbox-macos')), 'sandbox')
        self.assertEqual(kind_of(row(model=None, kind='sandbox_job')), 'sandbox')
        self.assertEqual(kind_of(row(model='', category='Sandbox')), 'sandbox')

    def test_rewards_and_rows_without_a_model_are_other(self):
        self.assertEqual(kind_of(row(model='referral_reward')), 'other')
        self.assertEqual(kind_of(row(model=None)), 'other')
        self.assertEqual(kind_of(row(model='  ')), 'other')
        self.assertEqual(kind_of(row(model=7)), 'other')
        self.assertEqual(kind_of(row(model='x', reason='bonus_reward')), 'other')

    def test_split_keeps_order_and_passes_a_bad_list_on(self):
        jobs, extras = split([row(1), row(2, model='sandbox'), row(3, model='base_reward'), 'bad'])
        self.assertEqual([x['id'] if isinstance(x, dict) else x for x in jobs], [1, 3, 'bad'])
        self.assertEqual([x['id'] for x in extras], [2])
        self.assertEqual(split(None), (None, []))

    def test_extra_rows_drop_a_bad_entry_never_the_poll(self):
        rows = extra_rows(
            [
                row(1, model='sandbox', amount=900),
                row(2, model=None, amount='x'),
                row('3', model=None),
                {**row(4, model=None), 'created_at': 'not a time'},
                row(5, model='referral_reward', provider_id=None),
            ],
            epoch,
        )
        self.assertEqual([(r['id'], r['kind'], r['microUsd']) for r in rows], [(1, 'sandbox', 900), (5, 'other', 100)])
        self.assertEqual(rows[1]['_provider'], '')
        self.assertEqual(rows[0]['label'], 'Sandbox job')

    def test_shown_model(self):
        self.assertEqual(shown_model(row()), 'gemma-4-26b')
        self.assertEqual(shown_model(row(model=None, kind='sandbox')), 'Sandbox job')
        self.assertEqual(shown_model(row(model=None)), 'Other Darkbloom pay')


if __name__ == '__main__':
    unittest.main()
