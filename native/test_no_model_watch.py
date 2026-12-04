"""No model loaded for 15 minutes (no_model_watch.py; Task 6, Oct 27 2026).

The watcher's clock, what does and doesn't count, its three notices and their event ids, the
saved episode, and a replay of Oct 26 on fake_darkbloom's simulated Mac: Autopilot enrolled, the
model refused for memory, nothing loaded. The watcher only reads; the replay checks that no
command reached Darkbloom.
"""

import pathlib
import tempfile
import time
import unittest
from unittest.mock import Mock

import bloom_events
import manager
import no_model_watch as nm
from history import History
from no_model_watch import NoModelWatch

ACCOUNT, DEVICE = 'acct', 'mac-1'
GEMMA = 'gemma-4-26b-qat-4bit'
QWEN = 'qwen3.5-35b-a3b'
MIN = 60
# Oct 26, 6:07 PM local (a Monday): when Autopilot was joined.
T0 = time.mktime((2026, 10, 26, 18, 7, 0, 0, 0, -1))
MEMORY_REFUSAL = 'Insufficient memory (20.0 GB free, need 24.1 GB)'


def fake_push(accept=True):
    push = Mock()
    push.enqueue_notice.return_value = accept
    push.has_event.return_value = False
    return push


def state(now, warm=(), **extra):
    """daemon-state as Darkbloom wrote it two seconds ago."""
    return {
        'written_at': now - 2,
        'started_at': now - 9000,
        'advertised_models': [QWEN],
        'warm_models': list(warm),
        'inference_active': False,
        'trust': {'status': 'online', 'trust_level': 'hardware'},
        **extra,
    }


def autopilot(phase):
    return {
        'autopilot': {
            'enabled': True,
            'active': phase in ('active', 'transitioning'),
            'observe_only': phase == 'shadow',
            'paused': phase == 'paused',
        },
        'autopilot_phase': phase,
    }


