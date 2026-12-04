"""Overview's one-time cards take turns (one_time_cards.py): the quiet anonymous usage data ask
(while a Mac has something left to ask), the GitHub star card and "Have another Mac?" show one
at a time, in that order, and never two on the same local day ("Improve starting estimates" went
away in beta 52: the ask covers it). The ask went ahead of the other two on Oct 7 (Andrew, on pay
summaries: "fix the other cards from blocking it").
Temporary history only; no provider, network or website traffic."""

from datetime import datetime
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from add_another_mac import AddAnotherMac
import activity_sharing
import feature_counts
from history import History
from one_time_cards import ORDER, local_day, waiting
from optimizer_store import OptimizerStore
from earn_more_card import EarnMoreCard
import pay_sharing
from star_prompt import EARNING_DAYS, KEY as STAR_KEY, USED_DAYS, StarPrompt
import test_remote

# Short names for the cards behind the ask, in line order.
CARDS = {'star': 'star_prompt', 'add-mac': 'add_another_mac'}


def at(day, hour=12, minute=0):
    """A local time on 2026-09-`day`, so each day is its own local calendar day in any zone."""
    return datetime(2026, 9, day, hour, minute).timestamp()


class OneTimeCardsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.history = History(Path(self.tmp.name) / 'history.sqlite3')
        self.store = OptimizerStore(self.history)
        self.wall, self.mono = at(20), 1000.0
        self.c = SimpleNamespace(
            history=self.history,
            account='acct',
            optimizer=SimpleNamespace(
                lock=threading.RLock(),
                live={'account': 'acct', 'device': 'this-mac'},
                store=self.store,
            ),
            hardware_class=lambda: None,
        )
        self.store.identity('this-mac', 'provider-1')
        # A new install, set up on Sep 1, in use for over a week and paid on three separate days
        # since: each card's own conditions hold, so only the line decides.
        self.history.cache(
            'setup-v1', {'completed': True, 'existingInstall': False, 'completedAt': at(1, 8)}
        )
        with self.history.lock:
            for serial, day in enumerate((2, 3, 4)):
                self.history.db.execute(
                    'INSERT INTO opt_credits VALUES(?,?,?,?,?,?,?)',
                    ('acct', serial, 'provider-1', at(day), 'gemma', 1200, 10),
                )
            self.history.db.commit()
        self.c.star_prompt = self.make(StarPrompt)
        self.c.add_another_mac = self.make(AddAnotherMac)
        # The real ask, with anonymous usage data on (usage sharing accepted): nothing left to
        # ask, pay summaries on through it, so it never holds the line. ask_open() turns it off.
        self.usage_on = True
        self.counts = feature_counts.FeatureCounts(
            None, sharing=lambda: self.usage_on, network_enabled=False, now=lambda: self.wall
        )
        self.pay = pay_sharing.PaySharing(
            self.c, network_enabled=False, now=lambda: self.wall, sharing=self.counts.on
        )
        self.c.feature_counts_ask = feature_counts.Ask(
            self.c, self.counts, pay=self.pay, now=lambda: self.wall
        )

    def tearDown(self):
        self.history.close()
        self.tmp.cleanup()

    def make(self, card, **kwargs):
        return card(self.c, now=lambda: self.wall, monotonic=lambda: self.mono, **kwargs)

    def card(self, label):
        return getattr(self.c, CARDS[label])

    def close(self, label):
        if label == 'ask':
            self.c.feature_counts_ask.answer(
                {'action': 'answer', 'on': True, 'for': ['counts', 'pay']}
            )
            return
        self.assertTrue(self.card(label).action({'action': 'dismiss'})['closed'])

    def ask_open(self):
        """An updated Mac without anonymous usage data: the ask has both parts to ask."""
        self.usage_on = False
        self.assertEqual(self.c.feature_counts_ask.parts(), ('counts', 'pay'))

    def showing(self):
        """The cards the Mac lets show now: their own conditions hold, nobody closed them and
        they aren't waiting. The page adds only its live checks (earning, no other card up)."""
        shown = {'ask'} if self.c.feature_counts_ask.show() else set()
        for label in CARDS:
            status = self.card(label).status()
            days = status.get('daysUsed', 0) >= USED_DAYS if label == 'star' else True
            earned = status.get('earningDays', EARNING_DAYS) >= EARNING_DAYS
            due = status['setupComplete'] and days and earned
            if status['available'] and due and not status['closed'] and not status['waiting']:
                shown.add(label)
        return shown

    def ask_waits(self):
        return waiting(self.c, 'feature_counts_ask', self.wall)

    def test_the_order(self):
        self.assertEqual(
            ORDER,
            ('earn_more_card', 'activity_sharing', 'feature_counts_ask', 'star_prompt', 'add_another_mac'),
        )

    def test_with_usage_data_on_the_ask_is_retired_and_the_star_card_goes_first(self):
        self.assertTrue(self.c.feature_counts_ask.retired())
        self.assertTrue(self.pay.on())  # on through anonymous usage data, nothing to ask
        self.assertEqual(self.showing(), {'star'})
        self.assertTrue(self.card('add-mac').status()['waiting'])
        # Closed: nothing else for the rest of the day.
        self.close('star')
        for when in (at(20, 12, 1), at(20, 23, 59)):
            self.wall = when
            self.assertEqual(self.showing(), set())
            self.assertTrue(self.card('add-mac').status()['waiting'])
        # From midnight on, the next in line has its turn.
        self.wall = at(21, 0)
        self.assertEqual(self.showing(), {'add-mac'})
        # Left unanswered for days, it keeps its turn.
        self.wall = at(23)
        self.assertEqual(self.showing(), {'add-mac'})
        self.close('add-mac')
        for when in (at(23, 23, 59), at(24, 18), at(30)):
            self.wall = when
            self.assertEqual(self.showing(), set())

    def test_an_open_ask_goes_first_and_the_others_follow_a_day_each(self):
        self.ask_open()
        self.assertFalse(self.ask_waits())  # the star and Add another Mac cards don't block it
        self.assertEqual(self.showing(), {'ask'})
        self.assertTrue(self.card('star').status()['waiting'])
        self.assertTrue(self.card('add-mac').status()['waiting'])
        # Ignored for days, it keeps its turn.
        self.wall = at(23)
        self.assertEqual(self.showing(), {'ask'})
        # Answered: nothing else for the rest of the day.
        self.close('ask')
        for when in (at(23, 12, 1), at(23, 23, 59)):
            self.wall = when
            self.assertEqual(self.showing(), set())
            self.assertTrue(self.card('star').status()['waiting'])
        self.wall = at(24, 0)
        self.assertEqual(self.showing(), {'star'})
        self.assertTrue(self.c.feature_counts_ask.retired())

    def test_closing_each_card_at_once_still_means_one_a_day(self):
        """Someone who closes every card the moment it shows, checked every half hour for a
        week: each card gets a day of its own, in order: the ask, then the other two."""
        self.ask_open()
        seen = []
        for step in range(7 * 48):
            self.wall = at(20, 0) + step * 1800
            showing = self.showing()
            self.assertLessEqual(len(showing), 1, showing)
            for label in showing:
                seen.append((local_day(self.wall), label))
                self.close(label)
        self.assertEqual([label for _, label in seen], ['ask', 'star', 'add-mac'])
        days = [day for day, _ in seen]
        self.assertEqual(len(set(days)), 3)
        self.assertEqual([(b - a).days for a, b in zip(days, days[1:])], [1, 1])

    def test_a_card_closed_on_an_earlier_day_is_not_waited_for(self):
        # Starred from About on Sep 3, before its third earning day: no wait today.
        self.wall = at(3)
        self.assertTrue(self.card('star').action({'action': 'star'})['closed'])
        self.wall = at(20)
        self.assertEqual(self.showing(), {'add-mac'})
        self.assertFalse(self.card('add-mac').status()['waiting'])
        # The ask answered on an earlier day doesn't hold the line either.
        self.ask_open()
        self.wall = at(10)
        self.close('ask')
        self.wall = at(20)
        self.assertEqual(self.showing(), {'add-mac'})

    def test_a_star_card_that_never_shows_is_not_waited_for(self):
        # Its saved choice is unreadable, or it is off: it never shows again.
        self.history.cache(STAR_KEY, {'schema': 2})
        for star in (self.make(StarPrompt), self.make(StarPrompt, enabled=False)):
            with self.subTest(available=star.available, enabled=star.enabled):
                self.c.star_prompt = star
                self.assertFalse(star.status()['available'])
                self.assertEqual(self.showing(), {'add-mac'})

    def test_add_another_mac_waits_for_every_card_ahead_not_just_the_one_before_it(self):
        # The star card was answered first (a day it could show), the ask is still open.
        self.ask_open()
        self.wall = at(10)
        self.close('star')
        self.wall = at(20)
        self.assertEqual(self.showing(), {'ask'})
        self.assertTrue(self.card('add-mac').status()['waiting'])
        self.close('ask')
        self.assertEqual(self.showing(), set())
        self.assertTrue(self.card('add-mac').status()['waiting'])  # answered today
        self.wall = at(21)
        self.assertEqual(self.showing(), {'add-mac'})

    def test_the_ask_answered_holds_the_line_for_the_day_across_a_restart(self):
        self.ask_open()
        self.wall = at(20, 10)
        self.close('ask')
        # BloomGauge relaunches at 10:05: the answer's day is read back, the star card waits.
        self.wall = at(20, 10, 5)
        self.c.feature_counts_ask = feature_counts.Ask(
            self.c, self.counts, pay=self.pay, now=lambda: self.wall
        )
        self.assertEqual(
            self.history.cache(feature_counts.ASK_KEY), {'schema': 1, 'answeredAt': at(20, 10)}
        )
        self.assertEqual(self.showing(), set())
        self.assertTrue(self.card('star').status()['waiting'])
        self.wall = at(21, 0)
        self.assertEqual(self.showing(), {'star'})
        # An unreadable record never holds the line: the ask's own answers still retire it.
        self.history.cache(feature_counts.ASK_KEY, {'schema': 1, 'answeredAt': 'today'})
        self.wall = at(20, 10, 5)
        self.c.feature_counts_ask = feature_counts.Ask(
            self.c, self.counts, pay=self.pay, now=lambda: self.wall
        )
        self.assertEqual(self.showing(), {'star'})

    def test_after_a_no_thanks_to_usage_data_the_ask_is_retired(self):
        self.ask_open()
        self.c.feature_counts_ask.answer({'action': 'answer', 'on': False, 'for': ['counts']})
        self.wall = at(21)
        self.assertTrue(self.c.feature_counts_ask.retired())
        self.assertFalse(self.pay.on())  # one no: pay summaries stay off, never asked
        self.assertEqual(self.showing(), {'star'})


