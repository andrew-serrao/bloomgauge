"""S-1 (Control-tab audit, Oct 25 2026): a pair you picked that never loads goes back.

Andrew: "go back to model serving before". A Manual set of two models (manual_selection.admit_set)
whose start never loads left a Mac serving nothing: Keep this Mac earning waited to "restore" the
pair ("Not enough free memory to restore it yet") with no memory of what ran before. Now the pick
writes down the model Darkbloom was serving (state['pickFrom'], manager.pick_origin), and the
Guardian's watchdog (manager.pick_back) starts that model again when no model of the pair is
loaded and the pair cannot fit, or a restore of it already failed.

The fake Darkbloom drives the real Optimizer, Manager, Guardian and manual selection end to end.
A 48 GB Mac serves GPT-OSS; other apps then take 24 GB, so Gemma + Qwen cannot load.
"""

import copy
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

import fake_darkbloom
import manager
import optimizer
from fake_darkbloom import GEMMA, GPT, QWEN, Model, user_mac
from model_combinations import selection_key
from test_guardian_modes import keep_earning

PAIR = [QWEN, GEMMA]
PAIR_KEY = selection_key(PAIR)
# Models for a pair that shares nothing with the pair it goes back to, and is too big to load
# even one of its models where the old pair still fits.
TINY, BIG_A, BIG_B, BIG_C = 'tiny-2b-test', 'big-a-26b-test', 'big-b-27b-test', 'big-c-28b-test'
EXTRA = {
    TINY: Model(TINY, 2.0, 24, 10),
    BIG_A: Model(BIG_A, 26.0, 24, 40),
    BIG_B: Model(BIG_B, 27.0, 24, 40),
    BIG_C: Model(BIG_C, 28.0, 24, 40),
}
MINUTE = 60


class ModelOutage:
    """network_health with a Darkbloom problem that concerns one model (outage(model=...))."""

    def __init__(self, key, until):
        self.key, self.until = key, until

    def outage(self, now=None, model=None):
        if now >= self.until or model != self.key:
            return None
        return {'since': now - 60, 'scope': 'model', 'key': self.key, 'dropPct': 60, 'detail': ''}

    def signal(self, now=None, model=None):
        return 'model' if self.outage(now, model) else None


def pick(mac, models, verify=False):
    """Confirm a Manual set in the model controls: None once accepted, else the refusal."""
    o = mac.app
    mac.refresh_ui()
    view = o.manual_snapshot()
    body = {
        'action': 'select-set',
        'requestId': str(uuid.uuid4()),
        'models': list(models),
        'expectedProvider': view['providerControl'].get('version') or '',
        'expectedSession': view.get('session') or '',
        'verifyRuntime': verify,
    }
    return mac.act('select-set', lambda: o.manual_selection.action_set(body, 'mac'))


class PickBackCase(unittest.TestCase):
    def mac(self, before=(GPT,), memory_gb=48, squeeze=24, keep=True, **spec):
        """A Mac serving `before` with Keep this Mac earning on; then other apps take `squeeze` GB."""
        mac = user_mac(models=before, memory_gb=memory_gb, **spec)
        self.addCleanup(mac.stop)
        mac.restart_budget = True  # as the collector attaches Guardian's restart budget
        mac.launch()
        mac.run(15 * MINUTE)
        self.assertEqual(sorted(mac.raw()['warm_models']), sorted(before))
        if not keep:
            keep_earning(mac, False)
        mac.base_used_gb = squeeze
        mac.run(MINUTE)
        return mac

    def shown(self, mac):
        """Every line BloomGauge showed or logged."""
        return [e[3] for e in mac.events()] + [e[2][2] or '' for e in mac.log if e[1] == 'status']

    def state(self, mac, key):
        with mac.app.lock:
            return mac.app.state.get(key)

    def serves(self, mac, models):
        raw = mac.raw()
        return raw.get('advertised_models') == list(models) and raw.get('warm_models') == list(
            models
        )


