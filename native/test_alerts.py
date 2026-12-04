"""Notification settings, alert detectors, channel fan-out and the Mac relay queue."""

import json
import threading
import time
import unittest
import urllib.error
import unittest.mock
from unittest.mock import Mock, patch

import alerts
import tiny_jobs

import test_remote
from alerts import Alerts, clock_label, event_key, without_amounts
from history import History
from live_earnings import EarningsPulse
from notify_settings import DEFAULTS, NotificationSettings, merged, quiet_now

ACCOUNT, DEVICE = 'acct', 'mac-1'
NOON = time.mktime((2026, 9, 28, 12, 0, 0, 0, 0, -1))
# The Manager's expected pay (expected_source.gather) for a trip's model and the one it left.
EXPECTED = {
    'qwen': {'usdPerHour': 0.31, 'tier': 'own', 'basis': {'source': 'own'}},
    'gemma': {'usdPerHour': 0.08, 'tier': 'class', 'basis': {'source': 'shared'}},
}
NIGHT = time.mktime((2026, 9, 28, 23, 30, 0, 0, 0, -1))  # inside the suggested 22:00-07:00


def fake_push(ready=True, accept=True):
    push = Mock()
    push.enqueue_notice.return_value = accept
    push.enqueue_switch.return_value = accept
    push.has_event.return_value = False
    push.ready.return_value = ready
    return push