class OneTimeCardsHTTPTests(test_remote.RemoteHTTPBase):
    """The collector's own cards, through their routes: the Mac and the phone agree."""

    def setUp(self):
        super().setUp()
        self.c = self.local.RequestHandlerClass.collector
        # An existing install: the ask's own conditions hold right away.
        self.c.history.cache(
            'setup-v1', {'completed': True, 'existingInstall': True, 'completedAt': at(1, 8)}
        )
        self.wall = at(20)
        for name in ORDER:
            getattr(self.c, name).now = lambda: self.wall

    def tearDown(self):
        self.c.close()
        super().tearDown()
        self.c.history.close()

    def status(self, path, phone=False):
        server, headers = (self.phone, self.headers) if phone else (self.local, None)
        with self.read(server, path, headers) as response:
            return json.load(response)

    def waits(self, path):
        mac = self.status(path)['waiting']
        self.assertEqual(self.status(path, phone=True)['waiting'], mac)
        return mac

    def test_the_mac_and_the_phone_agree_on_whose_turn_it_is(self):
        self.assertEqual(
            [type(getattr(self.c, name)) for name in ORDER],
            [EarnMoreCard, activity_sharing.ActivitySharing, feature_counts.Ask, StarPrompt, AddAnotherMac],
        )
        self.assertFalse(hasattr(self.c, 'pay_invitation'))  # the old card is gone
        # Detailed usage data's notice is due on this updated Mac: the ask waits behind it, and
        # for the rest of the day it was seen.
        self.assertTrue(self.c.activity_sharing.show())
        self.assertTrue(waiting(self.c, 'feature_counts_ask', self.wall))
        self.wall = at(19)
        self.c.activity_sharing.notice()
        self.assertTrue(waiting(self.c, 'feature_counts_ask', self.wall))
        self.wall = at(20)
        # The anonymous usage data ask is open on this Mac: the cards behind it wait.
        self.assertFalse(waiting(self.c, 'feature_counts_ask', self.wall))
        self.assertTrue(self.c.feature_counts_ask.parts())
        self.assertTrue(self.waits('/api/star-prompt'))
        self.assertTrue(self.waits('/api/add-another-mac'))
        self.c.feature_counts_ask.answer({'action': 'answer', 'on': False, 'for': ['counts']})
        self.assertTrue(self.waits('/api/star-prompt'))  # answered today
        self.wall = at(21)
        self.assertFalse(self.waits('/api/star-prompt'))
        self.assertTrue(self.waits('/api/add-another-mac'))
        self.c.star_prompt.action({'action': 'dismiss'})
        self.assertTrue(self.waits('/api/add-another-mac'))  # closed today
        self.wall = at(22)
        self.assertFalse(self.waits('/api/add-another-mac'))


if __name__ == '__main__':
    unittest.main()