class WayBackTests(PickBackCase):
    def test_a_pair_that_cannot_load_goes_back_to_the_model_serving_before(self):
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        self.assertEqual(self.state(mac, 'pickFrom')['from'], GPT)
        self.assertEqual(self.state(mac, 'pickFrom')['pick'], PAIR_KEY)
        self.assertEqual(mac.raw()['warm_models'], [])  # the pair never loaded: nothing serves
        self.assertTrue(mac.run(40 * MINUTE, until=lambda: self.serves(mac, [GPT])))
        self.assertEqual(len(mac.darkbloom.starts), 2)  # the pair, then the way back
        self.assertIsNone(self.state(mac, 'pickFrom'))  # the pick is over
        self.assertEqual(self.state(mac, 'mode'), 'observe')  # still Manual
        self.assertEqual(self.state(mac, 'expectedModel'), GPT)
        result = self.state(mac, 'manualResult')
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(
            result['detail'],
            'Your pick Gemma 4 26B + Qwen 3.5 35B A3B didn’t load. Now serving GPT-OSS 20B, '
            'which was serving before it.',
        )
        notices = [e[3] for e in mac.events(('manager-notice',))]
        self.assertEqual(len(notices), 1, notices)
        self.assertIn('there isn’t enough free memory for it', notices[0])
        self.assertIn(
            'BloomGauge goes back to GPT-OSS 20B, which was serving before it', notices[0]
        )
        recovered = [e[3] for e in mac.events(('recovered',))]
        self.assertEqual(len(recovered), 1, recovered)
        self.assertTrue(recovered[0].endswith('Pick it again to retry.'), recovered)
        for text in self.shown(mac):  # display names, never a combo key or a model id
            self.assertNotIn('@combo:', text)
            self.assertNotIn(GPT, text)
            self.assertNotIn(QWEN, text)
        # It stays: no second go-back, no new start of the pair, nothing paused.
        mac.run(6 * 3600)
        self.assertTrue(self.serves(mac, [GPT]))
        self.assertEqual(len(mac.darkbloom.starts), 2)
        self.assertEqual(self.state(mac, 'mode'), 'observe')
        self.assertEqual(mac.errors, [])

    def test_the_wait_and_the_failed_pick_say_where_the_mac_goes_back_to(self):
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        self.assertEqual(
            self.state(mac, 'manualResult')['detail'],
            'Darkbloom started, but none of these models became ready. If they can’t load, '
            'BloomGauge goes back to GPT-OSS 20B, which was serving before.',
        )
        waiting = []

        def waits():
            with mac.app.lock:
                waiting.append(mac.app.detail or '')
            return self.serves(mac, [GPT])

        self.assertTrue(mac.run(40 * MINUTE, until=waits))
        wait = [d for d in waiting if 'If it is still not ready at' in d]
        self.assertTrue(wait, waiting)
        for text in wait:  # not "restores Gemma 4 26B + Qwen 3.5 35B A3B": it won't
            self.assertIn('BloomGauge goes back to GPT-OSS 20B (serving before your pick)', text)
            self.assertNotIn('BloomGauge restores', text)

    def test_a_pair_that_fits_by_the_memory_check_is_tried_once_before_going_back(self):
        # BloomGauge's check says the pair fits, Darkbloom refuses it: one restore of the pair
        # fails, then the way back (the attempt count is what tells them apart).
        mac = self.mac()
        o = mac.app
        budget = o.selection_budget

        def fits(target, live, raw, manual=False):
            row = budget(target, live, raw, manual)
            return (
                {**row, 'afterUnloadGB': row['requiredGB'] + 5}
                if row and target == PAIR_KEY
                else row
            )

        o.selection_budget = fits
        self.assertIsNone(pick(mac, PAIR))
        self.assertTrue(mac.run(60 * MINUTE, until=lambda: self.serves(mac, [GPT])))
        self.assertEqual(
            len(mac.darkbloom.starts), 3
        )  # the pick, the restore of the pair, the way back
        notices = [e[3] for e in mac.events(('manager-notice',))]
        self.assertEqual(len(notices), 1, notices)
        self.assertIn('restoring it failed', notices[0])
        self.assertIsNone(self.state(mac, 'pickFrom'))

    def test_a_pair_that_cannot_be_loaded_at_all_says_so(self):
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        o = mac.app
        budget = o.selection_budget  # a model of the pair is no longer available to load
        o.selection_budget = lambda target, live, raw, manual=False: (
            None if target == PAIR_KEY else budget(target, live, raw, manual)
        )
        self.assertTrue(mac.run(40 * MINUTE, until=lambda: self.serves(mac, [GPT])))
        [notice] = [e[3] for e in mac.events(('manager-notice',))]
        self.assertIn('it isn’t available to load right now', notice)
        self.assertNotIn('enough free memory', notice)

    def test_the_way_back_survives_bloomgauge_reopening(self):
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        mac.run(2 * MINUTE)
        mac.launch()  # BloomGauge quits and opens again
        mac.run(MINUTE)
        self.assertEqual(self.state(mac, 'pickFrom')['from'], GPT)
        self.assertTrue(mac.run(40 * MINUTE, until=lambda: self.serves(mac, [GPT])))
        self.assertEqual(len(mac.darkbloom.starts), 2)

    def test_a_pair_goes_back_to_a_pair(self):
        with mock.patch.dict(fake_darkbloom.MODELS, EXTRA):
            mac = self.mac(
                before=(GPT, TINY), memory_gb=64, squeeze=34, downloaded=(GPT, TINY, BIG_A, BIG_B)
            )
            old = sorted([GPT, TINY])
            self.assertIsNone(pick(mac, old))  # your Manual set, as you started it
            self.assertEqual(self.state(mac, 'manualSet')['models'], old)
            self.assertIsNone(self.state(mac, 'pickFrom'))
            self.assertIsNone(pick(mac, [BIG_A, BIG_B]))
            self.assertEqual(self.state(mac, 'pickFrom')['from'], selection_key(old))
            self.assertTrue(mac.run(40 * MINUTE, until=lambda: self.serves(mac, old)))
            self.assertEqual(
                self.state(mac, 'manualResult')['detail'],
                'Your pick Big A 26B Test + Big B 27B Test didn’t load. Now serving '
                'GPT-OSS 20B + Tiny 2B Test, which were serving before it.',
            )
            self.assertEqual(len(mac.darkbloom.starts), 2)
            self.assertIsNone(self.state(mac, 'pickFrom'))
            self.assertEqual(self.state(mac, 'expectedModel'), selection_key(old))
            mac.run(3 * 3600)  # your set is yours again: kept as before, nothing more is sent
            self.assertEqual(self.state(mac, 'manualSet')['models'], old)
            self.assertTrue(
                mac.control_view()['keepEarning']['detail'].startswith(
                    'Keeping your 2 models running.'
                )
            )
            self.assertEqual(len(mac.darkbloom.starts), 2)

    def test_another_pair_picked_before_the_first_loaded_keeps_the_way_back(self):
        with mock.patch.dict(fake_darkbloom.MODELS, EXTRA):
            mac = self.mac(memory_gb=64, squeeze=34, downloaded=(GPT, BIG_A, BIG_B, BIG_C))
            self.assertIsNone(pick(mac, [BIG_A, BIG_B]))
            mac.run(5 * MINUTE)
            self.assertEqual(mac.raw()['warm_models'], [])  # the first pair never loaded
            self.assertIsNone(pick(mac, [BIG_B, BIG_C]))  # so you try another
            record = self.state(mac, 'pickFrom')
            self.assertEqual(
                record['from'], GPT
            )  # what served before both, not a pair that never did
            self.assertEqual(record['pick'], selection_key([BIG_B, BIG_C]))
            self.assertEqual(
                self.state(mac, 'manualResult')['detail'],
                'Darkbloom started, but none of these models became ready. If they can’t load, '
                'BloomGauge goes back to GPT-OSS 20B, which was serving before.',
            )
            self.assertTrue(mac.run(60 * MINUTE, until=lambda: self.serves(mac, [GPT])))
            self.assertEqual(len(mac.darkbloom.starts), 3)  # both pairs, then the way back
            self.assertIsNone(self.state(mac, 'pickFrom'))

    def test_the_same_pair_confirmed_again_still_goes_back(self):
        # "Pick it again to retry": Darkbloom already advertises these models, so the pick is
        # "unchanged" and sends nothing, and a pair kept as a set would wait for ever.
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        mac.run(2 * MINUTE)
        self.assertIsNone(pick(mac, PAIR))
        self.assertEqual(self.state(mac, 'manualResult')['status'], 'unchanged')
        self.assertEqual(self.state(mac, 'pickFrom')['from'], GPT)
        self.assertTrue(mac.run(60 * MINUTE, until=lambda: self.serves(mac, [GPT])))
        self.assertEqual(len(mac.darkbloom.starts), 2)  # the first pick, the way back
        result = self.state(mac, 'manualResult')
        self.assertEqual(result['status'], 'failed')  # not "already running"
        self.assertEqual(
            result['detail'],
            'Your pick Gemma 4 26B + Qwen 3.5 35B A3B didn’t load. Now serving GPT-OSS 20B, '
            'which was serving before it.',
        )
        self.assertIsNone(self.state(mac, 'pickFrom'))

    def test_a_pair_confirmed_again_that_then_loads_ends_the_pick(self):
        mac = self.mac(memory_gb=64, squeeze=6)
        mac.darkbloom.load_scale = 30  # ~20 minutes to load: past the pick's wait
        self.assertIsNone(pick(mac, PAIR))
        self.assertEqual(self.state(mac, 'manualResult')['status'], 'failed')
        self.assertIsNone(pick(mac, PAIR))  # confirmed again while it loads
        self.assertEqual(self.state(mac, 'manualResult')['status'], 'unchanged')
        self.assertIsNotNone(self.state(mac, 'pickFrom'))
        self.assertTrue(mac.run(90 * MINUTE, until=lambda: self.serves(mac, sorted(PAIR))))
        mac.run(3 * MINUTE)
        self.assertIsNone(self.state(mac, 'pickFrom'))  # a loaded set is not asked to go back
        self.assertEqual(len(mac.darkbloom.starts), 1)
        mac.base_used_gb = 40  # later, memory is short and the pair rests: it stays
        mac.run(3 * 3600)
        self.assertEqual(len(mac.darkbloom.starts), 1)

    def test_a_go_back_that_is_held_is_told_once(self):
        mac = self.mac()
        o = mac.app
        real = o.guardian_check
        held = []

        def check(who, kind, why, **kw):
            if who == 'guardian.watchdog' and kw.get('record') and len(held) < 2:
                held.append(why)  # the restart budget holds the command back, nothing is sent
                return 'The restart budget holds it for now.'
            return real(who, kind, why, **kw)

        o.guardian_check = check
        self.assertIsNone(pick(mac, PAIR))
        lines = []

        def goes_back():
            with o.lock:
                lines.append(o.detail or '')
            return self.serves(mac, [GPT])

        self.assertTrue(mac.run(120 * MINUTE, until=goes_back))
        self.assertEqual(len(held), 2)
        self.assertEqual(len(mac.darkbloom.starts), 2)
        notices = [e[3] for e in mac.events(('manager-notice',))]
        self.assertEqual(len(notices), 1, notices)
        waiting = [d for d in lines if 'didn’t load' in d and 'budget holds it' in d]
        self.assertTrue(waiting, lines)
        for text in waiting:  # it is GPT-OSS that waits to be restored, not the pair
            self.assertIn('Restoring GPT-OSS 20B: ', text)
            self.assertNotIn('Restoring Gemma', text)

    def test_an_outage_of_the_model_before_holds_the_way_back(self):
        mac = self.mac()
        o = mac.app
        until = mac.clock.now + 90 * MINUTE
        o.network_health = ModelOutage(GPT, until)  # a Darkbloom problem with GPT-OSS only
        self.assertIsNone(pick(mac, PAIR))
        mac.run(until - 20 * MINUTE - mac.clock.now)  # far past every wait of the watchdog
        self.assertEqual(len(mac.darkbloom.starts), 1)  # nothing restarts into the problem
        with o.lock:
            self.assertIn('Not restoring: nothing to fix on this Mac', o.detail)
        self.assertTrue(mac.run(60 * MINUTE, until=lambda: self.serves(mac, [GPT])))
        self.assertGreaterEqual(mac.darkbloom.starts[-1][0], until)