def refusal(at, message=MEMORY_REFUSAL):
    return {'last_model_load_error': {'model': QWEN, 'at': at, 'message': message}}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = T0
        bloom_events.reset(clock=lambda: self.now)
        self.addCleanup(bloom_events.reset)
        self.push = fake_push()
        self.o = Mock()
        self.o.home = pathlib.Path(self.tmp.name)
        self.o.read_options.return_value = (None, [])
        self.o.config_options.return_value = ()
        self.o.darkbloom_updating.return_value = None
        self.o.pause_on_battery = None  # the public tree; the Pause tests set one
        self.watch = NoModelWatch(self.h)

    def tick(self, raw=None, busy=False, **extra):
        raw = state(self.now, **extra) if raw is None else raw
        self.watch.tick(ACCOUNT, DEVICE, raw, self.now, self.o, busy, self.push)

    def go(self, seconds, step=5, **kw):
        """Tick every `step` seconds for `seconds` seconds; the first tick is `step` after now."""
        for _ in range(int(seconds // step)):
            self.now += step
            self.tick(**kw)

    def write_config(self, text):
        path = manager.config_path(self.o.home, [])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def sent(self):
        return [c.args for c in self.push.enqueue_notice.call_args_list]

    def events(self, name):
        return [e['fields'] for e in bloom_events.report_events() if e['event'] == name]


class ReadingTests(unittest.TestCase):
    def test_empty_needs_a_fresh_state_that_lists_no_warm_model(self):
        self.assertEqual(nm.reading(state(T0), T0), 'empty')
        self.assertEqual(nm.reading(state(T0, warm=[GEMMA]), T0), 'loaded')

    def test_a_running_request_is_a_loaded_model(self):
        self.assertEqual(nm.reading(state(T0, inference_active=True), T0), 'loaded')

    def test_nothing_that_can_not_be_told_counts(self):
        old = state(T0 - 60)
        no_list = state(T0)
        del no_list['warm_models']
        for raw in (
            None,
            {},
            [],
            old,
            no_list,
            {**state(T0), 'warm_models': 'gemma'},
            {**state(T0), 'written_at': 'x'},
        ):
            self.assertIsNone(nm.reading(raw, T0), raw)

    def test_a_long_preload_gets_the_longer_freshness_window(self):
        raw = state(T0 - 30, startup_preload_pending_models=[QWEN])
        self.assertEqual(nm.reading(raw, T0), 'empty')
        self.assertIsNone(nm.reading(state(T0 - 30), T0))


class WhyTests(unittest.TestCase):
    def test_a_memory_refusal_names_the_shortfall_in_whole_gigabytes(self):
        raw = state(T0, **refusal(T0 - 100))
        self.assertEqual(nm.why(raw, T0), ('memory', 4))
        raw = state(T0, **refusal(T0 - 100, 'Insufficient memory (23.9 GB free, need 24.1 GB)'))
        self.assertEqual(nm.why(raw, T0), ('memory', 1))  # never "0 GB more"

    def test_a_memory_refusal_without_numbers_still_says_memory(self):
        raw = state(T0, **refusal(T0 - 100, 'not enough memory to load the model'))
        self.assertEqual(nm.why(raw, T0), ('memory', None))

    def test_a_refusal_from_before_this_session_is_not_this_problem(self):
        raw = state(T0, **refusal(T0 - 20000))
        self.assertEqual(nm.why(raw, T0), ('other', None))

    def test_a_refusal_from_before_the_episode_is_not_this_problem_either(self):
        # Darkbloom keeps last_model_load_error for its whole session: an hour old when the Mac
        # emptied, it says nothing about why it is empty now.
        raw = state(T0, **refusal(T0 - 3600))
        self.assertEqual(nm.why(raw, T0, since=T0 - 100), ('other', None))
        self.assertEqual(
            nm.why({**raw, **autopilot('waiting')}, T0, since=T0 - 100)[0], 'autopilot'
        )
        self.assertEqual(nm.why(raw, T0), ('memory', 4))  # no episode to compare with
        # Refused just before the first empty reading, or since: this episode's.
        for at in (T0 - 100 - nm.CURRENT_SECONDS, T0 - 100, T0 - 5):
            self.assertEqual(nm.why(state(T0, **refusal(at)), T0, since=T0 - 100)[0], 'memory', at)

    def test_a_slot_refusal_has_no_time_and_stays_current(self):
        slot = {'slots': [{'model': QWEN, 'load_error': MEMORY_REFUSAL}]}
        raw = state(T0, **refusal(T0 - 3600), **slot)
        self.assertEqual(nm.why(raw, T0, since=T0 - 100), ('memory', 4))

    def test_autopilot_in_any_phase_and_memory_comes_first(self):
        for phase in ('shadow', 'waiting', 'active', 'paused', 'transitioning', 'recovering'):
            self.assertEqual(nm.why(state(T0, **autopilot(phase)), T0), ('autopilot', None), phase)
        raw = state(T0, **autopilot('waiting'), **refusal(T0 - 100))
        self.assertEqual(nm.why(raw, T0), ('memory', 4))

    def test_the_texts_are_plain_words(self):
        bodies = [
            nm.alert_body('memory', 4),
            nm.alert_body('memory', None),
            nm.alert_body('autopilot', None),
            nm.alert_body('other', None),
            nm.BODY_REMIND,
            nm.BODY_BACK % ('Qwen 3.5 35B', 17),
        ]
        for text in bodies + [nm.TITLE, nm.REMIND_TITLE, nm.BACK_TITLE]:
            self.assertNotIn('`', text)
            self.assertNotIn('darkbloom ', text)
            self.assertNotIn('ts.net', text)
            self.assertNotIn('—', text)
            self.assertNotIn('–', text)
        self.assertEqual(nm.alert_body('memory', 4).count('4 GB'), 1)


class ClockTests(Fixture):
    def test_nothing_before_15_minutes_then_one_alert(self):
        self.tick()
        self.go(14 * MIN)
        self.assertEqual(self.sent(), [])
        self.go(MIN)
        self.assertEqual(
            self.sent(),
            [(ACCOUNT, 'no-model-%d' % T0, nm.TITLE, nm.BODY_OTHER)],
        )
        self.assertEqual(self.push.enqueue_notice.call_args.kwargs, {})  # urgent: the kind's own

    def test_a_loaded_model_ends_the_episode_and_the_next_one_starts_over(self):
        self.tick()
        self.go(10 * MIN)
        self.go(MIN, warm=[QWEN])
        self.assertIsNone(self.watch.episode)
        self.tick()  # empty again: a new episode starts
        self.go(10 * MIN)
        self.assertEqual(self.sent(), [])
        self.go(5 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.assertNotEqual(self.sent()[0][1], 'no-model-%d' % T0)

    def test_a_stale_state_counts_nothing_and_starts_nothing(self):
        for _ in range(60 * 12):  # an hour of status files older than 15 s
            self.now += 5
            self.tick(raw=state(self.now - 60))
        self.assertEqual(self.sent(), [])
        self.assertIsNone(self.watch.episode)

    def test_a_state_without_the_warm_model_list_never_counts(self):
        raw = state(self.now)
        del raw['warm_models']
        for _ in range(60 * 12):
            self.now += 5
            raw['written_at'] = self.now - 2
            self.tick(raw=dict(raw))
        self.assertEqual(self.sent(), [])

    def test_a_short_blip_keeps_the_episode_but_is_not_counted_and_a_long_gap_ends_it(self):
        self.tick()
        self.go(10 * MIN)
        self.now += 120  # the Mac's status file stops for two minutes: unknown time, not empty time
        self.go(3 * MIN)
        self.assertEqual(self.sent(), [])  # 13 minutes of readings, not 15
        self.go(2 * MIN)
        self.assertEqual(len(self.sent()), 1)  # the same episode, two minutes later than the clock
        self.assertEqual(self.sent()[0][1], 'no-model-%d' % T0)
        self.setUp()
        self.tick()
        self.go(10 * MIN)
        self.now += 6 * MIN  # asleep for six minutes: Darkbloom wrote nothing
        self.go(6 * MIN)
        self.assertEqual(self.sent(), [])
        self.go(9 * MIN + 5)  # 15 minutes since the new episode began
        self.assertEqual(len(self.sent()), 1)

    def test_one_late_tick_counts_for_no_more_than_a_step(self):
        self.tick()
        self.now += 2 * MIN  # the loop stalled for two minutes, the state is fresh again
        self.tick()
        self.assertEqual(self.watch.episode['counted'], nm.STEP_SECONDS)
        self.assertEqual(self.watch.episode['last'], self.now)

    def test_it_never_fires_twice_for_one_episode(self):
        self.tick()
        self.go(50 * MIN)
        self.assertEqual(len(self.sent()), 1)


class WhatCountsTests(Fixture):
    def test_the_reason_is_read_when_the_alert_goes_out(self):
        self.tick()
        self.go(5 * MIN)
        self.tick(raw=state(self.now, **refusal(self.now - 10)))
        self.go(10 * MIN, **refusal(self.now - 10))
        self.assertEqual(self.sent()[0][3], nm.BODY_MEMORY % 4)

    def test_a_refusal_from_before_the_episode_does_not_name_the_reason(self):
        extra = {**autopilot('waiting'), **refusal(T0 - 3600)}
        self.tick(**extra)
        self.go(15 * MIN, **extra)
        self.assertEqual(self.sent()[0][3], nm.BODY_AUTOPILOT)
        self.assertEqual(self.events('nomodel.alert')[0]['why'], 'autopilot')

    def test_autopilot_alerts_in_every_phase(self):
        for phase in ('shadow', 'waiting', 'active', 'paused', 'transitioning', 'recovering'):
            self.setUp()
            self.tick(**autopilot(phase))
            self.go(15 * MIN, **autopilot(phase))
            self.assertEqual([a[3] for a in self.sent()], [nm.BODY_AUTOPILOT], phase)

    def test_idle_unload_chosen_is_an_empty_mac_on_purpose(self):
        self.write_config('[backend]\nidle_timeout_mins = 5\n')
        self.tick()
        self.go(40 * MIN)
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.events('nomodel.alert'), [])

    def test_the_default_idle_setting_is_not_a_choice(self):
        self.write_config('[backend]\nidle_timeout_mins = 60\n')
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)

    def test_the_off_hours_of_the_availability_schedule_are_on_purpose(self):
        days = '["mon", "tue", "wed", "thu", "fri", "sat", "sun"]'
        self.write_config(
            '[schedule]\nenabled = true\n[[schedule.windows]]\ndays = %s\nstart = "09:00"\n'
            'end = "10:00"\n' % days
        )
        self.tick()
        self.go(40 * MIN)
        self.assertEqual(self.sent(), [])
        self.write_config(
            '[schedule]\nenabled = true\n[[schedule.windows]]\ndays = %s\nstart = "00:00"\n'
            'end = "23:59"\n' % days
        )
        self.now += nm.CONTEXT_SECONDS  # the settings are read once a minute
        self.go(16 * MIN)
        self.assertEqual(len(self.sent()), 1)

    def pause(self, holds=False, ended_lately=False):
        self.o.pause_on_battery = Mock()
        self.o.pause_on_battery.holds.return_value = holds
        self.o.pause_on_battery.ended_lately.return_value = ended_lately

    def test_a_pause_on_battery_or_an_addon_hold_is_on_purpose(self):
        # Pause on battery (PR 136): every model is unloaded, the provider stays online.
        self.pause(holds=True)
        self.tick()
        self.go(40 * MIN)
        self.assertEqual(self.sent(), [])
        self.assertIsNone(self.watch.episode)
        self.pause(holds=False)  # let go: nothing counted before
        self.go(14 * MIN)
        self.assertEqual(self.sent(), [])
        self.go(MIN + 5)
        self.assertEqual(len(self.sent()), 1)

    def test_five_minutes_after_a_pause_ended_do_not_count_either(self):
        self.pause(ended_lately=True)
        self.tick()
        self.go(30 * MIN)
        self.assertEqual(self.sent(), [])
        self.pause(ended_lately=False)  # the minutes after are over
        self.go(14 * MIN)
        self.assertEqual(self.sent(), [])
        self.go(MIN + 5)
        self.assertEqual(len(self.sent()), 1)

    def test_no_pause_module_means_no_pause(self):
        for absent in (None, Mock(spec=[])):
            self.setUp()
            self.o.pause_on_battery = absent
            self.tick()
            self.go(15 * MIN)
            self.assertEqual(len(self.sent()), 1, absent)

    def test_a_pause_that_can_not_be_read_does_not_silence_the_alert(self):
        self.pause()
        self.o.pause_on_battery.holds.side_effect = RuntimeError('boom')
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)

    def test_a_pause_after_an_alert_ends_it_without_a_loaded_note(self):
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.pause(holds=True)
        self.go(MIN)
        self.pause()
        self.go(10 * MIN, warm=[QWEN])
        self.assertEqual(len(self.sent()), 1)  # no "loaded again" note for a pause the owner chose

    def test_unreadable_settings_do_not_silence_the_alert_apart_from_the_idle_rule(self):
        self.o.config_options.side_effect = RuntimeError('boom')
        self.o.read_options.side_effect = RuntimeError('boom')
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)

    def test_bloomgauge_switch_time_is_paused_not_counted(self):
        self.tick()
        self.go(10 * MIN, busy=True)
        self.go(10 * MIN)  # only these 10 minutes count
        self.assertEqual(self.sent(), [])
        self.go(5 * MIN)
        self.assertEqual(len(self.sent()), 1)

    def test_choosing_free_when_idle_after_an_alert_ends_it_without_a_loaded_note(self):
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.write_config('[backend]\nidle_timeout_mins = 5\n')
        self.now += nm.CONTEXT_SECONDS  # the settings are read once a minute
        self.go(5 * MIN)
        self.assertIsNone(self.watch.episode)
        self.assertEqual(len(self.sent()), 1)  # no "is loaded" note: nothing is loaded

    def test_a_darkbloom_update_is_paused_too(self):
        self.o.darkbloom_updating.return_value = 'Darkbloom is updating'
        self.tick()
        self.go(30 * MIN)
        self.assertEqual(self.sent(), [])
        self.o.darkbloom_updating.return_value = None
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)

    def test_darkbloom_own_load_or_drain_is_paused_too(self):
        for extra in (
            {'startup_preload_pending_models': [QWEN]},
            {'lifecycle': {'outcome': 'draining'}},
            {'model_switch': {'outcome': 'loading'}},
        ):
            self.setUp()
            self.tick(**extra)
            self.go(20 * MIN, **extra)
            self.assertEqual(self.sent(), [], extra)

    def test_a_load_darkbloom_already_refused_for_memory_is_not_under_way(self):
        # Oct 26: nothing was loading any more, even if the state still listed the model.
        extra = {'startup_preload_pending_models': [QWEN], **refusal(T0 - 1)}
        self.tick(**extra)
        self.go(15 * MIN, **extra)
        self.assertEqual(len(self.sent()), 1)

    def test_an_old_refusal_does_not_stop_a_later_load_from_being_paused(self):
        # Refused an hour before the Mac emptied; Darkbloom is now loading something else.
        extra = {'startup_preload_pending_models': [QWEN], **refusal(T0 - 3600)}
        self.tick(**extra)
        self.go(20 * MIN, **extra)
        self.assertEqual(self.sent(), [])

    def test_paused_time_can_not_hold_the_alert_back_for_ever(self):
        self.tick()
        self.go(44 * MIN, busy=True)
        self.assertEqual(self.sent(), [])
        self.go(MIN, busy=True)  # 45 minutes since the first empty reading
        self.assertEqual(len(self.sent()), 1)