class Fixture(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        EarningsPulse(self.h, None)  # pulse_rates
        self.settings = NotificationSettings(self.h)
        self.push = fake_push()
        self.alerts = Alerts(self.h, self.settings, self.push, clock=lambda: NOON)

    def mac_items(self):
        return self.alerts.poll(ACCOUNT, 'granted', NOON)['items']

    def save(self, **change):
        return self.settings.save(change)

    def rates(self, start, end, rate, account=ACCOUNT, session=1):
        with self.h.lock:
            self.h.db.executemany(
                'INSERT OR REPLACE INTO pulse_rates VALUES(?,?,?,?,?)',
                [(account, session, at, rate, rate) for at in range(int(start), int(end))],
            )
            self.h.db.commit()


class SettingsTests(Fixture):
    def test_defaults_and_partial_saves(self):
        self.assertEqual(self.settings.get(), DEFAULTS)
        out = self.save(
            kinds={'demandSpike': {'phone': True}},
            earnings={'usdPerHour': 0.25},
            quietHours={'enabled': True},
        )
        self.assertEqual(out['kinds']['demandSpike'], {'mac': False, 'phone': True})
        self.assertEqual(out['earnings'], {'usdPerHour': 0.25, 'minutes': 30})
        self.assertTrue(out['quietHours']['enabled'])
        self.assertEqual(NotificationSettings(self.h).get(), out)  # persisted

    def test_quiet_hours_are_off_for_a_new_install(self):
        """Andrew, Sep 30: alerts go out as soon as they can; the phone's Focus or Sleep mode
        handles nights."""
        self.assertIs(DEFAULTS['quietHours']['enabled'], False)
        self.assertIs(self.settings.get()['quietHours']['enabled'], False)
        self.assertFalse(quiet_now(self.settings.get(), NIGHT))

    def test_saved_quiet_hours_keep_the_owners_choice(self):
        """No migration: quiet hours were never on by default and only the owner's switch turns
        them on. Settings an older build saved with the window untouched read as off; a window
        the owner turned on is kept, the suggested 22:00-07:00 included."""
        untouched = json.loads(json.dumps(DEFAULTS))  # saved after changing something else
        untouched['kinds']['demandSpike'] = {'mac': True, 'phone': False}
        for stored, held in (
            (untouched, False),
            ({'phoneAmounts': False}, False),  # an older file without quiet hours
            ({'quietHours': {'enabled': True, 'start': '22:00', 'end': '07:00'}}, True),
            ({'quietHours': {'enabled': True, 'start': '23:30', 'end': '06:15'}}, True),
        ):
            with self.subTest(stored=stored.get('quietHours')):
                self.h.cache('notification-settings', stored)
                out = NotificationSettings(self.h).get()
                expected = stored.get('quietHours', DEFAULTS['quietHours'])
                self.assertEqual(out['quietHours'], expected)
                self.assertIs(quiet_now(out, NIGHT), held)
                # Reading never rewrites the owner's saved quiet hours.
                saved = self.h.cache('notification-settings')
                self.assertEqual(saved.get('quietHours'), stored.get('quietHours'))

    def test_invalid_values_are_rejected_with_plain_messages(self):
        for change in (
            {'kinds': {'nope': {'mac': True}}},
            {'kinds': {'problems': {'email': True}}},
            {'kinds': {'problems': {'mac': 1}}},
            {'earnings': {'usdPerHour': 0}},
            {'earnings': {'usdPerHour': float('nan')}},
            {'earnings': {'usdPerHour': 11}},
            {'earnings': {'minutes': 33}},
            {'earnings': {'minutes': 30.0}},
            {'earnings': {'minutes': 300}},
            {'quietHours': {'start': '24:00'}},
            {'quietHours': {'start': '7:00'}},
            {'quietHours': {'end': '22:00'}},
            {'phoneAmounts': 'yes'},
            {'extra': 1},
            [],
        ):
            with self.assertRaises(ValueError, msg=change):
                merged(DEFAULTS, change)
        self.assertEqual(self.settings.get(), DEFAULTS)

    def test_a_damaged_saved_part_keeps_its_default_only(self):
        self.h.cache(
            'notification-settings',
            {'kinds': 'broken', 'earnings': {'usdPerHour': 0.5, 'minutes': 60}},
        )
        out = self.settings.get()
        self.assertEqual(out['kinds'], DEFAULTS['kinds'])
        self.assertEqual(out['earnings'], {'usdPerHour': 0.5, 'minutes': 60})

    def test_quiet_hours_cross_midnight_in_local_time(self):
        s = merged(DEFAULTS, {'quietHours': {'enabled': True, 'start': '22:00', 'end': '07:00'}})
        at = lambda h, m=0: time.mktime((2026, 9, 28, h, m, 0, 0, 0, -1))
        self.assertTrue(quiet_now(s, at(23)))
        self.assertTrue(quiet_now(s, at(6, 59)))
        self.assertFalse(quiet_now(s, at(7)))
        self.assertFalse(quiet_now(s, at(12)))
        day = merged(s, {'quietHours': {'start': '12:00', 'end': '13:00'}})
        self.assertTrue(quiet_now(day, at(12, 30)))
        self.assertFalse(quiet_now(day, at(13)))
        self.assertFalse(quiet_now(merged(s, {'quietHours': {'enabled': False}}), at(23)))

    def test_network_news_phone_switch_is_the_catalog_push_setting(self):
        catalog = Mock()
        catalog.push_status.return_value = {'enabled': False}
        settings = NotificationSettings(self.h, catalog)
        settings.save({'kinds': {'networkNews': {'mac': True}}})
        catalog.set_push.assert_called_once_with({'action': 'push', 'enabled': True})
        catalog.push_status.return_value = {'enabled': True}
        self.assertEqual(settings.get()['kinds']['networkNews'], {'mac': True, 'phone': False})
        # Turned off on the network news card: both channels read off.
        catalog.push_status.return_value = {'enabled': False}
        self.assertEqual(settings.get()['kinds']['networkNews'], {'mac': False, 'phone': False})
        # Turned on there (nothing chosen here): that is the phone switch.
        self.h.cache('notification-settings', DEFAULTS)
        catalog.push_status.return_value = {'enabled': True}
        self.assertEqual(settings.get()['kinds']['networkNews'], {'mac': False, 'phone': True})


class FanOutTests(Fixture):
    def test_both_channels_once_per_event(self):
        self.assertTrue(self.alerts.send(ACCOUNT, 'problems', 'e1', 'Title', 'Body'))
        self.assertTrue(self.alerts.send(ACCOUNT, 'problems', 'e1', 'Title', 'Body'))
        self.push.enqueue_notice.assert_called_once_with(ACCOUNT, 'e1', 'Title', 'Body', screen='now')
        items = self.mac_items()
        self.assertEqual([(i['title'], i['body'], i['kind']) for i in items], [('Title', 'Body', 'problems')])
        self.assertEqual(self.alerts.recent(ACCOUNT)[0]['channels'], ['mac', 'phone'])

    def test_turned_off_and_quiet_hours_are_not_sent(self):
        self.save(kinds={'modelSwitched': {'mac': False, 'phone': False}})
        self.assertEqual(self.alerts.send(ACCOUNT, 'modelSwitched', 'e1', 'T', 'B'), 'off')
        self.assertTrue(self.alerts.channel('modelSwitched').enqueue_notice(ACCOUNT, 'e1', 'T', 'B'))
        self.save(quietHours={'enabled': True, 'start': '11:00', 'end': '13:00'})
        self.assertEqual(self.alerts.send(ACCOUNT, 'earningsHigh', 'e2', 'T', 'B'), 'quiet')
        # Held: sources retry while the alert is fresh.
        self.assertFalse(self.alerts.channel('earningsHigh').enqueue_notice(ACCOUNT, 'e2', 'T', 'B'))
        self.push.enqueue_notice.assert_not_called()
        self.assertEqual(self.mac_items(), [])
        self.assertEqual(self.alerts.recent(ACCOUNT), [])
        # Problems still come through quiet hours, unless the sender says one can wait.
        self.assertEqual(self.alerts.send(ACCOUNT, 'problems', 'e3', 'T', 'B'), 'sent')
        self.assertEqual(len(self.mac_items()), 1)
        quiet = self.alerts.send(ACCOUNT, 'problems', 'e4', 'T', 'B', urgent=False)
        self.assertEqual(quiet, 'quiet')
        self.assertEqual(len(self.mac_items()), 1)
        self.save(quietHours={'enabled': False})
        self.assertEqual(self.alerts.send(ACCOUNT, 'earningsHigh', 'e2', 'T', 'B'), 'sent')
        later = self.alerts.send(ACCOUNT, 'problems', 'e4', 'T', 'B', urgent=False)
        self.assertEqual(later, 'sent')

    def test_by_default_an_alert_at_night_goes_out_at_once(self):
        """Quiet hours off (the default, Andrew Sep 30): at 23:30 an ordinary alert and good
        news that would wait for quiet hours (urgent=False) both go right away."""
        send = self.alerts.send
        self.assertEqual(send(ACCOUNT, 'earningsHigh', 'e1', 'T', 'B', now=NIGHT), 'sent')
        self.assertEqual(send(ACCOUNT, 'problems', 'e2', 'T', 'B', now=NIGHT, urgent=False), 'sent')
        # A recovery that worked, as stall_control.send_pending sends it.
        night = Alerts(self.h, self.settings, self.push, clock=lambda: NIGHT)
        good_news = night.channel('problems').enqueue_notice(ACCOUNT, 'e3', 'T', 'B', urgent=False)
        self.assertTrue(good_news)
        self.assertEqual(self.push.enqueue_notice.call_count, 3)

    def test_a_window_the_owner_turned_on_still_holds(self):
        self.save(quietHours={'enabled': True, 'start': '22:00', 'end': '07:00'})
        send = self.alerts.send
        self.assertEqual(send(ACCOUNT, 'earningsHigh', 'e1', 'T', 'B', now=NIGHT), 'quiet')
        good_news = send(ACCOUNT, 'problems', 'e2', 'T', 'B', now=NIGHT, urgent=False)
        self.assertEqual(good_news, 'quiet')
        self.assertEqual(send(ACCOUNT, 'problems', 'e3', 'T', 'B', now=NIGHT), 'sent')  # urgent
        self.assertEqual(self.push.enqueue_notice.call_count, 1)
        morning = NIGHT + 7.5 * 3600  # 07:00
        self.assertEqual(send(ACCOUNT, 'earningsHigh', 'e1', 'T', 'B', now=morning), 'sent')

    def test_an_alert_can_leave_the_phone_out(self):
        mac_only = self.alerts.send(ACCOUNT, 'problems', 'e1', 'T', 'B', skip=('phone',))
        self.assertEqual(mac_only, 'sent')
        self.push.enqueue_notice.assert_not_called()
        self.assertEqual([i['title'] for i in self.mac_items()], ['T'])
        self.assertEqual(self.alerts.recent(ACCOUNT)[0]['channels'], ['mac'])
        # With the Mac switched off for this kind, there is nowhere left: off, not held.
        self.save(kinds={'problems': {'mac': False}})
        nowhere = self.alerts.send(ACCOUNT, 'problems', 'e2', 'T', 'B', skip=('phone',))
        self.assertEqual(nowhere, 'off')

    def test_phone_shows_amounts_unless_turned_off(self):
        self.assertIs(DEFAULTS['phoneAmounts'], True)  # Andrew, Sep 28
        self.alerts.send(ACCOUNT, 'earningsHigh', 'e1', 'T', '$0.40/h', phone_body='above')
        self.assertEqual(self.push.enqueue_notice.call_args.args[3], '$0.40/h')
        self.save(phoneAmounts=False)
        self.alerts.send(ACCOUNT, 'earningsHigh', 'e2', 'T', '$0.50/h', phone_body='above')
        self.assertEqual(self.push.enqueue_notice.call_args.args[3], 'above')
        self.assertEqual(self.mac_items()[-1]['body'], '$0.50/h')  # the Mac always shows them

    def test_a_busy_phone_queue_is_retried_without_a_second_mac_copy(self):
        self.push.enqueue_notice.return_value = False
        self.assertEqual(self.alerts.send(ACCOUNT, 'problems', 'e1', 'T', 'B'), 'retry')
        self.push.enqueue_notice.return_value = True
        self.assertEqual(self.alerts.send(ACCOUNT, 'problems', 'e1', 'T', 'B'), 'sent')
        self.assertEqual(self.push.enqueue_notice.call_count, 2)
        self.assertEqual(len(self.mac_items()), 1)
        self.assertEqual(self.alerts.recent(ACCOUNT)[0]['channels'], ['mac', 'phone'])

    def test_phone_only_waits_for_a_phone_that_can_receive(self):
        self.save(kinds={'problems': {'mac': False}})
        self.push.ready.return_value = False
        self.assertEqual(self.alerts.send(ACCOUNT, 'problems', 'e1', 'T', 'B'), 'nobody')
        self.push.enqueue_notice.assert_not_called()
        self.push.ready.return_value = True
        self.assertEqual(self.alerts.send(ACCOUNT, 'problems', 'e1', 'T', 'B'), 'sent')
        # With the Mac on, a phone that cannot receive does not hold the alert back.
        self.save(kinds={'problems': {'mac': True}})
        self.push.ready.return_value = False
        self.assertEqual(self.alerts.send(ACCOUNT, 'problems', 'e2', 'T', 'B'), 'sent')

    def test_other_notices_lose_their_amounts_on_the_phone(self):
        self.save(phoneAmounts=False)  # amount-free phone text (the setting turned off); on by default
        body = 'Excursions paused. The last week earned $0.42 less than staying home. Turn them on in Manage.'
        self.alerts.send(ACCOUNT, 'problems', 'e1', 'T', body)
        self.assertEqual(
            self.push.enqueue_notice.call_args.args[3],
            'Excursions paused. Turn them on in Manage. Open BloomGauge for the amounts.',
        )
        self.assertEqual(self.mac_items()[0]['body'], body)
        self.assertEqual(without_amounts('$1 only.'), 'Open BloomGauge for the details.')
        self.assertEqual(without_amounts('No money here. At all.'), 'No money here. At all.')
        # Network news quotes public network estimates, as before.
        self.save(kinds={'networkNews': {'phone': True}})
        self.alerts.send(ACCOUNT, 'networkNews', 'e2', 'T', 'about $0.40/h on Macs like yours.')
        self.assertEqual(self.push.enqueue_notice.call_args.args[3], 'about $0.40/h on Macs like yours.')

    def test_excursion_switches_are_told_by_switch_considered_where_it_is_on(self):
        channel = self.alerts.channel('modelSwitched')
        self.assertTrue(channel.enqueue_switch(ACCOUNT, 'row1', 'gemma', 'qwen', 'excursion'))
        self.push.enqueue_switch.assert_not_called()
        self.assertEqual(self.mac_items(), [])
        self.save(kinds={'switchConsidered': {'phone': False}})
        self.assertTrue(channel.enqueue_switch(ACCOUNT, 'row2', 'gemma', 'qwen', 'excursion'))
        self.push.enqueue_switch.assert_called_once_with(ACCOUNT, 'row2', 'gemma', 'qwen', 'excursion')
        self.assertEqual(self.mac_items(), [])
        self.assertTrue(channel.enqueue_switch(ACCOUNT, 'row3', 'qwen', 'gemma', 'home_return'))
        self.assertEqual(len(self.mac_items()), 1)
        self.assertTrue(channel.has_event(ACCOUNT, 'row3'))


class MacRelayTests(Fixture):
    def test_poll_ack_expiry_and_account_scope(self):
        self.alerts.send(ACCOUNT, 'problems', 'e1', 'T', 'B', screen='nowhere')
        self.alerts.send('other', 'problems', 'e1', 'T', 'B')
        reply = self.alerts.poll(ACCOUNT, 'granted', NOON)
        self.assertEqual(reply['pollSeconds'], 15)
        [item] = reply['items']
        self.assertEqual(item['id'], event_key(ACCOUNT, 'problems', 'e1'))
        self.assertEqual(item['screen'], 'now')
        self.assertEqual(self.alerts.poll(ACCOUNT, 'granted', NOON + 901)['items'], [])
        self.alerts.ack([item['id']], NOON + 1)
        self.assertEqual(self.mac_items(), [])
        status = self.alerts.mac_status(ACCOUNT, NOON + 60)
        self.assertEqual(
            (status['available'], status['permission'], status['lastDeliveredAt'], status['pending']),
            (True, 'granted', NOON + 1, 0),
        )
        self.assertFalse(self.alerts.mac_status(ACCOUNT, NOON + 121)['available'])

    def test_mac_test_is_rate_limited(self):
        self.alerts.test_mac(ACCOUNT, NOON)
        with self.assertRaises(ValueError):
            self.alerts.test_mac(ACCOUNT, NOON + 5)
        self.alerts.test_mac(ACCOUNT, NOON + 11)
        self.assertEqual([i['kind'] for i in self.mac_items()], ['test', 'test'])


class EarningsTests(Fixture):
    def check(self, at):
        self.alerts.earnings_at = None
        self.alerts.check_earnings(ACCOUNT, at, 'gemma-4')

    def test_sustained_pace_alerts_once_with_amounts_on_the_mac_only(self):
        self.save(phoneAmounts=False)  # amounts turned off for the phone; on by default
        self.rates(NOON - 1800, NOON, 0.42)
        self.check(NOON)
        self.check(NOON + 60)
        [item] = self.mac_items()
        self.assertEqual(item['screen'], 'overview')
        self.assertIn('$0.42/h over the last 30 min (your alert: $0.30/h), serving gemma-4', item['body'])
        phone = self.push.enqueue_notice.call_args.args[3]
        self.assertNotIn('$', phone)

    def test_brief_spikes_and_thin_coverage_do_not_alert(self):
        self.rates(NOON - 1800, NOON - 600, 0.10)
        self.rates(NOON - 600, NOON, 1.50)  # one 10-min burst: the window's mean is 0.57
        self.check(NOON)
        self.rates(NOON - 1800, NOON - 1200, 1.0, account='gap')
        self.alerts.earnings_at = None
        self.alerts.check_earnings('gap', NOON, None)  # a third of the window covered
        self.assertEqual(self.mac_items(), [])
        self.push.enqueue_notice.assert_not_called()

    def test_a_new_episode_needs_half_an_hour_below_and_at_most_three_a_day(self):
        self.save(earnings={'minutes': 10})
        at = NOON
        told = 0
        for episode in range(5):
            self.rates(at - 600, at, 0.5)
            self.check(at)
            self.rates(at, at + 3600, 0.05)
            for step in range(0, 3600, 300):
                self.check(at + step)
            at += 3600
            told = self.push.enqueue_notice.call_count
        self.assertEqual(told, 3)
        # Staying high is one episode.
        self.push.enqueue_notice.reset_mock()
        tomorrow = NOON + 86400
        self.rates(tomorrow - 600, tomorrow + 3600, 0.5)
        for step in range(0, 3600, 300):
            self.check(tomorrow + step)
        self.assertEqual(self.push.enqueue_notice.call_count, 1)

    def test_quiet_hours_hold_an_episode_until_they_end(self):
        self.save(quietHours={'enabled': True, 'start': '11:00', 'end': '12:05'})
        self.rates(NOON - 1800, NOON + 900, 0.5)
        self.check(NOON)
        self.check(NOON + 60)
        self.assertEqual(self.push.enqueue_notice.call_count, 0)
        self.check(NOON + 360)
        self.check(NOON + 420)
        self.assertEqual(self.push.enqueue_notice.call_count, 1)
        self.assertEqual(len(self.alerts.poll(ACCOUNT, 'granted', NOON + 420)['items']), 1)

    def test_pace_view_for_the_settings_hint(self):
        self.rates(NOON - 900, NOON, 0.2)
        pace = self.alerts.earnings_pace(ACCOUNT, NOON, 30)
        self.assertAlmostEqual(pace['usdPerHour'], 0.2)
        self.assertAlmostEqual(pace['coverage'], 0.5)
        self.assertEqual(pace['halves'][0], None)
        self.assertIsNone(self.alerts.earnings_pace('none', NOON, 30)['usdPerHour'])


class ManagerTests(Fixture):
    def optimizer(self, manager, view=None):
        o = Mock()
        o.lock = threading.RLock()
        o.state = {'manager': manager}
        o.last_demand_decision = {'manager': view or {}}
        return o

    def test_first_arming_check_then_excursion_start(self):
        self.save(phoneAmounts=False)  # amounts turned off for the phone; on by default
        view = {'home': {'model': 'gemma'}, 'arming': {'model': 'qwen', 'ratio': 2.34, 'needed': 6}}
        # The one rule (Oct 6): one ten-minute check ahead of home (of six) isn't news yet.
        early = {'model': 'qwen', 'since': NOON - 600, 'checks': 1, 'lastCheckAt': NOON}
        self.alerts.check_manager(ACCOUNT, NOON, self.optimizer({'arming': early, 'home': {'model': 'gemma'}}, view))
        self.push.enqueue_notice.assert_not_called()
        self.assertEqual(self.mac_items(), [])
        # Four of six (within two checks of the move) is, 40 minutes into the run.
        arming = {'model': 'qwen', 'since': NOON - 2400, 'checks': 4, 'lastCheckAt': NOON - 60}
        o = self.optimizer({'arming': arming, 'home': {'model': 'gemma'}}, view)
        self.alerts.check_manager(ACCOUNT, NOON, o)
        self.alerts.check_manager(ACCOUNT, NOON + 5, o)
        [item] = self.mac_items()
        self.assertIn('qwen paying more than gemma on Macs like this one', item['body'])
        self.assertNotIn('×', item['body'])  # the lane's ratio has no source to name
        # Every ten-minute check ahead of home, not an hourly one: two more checks to go.
        self.assertIn('If it keeps paying more than gemma at every check until about', item['body'])
        self.assertIn(clock_label(NOON - 60 + 1200), item['body'])
        self.assertNotIn('hourly', item['body'])
        self.assertEqual(item['title'], 'BloomGauge · considering a switch')
        excursion = {
            'target': 'qwen',
            'from': 'gemma',
            'startedAt': NOON + 3600,
            'predictedUsdPerHour': 0.12,  # the evidence lane's own math: never shown
        }
        o = self.optimizer({'excursion': excursion, 'home': {'model': 'gemma'}}, view)
        with patch.object(alerts.expected_source, 'gather', return_value=EXPECTED):
            self.alerts.check_manager(ACCOUNT, NOON + 3610, o)
            self.alerts.check_manager(ACCOUNT, NOON + 3615, o)
        [item] = self.alerts.poll(ACCOUNT, 'granted', NOON + 3615)['items']  # the arming one expired
        self.assertIn(
            'Now serving qwen (was gemma): Macs like yours earn more on it; expected about '
            '$0.31/h (Your pay)',
            item['body'],
        )
        self.assertEqual(item['title'], 'BloomGauge · switched models')
        self.assertNotIn('$', self.push.enqueue_notice.call_args.args[3])
        # Over or stale: nothing new.
        self.alerts.check_manager(ACCOUNT, NOON + 3700, self.optimizer({'excursion': {**excursion, 'endReason': 'x'}}))
        self.alerts.check_manager(ACCOUNT, NOON + 9000, self.optimizer({'excursion': excursion}))
        self.assertEqual(self.push.enqueue_notice.call_count, 2)

    def test_standard_trip_names_its_own_pay_not_homes_rate(self):
        """The 1.63 consistency audit: a Standard (pay now) trip stored home's rate as its
        predictedUsdPerHour; the notice printed it as what the trip would earn and called a pay
        switch a demand one."""
        self.save(phoneAmounts=False)  # amounts turned off for the phone; on by default
        view = {'at': NOON + 3600}
        excursion = {
            'target': 'qwen',
            'from': 'gemma',
            'startedAt': NOON + 3600,
            'predictedUsdPerHour': 0.08,  # home's rate
            'kind': 'rule',
            'test': 'pay',
            'payUsdPerHour': 0.12,
            'homePayUsdPerHour': 0.08,
        }
        o = self.optimizer({'excursion': excursion, 'home': {'model': 'gemma'}}, view)
        with patch.object(alerts.expected_source, 'gather', return_value=EXPECTED):
            self.alerts.check_manager(ACCOUNT, NOON + 3610, o)
        [item] = self.alerts.poll(ACCOUNT, 'granted', NOON + 3615)['items']
        self.assertIn(
            'Now serving qwen (was gemma): expected pay is about $0.31/h (Your pay) there against '
            '$0.080/h (Macs like yours) on the model it left',
            item['body'],
        )
        self.assertNotIn('demand', item['body'])
        self.assertNotIn('$', self.push.enqueue_notice.call_args.args[3])

    def test_a_trip_without_expected_pay_shows_no_figure(self):
        """Andrew, Oct 29: every earnings figure says where it comes from, so with no expected
        pay (an old collector, a read that failed) the notice names none."""
        excursion = {'target': 'qwen', 'from': 'gemma', 'startedAt': NOON + 3600, 'predictedUsdPerHour': 0.31}
        o = self.optimizer({'excursion': excursion, 'home': {'model': 'gemma'}}, {'at': NOON + 3600})
        with patch.object(alerts.expected_source, 'gather', side_effect=RuntimeError('no view')):
            self.alerts.check_manager(ACCOUNT, NOON + 3610, o)
        [item] = self.alerts.poll(ACCOUNT, 'granted', NOON + 3615)['items']
        self.assertIn('Now serving qwen (was gemma): Macs like yours earn more on it. ', item['body'])
        self.assertNotIn('$', item['body'])

    def test_step_words_match_the_apps_source_tag(self):
        own = {'usdPerHour': 0.05, 'tier': 'own', 'basis': {'source': 'own'}}
        self.assertEqual(alerts.expected_text(own), '$0.050/h (Your pay)')
        mixed = {**own, 'basis': {'source': 'own', 'ownWeight': 0.6}}
        self.assertEqual(alerts.step_words(mixed), 'Your pay + Macs like yours')
        self.assertEqual(alerts.step_words({'tier': 'class', 'basis': {'source': 'shared'}}), 'Macs like yours')
        self.assertEqual(alerts.step_words({'tier': 'class', 'basis': {'source': 'class'}}), 'List price')
        self.assertEqual(alerts.step_words({'tier': 'network'}), 'Rough')
        self.assertIsNone(alerts.expected_text(None))
        self.assertIsNone(alerts.expected_text({'tier': 'own', 'usdPerHour': None}))

    def test_load_rule_trip_names_the_rule_and_no_money(self):
        view = {'at': NOON + 3600}
        excursion = {
            'target': 'qwen',
            'from': 'gemma',
            'startedAt': NOON + 3600,
            'predictedUsdPerHour': 0.08,
            'kind': 'rule',
            'test': 'load',
        }
        o = self.optimizer({'excursion': excursion, 'home': {'model': 'gemma'}}, view)
        self.alerts.check_manager(ACCOUNT, NOON + 3610, o)
        [item] = self.alerts.poll(ACCOUNT, 'granted', NOON + 3615)['items']
        self.assertIn('Now serving qwen (was gemma): your switch rule is met.', item['body'])
        self.assertNotIn('$', item['body'])

    def test_old_or_restarted_arming_is_not_news_for_three_hours(self):
        old = {'model': 'qwen', 'since': NOON - 7200, 'checks': 1, 'lastCheckAt': NOON - 7200}
        self.alerts.check_manager(ACCOUNT, NOON, self.optimizer({'arming': old}))
        self.push.enqueue_notice.assert_not_called()
        first = {'model': 'qwen', 'since': NOON, 'checks': 1, 'lastCheckAt': NOON}
        self.alerts.check_manager(ACCOUNT, NOON, self.optimizer({'arming': first}))
        again = {'model': 'qwen', 'since': NOON + 7200, 'checks': 1, 'lastCheckAt': NOON + 7200}
        self.alerts.check_manager(ACCOUNT, NOON + 7200, self.optimizer({'arming': again}))
        later = {'model': 'qwen', 'since': NOON + 11000, 'checks': 1, 'lastCheckAt': NOON + 11000}
        self.alerts.check_manager(ACCOUNT, NOON + 11000, self.optimizer({'arming': later}))
        other = {'model': 'llama', 'since': NOON + 7200, 'checks': 1, 'lastCheckAt': NOON + 7200}
        self.alerts.check_manager(ACCOUNT, NOON + 7200, self.optimizer({'arming': other}))
        self.assertEqual(self.push.enqueue_notice.call_count, 3)
        self.assertIn('paying more than the model it runs', self.push.enqueue_notice.call_args_list[0].args[3])


class SpikeTests(Fixture):
    def test_demand_spikes_when_turned_on(self):
        with self.h.lock:
            self.h.db.execute("""CREATE TABLE demand_alert_events(
                id INTEGER PRIMARY KEY,account TEXT,device TEXT,model TEXT,at REAL,payload TEXT)""")
            self.h.db.execute(
                'INSERT INTO demand_alert_events VALUES(1,?,?,?,?,?)',
                (ACCOUNT, DEVICE, 'qwen', NOON - 30, json.dumps({'pressureRatio': 3.1})),
            )
        self.alerts.check_spikes(ACCOUNT, DEVICE, NOON)
        self.assertEqual(self.mac_items(), [])  # off by default
        self.save(kinds={'demandSpike': {'mac': True}})
        self.alerts.check_spikes(ACCOUNT, DEVICE, NOON)  # still fresh: told once turned on
        self.alerts.check_spikes(ACCOUNT, DEVICE, NOON + 5)
        [item] = self.mac_items()
        self.assertEqual((item['screen'], item['body']), ('demand', 'qwen: load is 3.1× usual on Darkbloom right now.'))
        with self.h.lock:
            for i in range(3, 12):
                self.h.db.execute(
                    'INSERT INTO demand_alert_events VALUES(?,?,?,?,?,?)',
                    (i, ACCOUNT, DEVICE, 'm%d' % i, NOON, '{}'),
                )
        self.alerts.check_spikes(ACCOUNT, DEVICE, NOON)
        self.assertEqual(len(self.alerts.poll(ACCOUNT, 'granted', NOON)['items']), 10)  # a batch
        self.assertEqual(self.alerts.mac_status(ACCOUNT, NOON)['pending'], 10)
        self.assertIn('well above', self.mac_items()[-1]['body'])


class TinyWaveTests(Fixture):
    def optimizer(self, hour, recent):
        """A store that answers tiny_jobs for the hour and for the last 15 minutes."""
        store = Mock()
        store.tiny_jobs.side_effect = lambda account, device, now, seconds=3600: tiny_jobs.summarize(
            *(hour if seconds == 3600 else recent), seconds
        )
        return Mock(store=store)

    def test_a_wave_alerts_the_mac_once_per_block_and_not_the_phone(self):
        wave = self.optimizer((226, 189), (60, 50))
        self.assertEqual(DEFAULTS['kinds']['tinyRequests'], {'mac': True, 'phone': False})
        self.alerts.check_tiny(ACCOUNT, DEVICE, NOON, wave)
        self.alerts.check_tiny(ACCOUNT, DEVICE, NOON + 600, wave)  # same block: once
        [item] = self.mac_items()
        self.assertEqual(item['screen'], 'overview')
        self.assertIn('84% of this Mac\'s jobs in the last hour paid almost nothing', item['body'])
        self.push.enqueue_notice.assert_not_called()
        self.alerts.check_tiny(ACCOUNT, DEVICE, NOON + 13 * 3600, wave)  # a later block
        self.assertEqual(len(self.mac_items()), 2)

    def test_no_wave_no_alert(self):
        for hour, recent in (
            ((661, 1), (60, 0)),  # a normal hour
            ((19, 19), (19, 19)),  # too few jobs to say
            ((226, 189), (60, 5)),  # the hour was a wave but it has stopped
            ((226, 189), (3, 3)),  # too quiet in the last 15 minutes to say it is going
        ):
            self.alerts.check_tiny(ACCOUNT, DEVICE, NOON, self.optimizer(hour, recent))
        self.assertEqual(self.mac_items(), [])

    def test_turned_off_it_stays_quiet(self):
        self.save(kinds={'tinyRequests': {'mac': False}})
        self.alerts.check_tiny(ACCOUNT, DEVICE, NOON, self.optimizer((226, 189), (60, 50)))
        self.assertEqual(self.mac_items(), [])


class NetworkLowTests(Fixture):
    LOW = {'start': NOON - 6 * 3600, 'hours': 6, 'share': 0.42}

    def sent(self):
        with self.h.lock:
            return self.h.db.execute(
                "SELECT COUNT(*) FROM alert_events WHERE kind='networkLow'"
            ).fetchone()[0]

    def test_a_low_run_alerts_mac_and_phone_once(self):
        self.assertEqual(DEFAULTS['kinds']['networkLow'], {'mac': True, 'phone': True})
        with unittest.mock.patch('network_volume.low_demand', return_value=self.LOW) as low:
            self.alerts.check_network_low(ACCOUNT, NOON)
            self.alerts.check_network_low(ACCOUNT, NOON + 60)  # read every 10 minutes
            self.assertEqual(low.call_count, 1)
            self.alerts.check_network_low(ACCOUNT, NOON + 900)  # the same run: no second alert
        [item] = self.mac_items()
        self.assertEqual(item['screen'], 'demand')
        self.assertIn('unusually low for 6 hours', item['body'])
        self.assertIn('42% of usual', item['body'])
        self.push.enqueue_notice.assert_called_once()

    def test_a_second_run_within_12_hours_is_quiet_and_off_reads_nothing(self):
        later = {**self.LOW, 'start': NOON + 3600}
        with unittest.mock.patch('network_volume.low_demand', side_effect=[self.LOW, later, later]):
            self.alerts.check_network_low(ACCOUNT, NOON)
            self.alerts.check_network_low(ACCOUNT, NOON + 7 * 3600)  # a new run, 7 h on
            self.assertEqual(self.sent(), 1)
            self.alerts.check_network_low(ACCOUNT, NOON + 13 * 3600)  # past 12 h: it goes
        self.assertEqual(self.sent(), 2)
        self.save(kinds={'networkLow': {'mac': False, 'phone': False}})
        with unittest.mock.patch('network_volume.low_demand') as low:
            self.alerts.check_network_low(ACCOUNT, NOON + 30 * 3600)
        low.assert_not_called()

    def test_no_run_no_alert(self):
        with unittest.mock.patch('network_volume.low_demand', return_value=None):
            self.alerts.check_network_low(ACCOUNT, NOON)
        self.assertEqual(self.mac_items(), [])


class NotificationHTTPTests(unittest.TestCase):
    setUp = test_remote.RemoteHTTPTests.setUp
    read = test_remote.RemoteHTTPTests.read
    denied = test_remote.RemoteHTTPTests.denied

    def tearDown(self):
        for server in (self.local, self.phone):
            server.shutdown()
            server.server_close()
        collector = self.local.RequestHandlerClass.collector
        collector.close()
        collector.history.close()
        self.tmp.cleanup()

    def post(self, server, path, body, headers):
        with self.read(server, path, headers, json.dumps(body).encode()) as response:
            return json.load(response)

    def test_settings_read_save_and_mac_test(self):
        collector = self.local.RequestHandlerClass.collector
        collector.account = ACCOUNT
        with self.read(self.local, '/api/notifications') as response:
            view = json.load(response)
        self.assertEqual(view['settings'], DEFAULTS)
        expected = {'settings', 'defaults', 'limits', 'mac', 'phone', 'earningsNow', 'recent', 'remote'}
        # A build with the optional power module adds its readings and setup hints.
        self.assertEqual(set(view), expected | ({'power'} if collector.power else set()))
        self.assertFalse(view['remote'])
        headers = {'Content-Type': 'application/json', 'X-Bloom-Action': 'notifications'}
        out = self.post(self.local, '/api/notifications', {'action': 'save', 'settings': {'phoneAmounts': True}}, headers)
        self.assertTrue(out['settings']['phoneAmounts'])
        with self.assertRaises(urllib.error.HTTPError) as bad:
            self.post(self.local, '/api/notifications', {'action': 'save', 'settings': {'earnings': {'minutes': 7}}}, headers)
        self.assertEqual(bad.exception.code, 400)
        self.assertIn('10 to 240 minutes', json.load(bad.exception)['error'])
        self.denied(self.local, '/api/notifications', {**headers, 'X-Bloom-Action': 'demand-alerts'}, b'{}')
        self.post(self.local, '/api/notifications', {'action': 'test', 'channel': 'mac'}, headers)
        self.assertEqual(collector.alerts.mac_status(ACCOUNT, time.time())['pending'], 1)
        # The phone may change settings (owner + origin), not send the Mac test.
        phone = {**headers, **self.headers, 'Origin': 'https://' + test_remote.HOST + ':8443'}
        out = self.post(self.phone, '/api/notifications', {'action': 'save', 'settings': {'phoneAmounts': False}}, phone)
        self.assertFalse(out['settings']['phoneAmounts'])
        self.assertTrue(out['remote'])
        with self.assertRaises(urllib.error.HTTPError) as bad:
            self.post(self.phone, '/api/notifications', {'action': 'save', 'settings': {'phoneAmounts': True}}, phone)
        self.assertEqual(bad.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as bad:
            self.post(self.phone, '/api/notifications', {'action': 'test', 'channel': 'mac'}, phone)
        self.assertEqual(bad.exception.code, 400)
        self.denied(self.phone, '/api/notifications', {**phone, 'Origin': 'https://foreign.example'}, b'{}')

    def test_native_relay_needs_the_app_token(self):
        collector = self.local.RequestHandlerClass.collector
        collector.account = ACCOUNT
        collector.reputation.native_token = 'synthetic-native-token'
        collector.alerts.send(ACCOUNT, 'problems', 'e1', 'T', 'B')
        headers = {
            'Content-Type': 'application/json',
            'X-Bloom-Action': 'notifications',
            'X-Bloom-Native': 'synthetic-native-token',
        }
        path = '/api/notifications/native'
        for denied in (
            {k: v for k, v in headers.items() if k != 'X-Bloom-Native'},
            {**headers, 'X-Bloom-Native': 'wrong'},
            {**headers, 'X-Bloom-Action': 'update'},
        ):
            self.denied(self.local, path, denied, b'{"action":"poll"}')
        self.denied(self.phone, path, {**headers, **self.headers}, b'{"action":"poll"}')
        reply = self.post(self.local, path, {'action': 'poll', 'permission': 'denied'}, headers)
        [item] = reply['items']
        # The menu bar glance rides on the same poll (menubar_glance.py): no verdict yet here.
        self.assertEqual(
            set(reply['glance']), {'state', 'icon', 'title', 'pace', 'today', 'at'}
        )
        self.assertIn(reply['glance']['icon'], ('plain', 'alert', 'problem', 'paused'))
        for bad in ({'action': 'ack', 'ids': ['x']}, {'action': 'ack', 'ids': [item['id']] * 21}, {'action': 'poll', 'x': 1}):
            with self.assertRaises(urllib.error.HTTPError) as result:
                self.post(self.local, path, bad, headers)
            self.assertEqual(result.exception.code, 400)
        self.assertEqual(self.post(self.local, path, {'action': 'ack', 'ids': [item['id']]}, headers), {'ok': True})
        self.assertEqual(self.post(self.local, path, {'action': 'poll'}, headers)['items'], [])
        self.assertEqual(collector.alerts.mac_status(ACCOUNT, time.time())['permission'], 'denied')


if __name__ == '__main__':
    unittest.main()