class NoWayBackTests(PickBackCase):
    def test_with_keep_this_mac_earning_off_nothing_restarts_by_itself(self):
        mac = self.mac(keep=False)
        self.assertIsNone(pick(mac, PAIR))
        self.assertEqual(
            self.state(mac, 'manualResult')['detail'],
            'Darkbloom started, but none of these models became ready. BloomGauge '
            'didn’t start any other model.',  # the promise of a way back needs the Guardian
        )
        mac.run(3 * 3600)
        self.assertEqual(len(mac.darkbloom.starts), 1)
        self.assertEqual(mac.raw()['warm_models'], [])

    def test_a_pair_with_one_model_loaded_keeps_serving_that_model(self):
        # Gemma serves; GPT-OSS + Qwen on 48 GB: Darkbloom loads GPT-OSS and refuses Qwen.
        mac = self.mac(before=(GEMMA,), squeeze=6)
        self.assertIsNone(pick(mac, [GPT, QWEN]))
        self.assertEqual(self.state(mac, 'pickFrom')['from'], GEMMA)
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        self.assertIn(  # no promise of a way back: GPT-OSS serves
            'BloomGauge didn’t start any other model.', self.state(mac, 'manualResult')['detail']
        )
        mac.run(3 * 3600)
        self.assertEqual(mac.raw()['warm_models'], [GPT])
        self.assertEqual(len(mac.darkbloom.starts), 1)  # the pick only: no restart, no go-back
        self.assertEqual(self.state(mac, 'manualResult')['status'], 'failed')

    def test_a_before_model_that_does_not_fit_either_changes_nothing(self):
        mac = self.mac(squeeze=40)  # other apps hold 40 of 48 GB: not even GPT-OSS fits
        self.assertIsNone(pick(mac, PAIR))
        mac.run(60 * MINUTE)
        self.assertEqual(len(mac.darkbloom.starts), 1)
        self.assertEqual(mac.raw()['warm_models'], [])
        with mac.app.lock:
            self.assertIn('Not enough free memory to restore', mac.app.detail)
        # The memory comes back: the Mac goes back as soon as there is room for it.
        mac.base_used_gb = 6
        self.assertTrue(mac.run(40 * MINUTE, until=lambda: self.serves(mac, [GPT])))

    def test_a_pair_that_loads_slowly_is_not_given_up(self):
        mac = self.mac(memory_gb=64, squeeze=6)
        mac.darkbloom.load_scale = 30  # the pair takes ~20 minutes to load, past the pick's wait
        self.assertIsNone(pick(mac, PAIR))
        self.assertEqual(self.state(mac, 'manualResult')['status'], 'failed')
        self.assertTrue(
            mac.run(90 * MINUTE, until=lambda: self.serves(mac, sorted(PAIR))), mac.raw()
        )
        self.assertEqual(len(mac.darkbloom.starts), 1)
        mac.run(MINUTE)
        self.assertIsNone(self.state(mac, 'pickFrom'))  # loaded: the pick is over

    def test_a_pair_that_loads_clears_the_record(self):
        mac = self.mac(memory_gb=64, squeeze=6)
        self.assertIsNone(pick(mac, PAIR))
        self.assertEqual(self.state(mac, 'manualResult')['status'], 'completed')
        mac.run(5 * MINUTE)
        self.assertIsNone(self.state(mac, 'pickFrom'))
        self.assertEqual(self.state(mac, 'manualSet')['models'], PAIR)
        self.assertTrue(self.serves(mac, sorted(PAIR)))

    # A pick goes by `darkbloom switch` since 1.65 (test_manual_live_switch.py); this one replays the start path.
    @mock.patch.object(optimizer, 'MANUAL_LIVE_SWITCH', False)
    def test_a_later_pick_of_another_model_ends_the_way_back(self):
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        mac.run(5 * MINUTE)
        self.assertIsNotNone(self.state(mac, 'pickFrom'))
        mac.base_used_gb = 6
        mac.run(MINUTE)
        self.assertIsNone(mac.ui_select(GEMMA))  # one model, by hand: Optimizer.switch
        mac.run(40 * MINUTE)
        self.assertTrue(self.serves(mac, [GEMMA]))  # not GPT-OSS
        self.assertIsNone(self.state(mac, 'pickFrom'))
        self.assertEqual(len(mac.darkbloom.starts), 2)

    def test_no_record_when_nothing_served_before_the_pick(self):
        for initial in ('stopped', 'drained'):
            with self.subTest(initial):
                mac = user_mac(models=(GPT,), memory_gb=64, initial=initial)
                self.addCleanup(mac.stop)
                mac.restart_budget = True
                mac.launch()
                mac.run(5 * MINUTE)
                self.assertEqual(pick(mac, PAIR), None)
                self.assertIsNone(self.state(mac, 'pickFrom'))

    def test_no_record_for_the_same_pair_or_for_three_models(self):
        mac = self.mac(before=PAIR, memory_gb=64, squeeze=6)
        self.assertIsNone(pick(mac, PAIR))  # already running
        self.assertIsNone(self.state(mac, 'pickFrom'))
        self.assertIsNone(pick(mac, [GPT, GEMMA, QWEN]))
        self.assertIsNone(self.state(mac, 'pickFrom'))
        mac = self.mac(memory_gb=64, squeeze=6)
        self.assertIsNone(pick(mac, [GPT, GEMMA, QWEN]))
        self.assertIsNone(self.state(mac, 'pickFrom'))  # a list of three is Darkbloom's own