class NoticeTests(Fixture):
    def alert(self):
        self.tick()
        self.go(15 * MIN)

    def test_a_reminder_at_one_hour_and_nothing_after_it(self):
        self.alert()
        self.go(44 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.go(MIN)
        keys = [a[1] for a in self.sent()]
        self.assertEqual(keys, ['no-model-%d' % T0, 'no-model-%d-1h' % T0])
        self.assertEqual(self.sent()[1][2:], (nm.REMIND_TITLE, nm.BODY_REMIND))
        self.go(3 * 3600)
        self.assertEqual(len(self.sent()), 2)

    def test_no_reminder_if_the_alert_never_went_out(self):
        self.push.enqueue_notice.return_value = False
        self.tick()
        self.go(65 * MIN)
        keys = {a[1] for a in self.sent()}
        self.assertEqual(keys, {'no-model-%d' % T0})  # still only trying the alert

    def test_loaded_again_note_after_an_alert_only_and_held_by_quiet_hours(self):
        self.alert()
        self.go(2 * MIN, warm=[QWEN])
        note = self.push.enqueue_notice.call_args
        self.assertEqual(note.args[1], 'no-model-%d-back' % T0)
        self.assertEqual(note.args[2], nm.BACK_TITLE)
        self.assertEqual(note.args[3], nm.BODY_BACK % (nm.model_label([QWEN]), 15))
        self.assertEqual(note.kwargs, {'urgent': False})
        self.assertEqual(len(self.sent()), 2)

    def test_a_recovery_before_the_alert_says_nothing(self):
        self.tick()
        self.go(10 * MIN)
        self.go(MIN, warm=[QWEN])
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.events('nomodel.alert'), [])
        self.assertEqual(self.events('nomodel.clear'), [])

    def test_an_episode_out_of_sight_ends_without_a_note(self):
        self.alert()
        self.now += 2 * 3600  # the Mac slept; Darkbloom wrote nothing
        self.go(MIN, warm=[QWEN])
        self.assertEqual(len(self.sent()), 1)
        clear = self.events('nomodel.clear')
        self.assertEqual(clear, [{'minutes': 15}])  # stops at the last empty reading

    def test_a_note_still_goes_after_a_short_stale_moment(self):
        self.alert()
        self.now += 60  # one minute of status files too old to read
        self.go(MIN, warm=[QWEN])
        self.assertEqual([a[1] for a in self.sent()][-1], 'no-model-%d-back' % T0)

    def test_an_alert_the_channel_never_took_is_dropped_when_the_model_loads(self):
        self.push.enqueue_notice.return_value = False
        self.alert()
        self.push.enqueue_notice.reset_mock()
        self.push.enqueue_notice.return_value = True
        self.go(MIN, warm=[QWEN])
        self.assertEqual(self.sent(), [])  # no alert for an episode that is over, no note either

    def test_an_alert_the_channel_refused_does_not_outlive_its_episode(self):
        # Lane 5, Oct 27: refused until the Mac went out of sight, it sent late and a second
        # alert followed 15 minutes after.
        self.push.enqueue_notice.return_value = False
        self.alert()
        self.assertTrue(self.watch.queued('alert'))
        first = self.watch.episode['start']
        self.push.enqueue_notice.reset_mock()
        self.push.enqueue_notice.return_value = True
        self.now += 10 * MIN  # asleep: Darkbloom wrote nothing
        self.tick()
        self.assertEqual(self.sent(), [])
        self.assertFalse(self.watch.queued('alert'))
        self.assertNotEqual(self.watch.episode['start'], first)
        self.assertEqual(self.events('nomodel.clear'), [{'minutes': 15}])
        self.go(15 * MIN)
        self.go(15 * MIN)
        self.assertEqual([a[1] for a in self.sent()], ['no-model-%d' % self.watch.episode['start']])

    def test_a_notice_waiting_in_the_queue_is_dropped_when_the_mac_is_out_of_sight(self):
        self.push.enqueue_notice.return_value = False
        self.alert()
        self.push.enqueue_notice.return_value = True
        self.push.enqueue_notice.reset_mock()
        self.now += 10 * MIN
        self.tick(raw=state(self.now - 60))  # Darkbloom is still starting: nothing to read
        self.assertEqual(self.sent(), [])
        self.assertEqual(self.watch.pending, [])
        self.assertIsNone(self.watch.episode)
        self.go(MIN, warm=[QWEN])
        self.assertEqual(self.sent(), [])  # and no note for an episode nobody saw the end of

    def test_events_are_written_once_per_episode(self):
        self.alert()
        self.go(50 * MIN)
        self.assertEqual(self.events('nomodel.alert'), [{'minutes': 15, 'why': 'other'}])
        self.go(MIN, warm=[QWEN])
        self.assertEqual(self.events('nomodel.clear'), [{'minutes': 65}])
        self.go(5 * MIN, warm=[QWEN])
        self.assertEqual(len(self.events('nomodel.clear')), 1)

    def test_the_event_names_the_reason(self):
        self.tick(**autopilot('waiting'))
        self.go(15 * MIN, **autopilot('waiting'))
        self.assertEqual(self.events('nomodel.alert'), [{'minutes': 15, 'why': 'autopilot'}])

    def test_a_refused_notice_is_tried_again_every_30_seconds(self):
        self.push.enqueue_notice.return_value = False
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.go(25)
        self.assertEqual(len(self.sent()), 1)
        self.go(10)
        self.assertEqual(len(self.sent()), 2)
        self.push.enqueue_notice.return_value = True
        self.go(60)
        taken = len(self.sent())
        self.go(10 * MIN)
        self.assertEqual(len(self.sent()), taken)  # taken once, not repeated
        self.assertIsNotNone(self.watch.episode['alerted'])

    def test_a_notice_the_channel_already_has_counts_as_sent(self):
        self.push.enqueue_notice.return_value = False
        self.push.has_event.return_value = True
        self.alert()
        self.go(10 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.assertIsNotNone(self.watch.episode['alerted'])

    def test_a_late_notice_says_when_it_happened(self):
        self.push.enqueue_notice.return_value = False
        self.alert()
        at = self.now
        self.go(7 * MIN)
        self.push.enqueue_notice.return_value = True
        self.go(MIN)
        body = self.sent()[-1][3]
        self.assertEqual(body, '%s (at %s)' % (nm.BODY_OTHER, nm.clock_label(at)))

    def test_a_channel_that_raises_never_stops_the_watch(self):
        self.push.enqueue_notice.side_effect = RuntimeError('boom')
        self.alert()
        self.assertIsNone(self.watch.episode['alerted'])
        self.push.enqueue_notice.side_effect = None
        self.go(MIN)
        self.assertIsNotNone(self.watch.episode['alerted'])

    def test_the_note_is_dropped_when_it_is_hours_old(self):
        self.alert()
        self.push.enqueue_notice.return_value = False
        self.go(MIN, warm=[QWEN])  # the note is queued and refused
        self.now += nm.NOTE_FRESH_SECONDS + 1
        self.push.enqueue_notice.return_value = True
        count = len(self.sent())
        self.tick(warm=[QWEN])
        self.assertEqual(len(self.sent()), count)
        self.assertEqual(self.watch.pending, [])


class SavedEpisodeTests(Fixture):
    def test_a_relaunch_picks_the_episode_up_without_a_second_alert(self):
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.watch = NoModelWatch(self.h)  # BloomGauge was reopened
        self.go(10 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.go(35 * MIN)
        self.assertEqual([a[1] for a in self.sent()][-1], 'no-model-%d-1h' % T0)

    def test_a_stale_saved_episode_ends_at_the_first_tick_not_when_a_state_turns_up(self):
        self.tick()
        self.go(15 * MIN)
        self.watch = NoModelWatch(self.h)
        self.now += 10 * MIN  # BloomGauge was closed for ten minutes
        self.tick(raw=state(self.now - 60))  # Darkbloom's state is not fresh yet
        self.assertEqual(self.events('nomodel.clear'), [{'minutes': 15}])
        self.assertIsNone(self.watch.episode)
        self.assertIsNone(NoModelWatch(self.h).episode)
        self.assertEqual(len(self.sent()), 1)  # the alert from before; no note

    def test_a_relaunch_in_the_wait_still_alerts_at_15_minutes_since_the_start(self):
        self.tick()
        self.go(10 * MIN)
        self.watch = NoModelWatch(self.h)
        self.go(5 * MIN)
        self.assertEqual([a[1] for a in self.sent()], ['no-model-%d' % T0])

    def test_nothing_is_restored_from_a_finished_episode_or_junk(self):
        self.tick()
        self.go(3 * MIN)
        self.go(MIN, warm=[QWEN])
        self.assertIsNone(NoModelWatch(self.h).episode)
        for junk in (
            None,
            'x',
            [],
            {'start': 'a'},
            {'start': 1.0, 'last': 2.0},
            {'start': float('nan'), 'last': 1, 'counted': 0},
        ):
            self.h.cache(nm.KEY, junk)
            self.assertIsNone(NoModelWatch(self.h).episode, junk)

    def test_an_unwritable_history_never_stops_the_watch(self):
        self.watch.h = Mock()
        self.watch.h.cache.side_effect = RuntimeError('disk')
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)


class ReadOnlyTests(Fixture):
    def test_the_watcher_only_reads_from_the_optimizer(self):
        self.tick()
        self.go(65 * MIN)
        self.go(MIN, warm=[QWEN])
        called = {c[0] for c in self.o.method_calls}
        self.assertLessEqual(called, {'read_options', 'config_options', 'darkbloom_updating'})
        pushed = {c[0] for c in self.push.method_calls}
        self.assertLessEqual(pushed, {'enqueue_notice', 'has_event'})


class HostileOptimizer:
    """A provider whose every command and reading raises (the doc's "Cannot hurt earning" test)."""

    def __getattr__(self, name):
        raise RuntimeError('every call raises: ' + name)


class CannotHurtEarningTests(Fixture):
    def test_the_alert_still_goes_out_when_every_optimizer_call_raises(self):
        self.o = HostileOptimizer()
        self.tick()
        self.go(15 * MIN)
        self.assertEqual(len(self.sent()), 1)
        self.go(50 * MIN)
        self.assertEqual(len(self.sent()), 2)  # the reminder
        self.go(MIN, warm=[QWEN])
        self.assertEqual(len(self.sent()), 3)  # the note

    def test_a_channel_whose_every_call_raises_keeps_the_episode(self):
        # collector.notification_loop wraps tick() so the other alerts still run; here: a push
        # that raises on every call leaves the episode and the decisions intact.
        self.push.enqueue_notice.side_effect = RuntimeError('boom')
        self.push.has_event.side_effect = RuntimeError('boom')
        self.tick()
        self.go(20 * MIN)
        self.assertIsNone(self.watch.episode['alerted'])


class Oct26Replay(unittest.TestCase):
    """Autopilot joined, Qwen refused for memory, nothing loaded: an alert at minute 15, naming the
    shortfall, without a single command to Darkbloom."""

    def setUp(self):
        from fake_darkbloom import QWEN as FAKE_QWEN, autopilot_mac

        self.model = FAKE_QWEN
        self.mac = autopilot_mac('waiting', models=(FAKE_QWEN,))
        self.addCleanup(self.mac.stop)
        self.h = History(':memory:')
        self.addCleanup(self.h.close)
        self.now = self.mac.clock.time()
        bloom_events.reset(clock=lambda: self.now)
        self.addCleanup(bloom_events.reset)
        self.push = fake_push()
        self.o = Mock()
        self.o.home = self.mac.home
        self.o.read_options.return_value = (None, [])
        self.o.config_options.return_value = ()
        self.o.darkbloom_updating.return_value = None
        self.o.pause_on_battery = None
        self.watch = NoModelWatch(self.h)

    def run_for(self, seconds, step=5):
        for _ in range(int(seconds // step)):
            self.mac.sleep(step)
            self.now = self.mac.clock.time()
            self.watch.tick(ACCOUNT, DEVICE, self.mac.raw(), self.now, self.o, False, self.push)

    def test_oct26(self):
        db = self.mac.darkbloom
        self.run_for(60)
        self.assertEqual(self.mac.raw()['warm_models'], [self.model])
        self.assertIsNone(self.watch.episode)
        commands = len(db.commands)
        # The Join's restart leaves the Mac unable to load the model.
        db.proc.warm = {}
        db.hidden_cache_gb = 30
        self.assertFalse(db.begin_load(db.proc, self.model, self.mac.clock.time(), 'request'))
        self.run_for(14 * MIN)
        self.assertEqual(self.push.enqueue_notice.call_args_list, [])
        self.run_for(MIN + 10)
        self.assertEqual(self.push.enqueue_notice.call_count, 1)
        account, key, title, body = self.push.enqueue_notice.call_args.args
        self.assertEqual((account, title), (ACCOUNT, nm.TITLE))
        # (X GB free, need Y GB): the message is Darkbloom's own wording, whole gigabytes.
        free, need = db.refusals[-1][2].split('(')[1].split(' GB free, need ')
        gb = max(1, round(float(need.split(' ')[0]) - float(free)))
        self.assertEqual(body, nm.BODY_MEMORY % gb)
        self.assertEqual(self.events_of('nomodel.alert')[0]['why'], 'memory')
        # BloomGauge sent Darkbloom nothing while it watched.
        self.assertEqual(len(db.commands), commands)
        # The model loads again (Autopilot off, a purge): one note, no second alert.
        db.hidden_cache_gb = 0
        self.assertTrue(db.begin_load(db.proc, self.model, self.mac.clock.time(), 'request'))
        self.run_for(3 * MIN)
        self.assertEqual(self.mac.raw()['warm_models'], [self.model])
        self.assertEqual(self.push.enqueue_notice.call_count, 2)
        self.assertEqual(self.push.enqueue_notice.call_args.kwargs, {'urgent': False})
        self.assertEqual(len(db.commands), commands)

    def events_of(self, name):
        return [e['fields'] for e in bloom_events.report_events() if e['event'] == name]


if __name__ == '__main__':
    unittest.main()