class RuleTests(PickBackCase):
    """The conditions in manager.ManagerControl.pick_back, on a Mac whose pair cannot load."""

    def after_pick(self, **change):
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        with mac.app.lock:
            record = mac.app.state['pickFrom']
            record.update(change)
            mac.app.save()
        return mac

    def assertStays(self, mac):
        mac.run(2 * 3600)
        self.assertEqual(len(mac.darkbloom.starts), 1)
        self.assertEqual(mac.raw()['warm_models'], [])

    def test_a_record_older_than_six_hours_is_not_used(self):
        mac = self.mac()
        self.assertIsNone(pick(mac, PAIR))
        with mac.app.lock:
            mac.app.state['pickFrom']['at'] -= manager.PICK_BACK_SECONDS + 60
            mac.app.save()
        self.assertStays(mac)

    def test_a_record_of_another_pick_is_not_used(self):
        self.assertStays(self.after_pick(pick=selection_key([GPT, QWEN])))

    def test_a_record_naming_a_model_that_is_not_here_is_not_used(self):
        self.assertStays(self.after_pick(**{'from': 'a-model-this-mac-never-had'}))

    def test_a_record_without_a_time_is_not_used(self):
        self.assertStays(self.after_pick(at=None))


class OriginTests(unittest.TestCase):
    """manager.pick_origin: what a Manual set of two writes down."""

    NOW = 1_800_000_000.0

    def raw(self, advertised=(GPT,), warm=(GPT,), **extra):
        return {
            'started_at': self.NOW - 3600,
            'written_at': self.NOW - 2,
            'pid': 4,
            'advertised_models': list(advertised),
            'warm_models': list(warm),
            'trust': {'status': 'online', 'trust_level': 'hardware'},
            **extra,
        }

    def origin(self, raw, models=PAIR, seen=False):
        return manager.pick_origin(raw, models, 'req-1', self.NOW, seen)

    def test_it_names_the_model_or_pair_serving_now(self):
        self.assertEqual(
            self.origin(self.raw()),
            {'id': 'req-1', 'at': self.NOW, 'pick': PAIR_KEY, 'from': GPT},
        )
        self.assertEqual(
            self.origin(self.raw(advertised=(GPT, GEMMA), warm=(GPT, GEMMA)), [QWEN, TINY])['from'],
            selection_key([GPT, GEMMA]),
        )

    def test_it_names_nothing_when_there_is_nothing_to_go_back_to(self):
        cases = {
            'the same pair': self.origin(self.raw(advertised=PAIR, warm=PAIR)),
            'three models': self.origin(self.raw(), [GPT, GEMMA, QWEN]),
            'one model': self.origin(self.raw(), [GEMMA]),
            'nothing advertised': self.origin(self.raw(advertised=(), warm=())),
            'nothing loaded': self.origin(self.raw(warm=())),
            'a load error': self.origin(
                self.raw(warm=(), last_model_load_error={'model': GPT, 'at': self.NOW - 60}),
                seen=True,
            ),
            'a stale reading': self.origin({**self.raw(), 'written_at': self.NOW - 600}, seen=True),
            'a list of three serving': self.origin(
                self.raw(advertised=(GPT, GEMMA, QWEN), warm=(GPT, GEMMA, QWEN))
            ),
            'no reading': self.origin(None),
            'a drain that timed out': self.origin(self.raw(lifecycle={'outcome': 'timedOut'})),
        }
        for name, record in cases.items():
            with self.subTest(name):
                self.assertIsNone(record)

    def test_a_model_resting_after_an_idle_unload_counts_only_if_it_was_seen_ready(self):
        resting = self.raw(warm=())
        self.assertIsNone(self.origin(resting, seen=False))
        self.assertEqual(self.origin(resting, seen=True)['from'], GPT)

    def earlier(self, **change):
        return {'id': 'req-0', 'at': self.NOW - 600, 'pick': PAIR_KEY, 'from': GPT, **change}

    def carried(self, raw=None, models=PAIR, earlier=False):
        earlier = self.earlier() if earlier is False else earlier
        return manager.pick_origin(
            raw if raw is not None else self.raw(advertised=PAIR, warm=()),
            models,
            'req-1',
            self.NOW,
            False,
            earlier,
        )

    def test_a_pick_made_while_the_one_before_has_not_loaded_keeps_its_way_back(self):
        other = [GPT, QWEN]
        self.assertEqual(  # another pair, the first one advertised and loading
            self.carried(models=other),
            {'id': 'req-1', 'at': self.NOW, 'pick': selection_key(other), 'from': GPT},
        )
        self.assertEqual(  # the same pair confirmed again
            self.carried(),
            {'id': 'req-1', 'at': self.NOW, 'pick': PAIR_KEY, 'from': GPT},
        )
        self.assertEqual(  # one model of it warm, not all: it never was serving
            self.carried(self.raw(advertised=PAIR, warm=[GEMMA]), [GPT, QWEN])['from'], GPT
        )

    def test_nothing_is_carried_when_the_earlier_pick_is_over_or_is_the_pick(self):
        other = [GPT, QWEN]
        cases = {
            'no record': self.carried(earlier=None),
            'a record of another pair': self.carried(
                self.raw(advertised=other, warm=()), earlier=self.earlier()
            ),
            'a record six hours old': self.carried(
                earlier=self.earlier(at=self.NOW - manager.PICK_BACK_SECONDS - 1)
            ),
            'a record with nothing before it': self.carried(earlier=self.earlier(**{'from': None})),
            'the pair before is the pick': self.carried(
                self.raw(advertised=PAIR, warm=()),
                [GPT, TINY],
                self.earlier(**{'from': selection_key([GPT, TINY])}),
            ),
            'the same pair, loaded': self.carried(self.raw(advertised=PAIR, warm=PAIR)),
        }
        for name, record in cases.items():
            with self.subTest(name):
                self.assertIsNone(record)

    def test_what_served_just_now_wins_over_an_earlier_record(self):
        # The first pair did load after all (and the record is not closed yet): it is the one
        # before this pick.
        loaded = self.raw(advertised=PAIR, warm=PAIR)
        record = self.carried(loaded, [GPT, QWEN])
        self.assertEqual(record['from'], PAIR_KEY)


class SettledTests(PickBackCase):
    """manager.ManagerControl.pick_settled: the Guardian's tick closes a pick on file."""

    def settle(self, mac, selection, ready, now, pending=None, raw=None, **record):
        o = mac.app
        with o.lock:
            o.state['pickFrom'] = {
                'id': 'r1',
                'at': mac.clock.now,
                'pick': PAIR_KEY,
                'from': GPT,
                **record,
            }
            if pending:
                o.state['pending'] = pending
        try:
            o.manager.pick_settled(selection, raw or mac.raw(), ready, now)
            return self.state(mac, 'pickFrom')
        finally:
            with o.lock:
                o.state.pop('pending', None)

    def test_it_is_over_when_the_launch_settings_name_something_else_or_the_pair_loaded(self):
        mac = self.mac()
        later = mac.clock.now + 5
        self.assertIsNone(self.settle(mac, GPT, False, later))
        serving = {**mac.raw(), 'advertised_models': sorted(PAIR), 'warm_models': sorted(PAIR)}
        self.assertIsNone(self.settle(mac, PAIR_KEY, True, later, raw=serving))  # loaded, accepted
        self.assertIsNotNone(self.settle(mac, PAIR_KEY, False, later, raw=serving))  # not yet
        self.assertIsNotNone(self.settle(mac, PAIR_KEY, True, later))  # the session before it

    def test_a_pick_made_after_the_readings_is_not_closed_by_them(self):
        # The tick read the launch settings (still the model before) and then the pick came in:
        # those readings say nothing about it.
        mac = self.mac()
        at = mac.clock.now
        self.assertIsNotNone(self.settle(mac, GPT, False, at - 1))
        self.assertIsNotNone(self.settle(mac, GPT, False, at))
        self.assertIsNone(self.settle(mac, GPT, False, at + 1))

    def test_a_pick_in_flight_is_not_closed(self):
        mac = self.mac()
        pending = {'kind': 'manual-start', 'model': GEMMA, 'requestId': 'r1', 'at': mac.clock.now}
        self.assertIsNotNone(self.settle(mac, GPT, False, mac.clock.now + 5, pending))


class OwnedSetTests(PickBackCase):
    """guardian_modes.Guardian.owned_set: a pair picked again that has not loaded is not kept."""

    def test_it_waits_for_the_pair_only_while_a_pick_is_on_file_and_nothing_is_loaded(self):
        mac = self.mac()
        o = mac.app
        pick(mac, PAIR)  # records the pick and names the pair in the launch settings
        now, options = mac.clock.now, o.read_options()[1]

        def owned(when=now, warm=(), **record):
            with o.lock:
                state = copy.deepcopy(o.state)
            state['manualSet'] = {'id': 'r1', 'models': sorted(PAIR), 'at': now}
            state['pickFrom'].update(record)
            raw = {**mac.raw(), 'warm_models': list(warm)}
            with mock.patch.dict(o.state, state):
                return o.guardian.owned_set(state, raw, options, when)

        self.assertIsNone(owned())
        self.assertEqual(owned(when=None), sorted(PAIR))  # a caller without readings
        self.assertEqual(owned(warm=[GEMMA]), sorted(PAIR))  # one of them serves
        self.assertEqual(owned(pick=selection_key([GPT, QWEN])), sorted(PAIR))  # another pick's
        self.assertEqual(owned(at=now - manager.PICK_BACK_SECONDS - 1), sorted(PAIR))  # long over


class RecordTests(unittest.TestCase):
    """manager.pick_record: a record that can still be used."""

    NOW = 1_800_000_000.0

    def test_it_returns_only_a_well_formed_record_of_the_pick_that_is_not_old(self):
        good = {'id': 'r', 'at': self.NOW - 60, 'pick': PAIR_KEY, 'from': GPT}
        self.assertIs(manager.pick_record(good, self.NOW), good)
        self.assertIs(manager.pick_record(good, self.NOW, PAIR_KEY), good)
        bad = {
            'another pick': manager.pick_record(good, self.NOW, selection_key([GPT, QWEN])),
            'not a record': manager.pick_record('x', self.NOW),
            'from the future': manager.pick_record({**good, 'at': self.NOW + 5}, self.NOW),
            'no time': manager.pick_record({**good, 'at': None}, self.NOW),
            'old': manager.pick_record({**good, 'at': self.NOW - 7 * 3600}, self.NOW),
            'nothing before': manager.pick_record({**good, 'from': ''}, self.NOW),
            'itself before': manager.pick_record({**good, 'from': PAIR_KEY}, self.NOW),
            'a list before': manager.pick_record({**good, 'from': '@combo:[1]'}, self.NOW),
        }
        for name, record in bad.items():
            with self.subTest(name):
                self.assertIsNone(record)


class SetFailedTextTests(PickBackCase):
    def test_the_failure_text_promises_a_way_back_only_when_one_exists(self):
        mac = self.mac()
        o = mac.app
        request = {'id': 'r1', 'models': PAIR}
        with o.lock:
            o.state['pickFrom'] = {'id': 'r1', 'at': mac.clock.now, 'pick': PAIR_KEY, 'from': GPT}
        text = o.manual_selection.set_failed_text(request)
        self.assertIn(
            'If they can’t load, BloomGauge goes back to GPT-OSS 20B, which was serving before.',
            text,
        )
        self.assertEqual(  # another pick's record
            o.manual_selection.set_failed_text({'id': 'r2', 'models': PAIR}),
            'Darkbloom started, but none of these models became ready. BloomGauge '
            'didn’t start any other model.',
        )


if __name__ == '__main__':
    unittest.main()
