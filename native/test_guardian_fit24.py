"""A 24 GB Mac whose model can never load (Oct 3, test only, private).

BK Strategy Lab's public /v1/stats poll (Sep 30 - Oct 3): about 60 Macs with 24 GB (M4, M4 Pro,
M5, M5 Pro) online at once, about 7,500 Mac-hours, and none had a model loaded at any time; most
advertise gpt-oss-20b. Darkbloom v0.9.17's load gate (ModelLoadAdmission.requiredToLoadGb,
UnifiedMemoryCap: activation floor 3.5 GB for gpt-oss-20b, else 5.5; 1 GB of KV; ModelScanner:
weights = files x 1.2; ProviderConfig memory_reserve_gb 4): gpt-oss-20b needs 13.5 + 3.5 + 1 =
18.0 GB above the 4 GB reserve, about 22 GB free of 24, which macOS never leaves. Qwen3.5-9B
needs 6.8 + 5.5 + 1 = 13.3 GB (about 17.3 GB free).

On the fake Darkbloom (fake_darkbloom.py) with these sizes, each journey runs a 24 GB M4 for 24
hours with Keep my model loaded on, the Manager off or on, gpt-oss-20b selected and refused at
every load "Insufficient memory (14.0 GB free, need 18.0 GB)". 'mismatch' is the worse case:
BloomGauge's own memory reading shows room that Darkbloom's admission doesn't count (5 GB), so
the app's restore thinks gpt-oss fits. What must hold (guardian_budget's doesn't-fit hold):
- no restart, start or reload for gpt-oss-20b at all (before: none in the plain case, but 4
  restarts, 4 purges and 2-3 "ask in Darkbloom's Slack" notices in the mismatch case);
- exactly one notice, in plain words: it doesn't fit this Mac's memory, and a model that does
  (Qwen3.5-9B), never a Terminal command, never the network or Darkbloom's side;
- the status line says the same; Why not earning?'s fit view says too-big and offers "Try
  Qwen3.5-9B" when it's downloaded, or names it to download when it isn't;
- your own pick of Qwen3.5-9B goes ahead and earns, and nothing switches back to gpt-oss.
With the Manager on: still nothing for gpt-oss-20b; with nothing serving the Manager runs the
downloaded model that fits best (manager.choose_home, source 'fit') at once, with one start, and it
earns. Until 1.66 it gave a 30-minute notice first ("The Manager will switch to Qwen3.5-9B at …");
that went with the home model (guardian_fit.manager_switches still reads one an older build saved).
"""

import json
import math
import os
import re
import tempfile
import threading
import types
import unittest
import uuid
from unittest.mock import patch

import fake_darkbloom as F
import guardian_budget as gbud
import guardian_fit
import test_guardian_replay as R
from fake_darkbloom import GPT, user_mac
from history import History
from test_guardian_idle import idle_command

HOUR = 3600
QWEN9 = 'Qwen3.5-9B'
# Darkbloom's public catalog, Oct 3 (the rows a 24 GB Mac sees).
CATALOG = [
    {'id': 'gpt-oss-20b', 'size_gb': 12.104215835, 'total_size_bytes': 12104215835,
     'min_ram_gb': 24, 'status': 'active', 'active': True, 'required_provider_capabilities': []},
    {'id': 'Qwen3.5-9B', 'size_gb': 6.11395223, 'total_size_bytes': 6113952230,
     'min_ram_gb': 24, 'status': 'active', 'active': True, 'required_provider_capabilities': []},
    {'id': 'ternary-bonsai-2-27b', 'size_gb': 8.608670713, 'total_size_bytes': 8608670713,
     'min_ram_gb': 24, 'status': 'active', 'active': True, 'required_provider_capabilities': []},
    {'id': 'qwen3.6-35b-a3b-vl-mtp-mxfp8', 'size_gb': 21.308856601,
     'total_size_bytes': 21308856601, 'min_ram_gb': 32, 'status': 'active', 'active': True,
     'required_provider_capabilities': []},
    {'id': 'gemma-4-26b-qat-4bit', 'size_gb': 15.641239295, 'total_size_bytes': 15641239295,
     'min_ram_gb': 36, 'status': 'beta', 'active': True, 'required_provider_capabilities': []},
]  # fmt: skip
TERMINAL = re.compile(
    r'\bdarkbloom (start|stop|restart|switch|models|idle|autopilot)\b|Terminal|sudo', re.I
)
BLAME = re.compile(r'network|outage|Darkbloom’s side|Slack', re.I)


def refused(need=18.0, free=14.0, model=GPT, at=1000.0, started=900.0):
    return {
        'started_at': started,
        'written_at': at + 5,
        'advertised_models': [model],
        'warm_models': [],
        'capacity': {'total_memory_gb': 24},
        'runtime_capabilities': [],
        'last_model_load_error': {
            'model': model, 'at': at,
            'message': 'Insufficient memory (%.1f GB free, need %.1f GB)' % (free, need),
        },
    }  # fmt: skip


class Real(F.Model):
    """A fake model with Darkbloom's real sizes: the catalog's file size, and the scanner's
    estimate (files x 1.2 in GiB) as its memory."""

    def __init__(self, id, disk, min_ram, load):
        super().__init__(id, round(disk / 1073741824 * 1.2, 2), min_ram, load)
        self.disk = disk

    def catalog(self):
        row = super().catalog()
        row.update(size_gb=self.disk / 1e9, total_size_bytes=self.disk, status='active')
        return row


class FitMathTests(unittest.TestCase):
    """guardian_fit.doesnt_fit and fitting_models on Darkbloom's own numbers."""

    def test_gpt_oss_on_24_gb_never_fits_and_qwen_9b_does(self):
        info = guardian_fit.doesnt_fit(refused(), 24, 4, [], CATALOG)
        self.assertEqual(info['model'], GPT)
        self.assertEqual(info['needGB'], 18.0)
        self.assertEqual(info['ceilingGB'], 16.0)  # 24 - 4 reserve - 4 for macOS itself
        self.assertEqual([f['model'] for f in info['fits']], [QWEN9])  # bonsai: 16.1 + 2 > 16
        self.assertEqual(info['fits'][0]['needGB'], 13.3)
        self.assertFalse(info['fits'][0]['downloaded'])

    def test_a_downloaded_model_that_fits_comes_first(self):
        local = [{'id': QWEN9, 'estimated_memory_gb': 6.83}]
        info = guardian_fit.doesnt_fit(refused(), 24, 4, local, CATALOG)
        self.assertEqual(info['fits'][0], {'model': QWEN9, 'needGB': 13.3, 'downloaded': True})

    def test_a_refusal_a_quieter_mac_could_admit_is_not_a_misfit(self):
        # 32 GB: gpt-oss's 18.0 GB is under the 24 GB ceiling; a 48 GB Mac's gemma night (Sep
        # 29-30: "need 23.9") is under its 39.2 GB ceiling: purge and retry stay the fix.
        self.assertIsNone(guardian_fit.doesnt_fit(refused(), 32, 4, [], CATALOG))
        night = refused(need=23.9, free=15.5, model='gemma-4-26b-qat-4bit')
        self.assertIsNone(guardian_fit.doesnt_fit(night, 48, 4, [], CATALOG))

    def test_a_prediction_alone_is_never_a_misfit(self):
        # Bonsai on 24 GB: model_fit says it never loads (need 16.1, ceiling 16.0: 0.1 GB over),
        # but a lean Mac may load it. Without Darkbloom's own refusal nothing is said or held.
        import model_fit

        bonsai = CATALOG[2]
        self.assertTrue(model_fit.row_never_loads(bonsai, 24))
        quiet = refused(model=bonsai['id'])
        quiet['last_model_load_error'] = None
        self.assertIsNone(guardian_fit.doesnt_fit(quiet, 24, 4, [], CATALOG))
        # Its observed refusal does count (the wording names Qwen3.5-9B) ...
        near = refused(need=16.1, free=13.2, model=bonsai['id'])
        info = guardian_fit.doesnt_fit(near, 24, 4, [], CATALOG)
        self.assertEqual((info['model'], info['needGB']), (bonsai['id'], 16.1))
        self.assertEqual([f['model'] for f in info['fits']], [QWEN9])
        # ... unless this Mac holds it or has earned on it.
        self.assertIsNone(guardian_fit.doesnt_fit(dict(near, warm_models=[bonsai['id']]), 24, 4, [], CATALOG))
        self.assertIsNone(guardian_fit.doesnt_fit(near, 24, 4, [], CATALOG, earned=lambda m: True))
        self.assertIsNotNone(guardian_fit.doesnt_fit(near, 24, 4, [], CATALOG, earned=lambda m: False))

    def test_the_verdict_always_uses_darkbloom_s_default_reserve(self):
        # A raised memory_reserve_gb (8) would lower the ceiling; a lowered one (2) raise it.
        # Neither changes "never": that is the Mac's memory, not a setting.
        self.assertEqual(guardian_fit.doesnt_fit(refused(), 24, 8, [], CATALOG)['ceilingGB'], 16.0)
        self.assertEqual(guardian_fit.doesnt_fit(refused(), 24, 2, [], CATALOG)['ceilingGB'], 16.0)
        self.assertIsNone(guardian_fit.doesnt_fit(refused(need=23.0), 32, 8, [], CATALOG))

    def test_only_a_memory_refusal_of_this_session_counts(self):
        old = refused(at=800.0, started=900.0)  # before this provider started
        self.assertIsNone(guardian_fit.doesnt_fit(old, 24, 4, [], CATALOG))
        other = refused()
        other['last_model_load_error']['message'] = 'Model weights failed verification'
        self.assertIsNone(guardian_fit.doesnt_fit(other, 24, 4, [], CATALOG))
        self.assertIsNone(guardian_fit.doesnt_fit(refused(), None, 4, [], CATALOG))

    def test_capabilities_and_min_ram_are_respected(self):
        catalog = [dict(CATALOG[1], required_provider_capabilities=['apple_m5'])]
        self.assertEqual(guardian_fit.fitting_models(24, 4, [], catalog, caps=[]), [])
        found = guardian_fit.fitting_models(24, 4, [], catalog, caps=['apple_m5'])
        self.assertEqual(len(found), 1)
        self.assertEqual(guardian_fit.fitting_models(16, 4, [], CATALOG), [])  # min_ram 24

    def test_the_words_are_plain(self):
        local = [{'id': QWEN9, 'estimated_memory_gb': 6.83}]
        for info in (
            guardian_fit.doesnt_fit(refused(), 24, 4, local, CATALOG),
            guardian_fit.doesnt_fit(refused(), 24, 4, [], CATALOG),
            dict(guardian_fit.doesnt_fit(refused(), 24, 4, [], CATALOG), fits=[]),
        ):
            for short in (False, True):
                text = guardian_fit.doesnt_fit_text(info, short)
                self.assertIn('GPT-OSS 20B doesn’t fit in this Mac’s memory', text)
                self.assertIn('a 24 GB Mac can give a model at most about 16 GB', text)
                self.assertNotRegex(text, TERMINAL)
                self.assertNotRegex(text, BLAME)
                if info['fits']:
                    self.assertIn('Qwen 3.5 9B', text)  # display names (beta 57)
        downloaded = guardian_fit.doesnt_fit(refused(), 24, 4, local, CATALOG)
        self.assertIn('switch to it in Why not earning?', guardian_fit.doesnt_fit_text(downloaded))
        for info in (downloaded, guardian_fit.doesnt_fit(refused(), 24, 4, [], CATALOG)):
            pilot = guardian_fit.doesnt_fit_text(info, autopilot=True)
            self.assertIn('turn Autopilot off on the Autopilot card in Models', pilot)
            self.assertIn('Qwen 3.5 9B', pilot)
            self.assertNotIn('Why not earning?', pilot)


class BudgetHoldTests(unittest.TestCase):
    """guardian_budget: the doesn't-fit hold on its own."""

    def setUp(self):
        import test_guardian_budget as tb

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.h = History(os.path.join(tmp.name, 'history.sqlite3'))
        self.addCleanup(self.h.close)
        # A provider verified long ago, serving nothing: Darkbloom refused gpt-oss a minute ago.
        raw = tb.serving(**refused(at=tb.NOW - 60, started=tb.NOW - 3600))
        raw['written_at'] = tb.NOW - 2
        self.o = tb.FakeOptimizer(tmp.name, raw=raw)
        self.o.local = [
            {'id': GPT, 'estimated_memory_gb': 13.53},
            {'id': QWEN9, 'estimated_memory_gb': 6.83},
        ]
        self.o.catalog = CATALOG
        self.o.live = {'hardware': {'memoryTotalGB': 24}}
        self.o.config_reserve = lambda: 4
        # The Manager's legacy strategy (off): with it on and a downloaded model that fits, its own
        # notice is the one (guardian_fit.manager_switches; test_one_notice_with_the_manager_on).
        self.o.state['demandPolicy'] = {'managerStrategy': 0}
        self.now = tb.NOW
        self.b = gbud.RestartBudget(self.h, self.o, rng=lambda: 1.0)

    def notices(self):
        return [e[5] for e in self.o.store.events if e[3] == 'manager-notice']

    def test_automatic_commands_for_it_are_refused_and_told_once(self):
        for who, kind in (('manager.watchdog', gbud.RECOVERY), ('stall.restart', gbud.RECOVERY),
                          ('keep-loaded', gbud.RECOVERY), ('manager.home', gbud.VOLUNTARY)):
            d = self.b.admit(who, kind, target=GPT, now=self.now)
            self.assertFalse(d['allowed'], who)
            self.assertEqual(d['code'], 'doesnt-fit')
            self.assertIn('doesn’t fit in this Mac’s memory', d['reason'])
        self.assertEqual(self.b.check('plain', gbud.RECOVERY, now=self.now)['code'], 'doesnt-fit')
        self.assertEqual(len(self.notices()), 1)
        self.assertIn('Qwen 3.5 9B fits: switch to it', self.notices()[0])
        self.b.observe(self.now + 600)
        self.assertEqual(len(self.notices()), 1)

    def test_a_model_that_fits_your_pick_and_the_launch_agent_go_ahead(self):
        switch = self.b.check('manager.switch', gbud.VOLUNTARY, target=QWEN9, now=self.now)
        self.assertTrue(switch['allowed'])
        agent = self.b.check('launchd', gbud.RECOVERY, target=GPT, action='bootstrap', now=self.now)
        self.assertTrue(agent['allowed'])
        self.assertTrue(self.b.admit('you', gbud.MANUAL, target=GPT, now=self.now)['allowed'])
        self.assertNotIn(GPT, self.b.state['doesntFit'])  # your pick: tried again, told again

    def test_the_hold_ends_when_the_model_loads_or_after_a_week(self):
        self.b.observe(self.now)
        self.assertIn(GPT, self.b.state['doesntFit'])
        self.assertEqual(self.b.view(self.now)['doesntFit'][GPT]['needGB'], 18.0)
        self.o.raw = dict(self.o.raw, warm_models=[GPT], last_model_load_error=None)
        self.b.observe(self.now + 120)
        self.assertNotIn(GPT, self.b.state['doesntFit'])
        self.o.raw = refused(at=self.now + 200, started=self.now + 150)
        self.b.observe(self.now + 300)
        self.o.raw = dict(self.o.raw, last_model_load_error=None)
        self.b.observe(self.now + 300 + gbud.DOESNT_FIT_KEEP_SECONDS + 60)
        self.assertEqual(self.b.state['doesntFit'], {})

    def test_it_outlives_an_app_restart(self):
        self.b.observe(self.now)
        again = gbud.RestartBudget(self.h, self.o, rng=lambda: 1.0)
        self.o.raw = dict(self.o.raw, last_model_load_error=None)  # a new session, no refusal yet
        held = again.check('manager.watchdog', gbud.RECOVERY, target=GPT, now=self.now + 60)
        self.assertEqual(held['code'], 'doesnt-fit')
        again.observe(self.now + 60)
        self.assertEqual(len(self.notices()), 1)

    def local_record(self, table, model, device='mac'):
        cols = 'account TEXT,device TEXT,at INTEGER,model TEXT,seconds REAL,jobs REAL'
        self.h.db.execute('CREATE TABLE IF NOT EXISTS %s(%s)' % (table, cols))
        self.h.db.execute(
            'INSERT INTO %s(account,device,at,model,seconds,jobs) VALUES(?,?,?,?,?,?)' % table,
            ('acct', device, int(self.now) - 86400 * 20, model, 60, 1),
        )
        self.h.db.commit()

    def test_a_model_this_mac_has_held_or_served_is_never_held(self):
        for table in ('opt_residency', 'opt_minutes', 'opt_ready_minutes'):
            with self.subTest(table=table):
                self.setUp()
                self.local_record(table, GPT)
                d = self.b.admit('manager.watchdog', gbud.RECOVERY, target=GPT, now=self.now)
                self.assertNotEqual(d['code'], 'doesnt-fit')
                self.b.observe(self.now + 60)
                self.assertEqual(self.b.state['doesntFit'], {})
                self.assertEqual(self.notices(), [])

    def test_another_mac_s_earnings_on_the_account_do_not_lift_it(self):
        # Credits have no device column: another Mac's gpt-oss job on the account is not this
        # Mac's. Nor is another Mac's own record.
        self.h.db.execute(
            'INSERT INTO credits(account,id,at,model,micro_usd,output_tokens) VALUES(?,?,?,?,?,?)',
            ('acct', 1, self.now - 86400 * 20, GPT, 900, 180),
        )
        self.h.db.commit()
        self.local_record('opt_minutes', GPT, device='other-mac')
        d = self.b.admit('manager.watchdog', gbud.RECOVERY, target=GPT, now=self.now)
        self.assertEqual(d['code'], 'doesnt-fit')

    def test_starting_a_stopped_or_drained_darkbloom_is_never_held(self):
        self.b.observe(self.now)
        self.assertIn(GPT, self.b.state['doesntFit'])
        d = self.b.admit('manager.stopped', gbud.RECOVERY, target=GPT, action='start', down=True,
                         now=self.now + 30)  # fmt: skip
        self.assertNotEqual(d['code'], 'doesnt-fit')
        stopped = dict(self.o.raw, written_at=self.now - 600)  # nothing running
        d = self.b.check('manager.recovery', gbud.RECOVERY, target=GPT, raw=stopped, down=True,
                         now=self.now + 30)  # fmt: skip
        self.assertNotEqual(d['code'], 'doesnt-fit')
        drained = dict(self.o.raw, lifecycle={'outcome': 'drained', 'remaining': 0})
        d = self.b.check('optimizer.restore-drained', gbud.RECOVERY, target=GPT, raw=drained,
                         down=True, now=self.now + 30)  # fmt: skip
        self.assertNotEqual(d['code'], 'doesnt-fit')
        self.assertIsNone(self.b.doesnt_fit_reason(GPT, raw=drained, now=self.now + 30))
        # A running Darkbloom that refused it: a repair restart is still held.
        self.o.raw = dict(self.o.raw, written_at=self.now + 28)
        d = self.b.check('manager.watchdog', gbud.RECOVERY, target=GPT, down=True, now=self.now + 30)
        self.assertEqual(d['code'], 'doesnt-fit')
        self.assertIn('doesn’t fit', self.b.doesnt_fit_reason(GPT, now=self.now + 30))

    def test_a_pair_is_held_only_when_every_model_in_it_is(self):
        from model_combinations import selection_key

        self.b.observe(self.now)
        pair = selection_key([GPT, QWEN9])
        d = self.b.check('manager.pair', gbud.VOLUNTARY, target=pair, now=self.now + 30)
        self.assertNotEqual(d['code'], 'doesnt-fit')
        self.assertIsNone(self.b.doesnt_fit_reason(pair, now=self.now + 30))

    def test_an_ended_hold_does_not_come_back_from_the_same_refusal(self):
        self.b.observe(self.now)
        self.assertEqual(len(self.notices()), 1)
        later = self.now + gbud.DOESNT_FIT_KEEP_SECONDS + 61  # the same session, the same error
        self.b.observe(later)
        self.assertEqual(self.b.state['doesntFit'], {})
        self.b.observe(later + 120)
        self.assertEqual(self.b.state['doesntFit'], {})
        self.assertEqual(len(self.notices()), 1)
        # A new refusal (Darkbloom tried again) starts it again and tells you again.
        self.o.raw = dict(self.o.raw, last_model_load_error=dict(
            self.o.raw['last_model_load_error'], at=later + 200))  # fmt: skip
        self.b.observe(later + 300)
        self.assertIn(GPT, self.b.state['doesntFit'])
        self.assertEqual(len(self.notices()), 2)

    def test_your_pick_lifts_it_until_darkbloom_refuses_again(self):
        self.b.observe(self.now)
        self.assertTrue(self.b.admit('you', gbud.MANUAL, target=GPT, now=self.now + 30)['allowed'])
        self.b.observe(self.now + 120)  # the old refusal is still in daemon-state
        self.assertEqual(self.b.state['doesntFit'], {})
        self.assertEqual(len(self.notices()), 1)
        self.o.raw = dict(self.o.raw, last_model_load_error=dict(
            self.o.raw['last_model_load_error'], at=self.now + 200))  # fmt: skip
        self.b.observe(self.now + 300)
        self.assertIn(GPT, self.b.state['doesntFit'])
        self.assertEqual(len(self.notices()), 2)

    def test_under_autopilot_it_says_to_turn_autopilot_off_first(self):
        with patch.object(gbud.autopilot_core, 'blocks_models', return_value=True):
            self.b.observe(self.now)
            d = self.b.check('manager.watchdog', gbud.RECOVERY, target=GPT, now=self.now + 30)
        for text in (self.notices()[0], d['reason']):
            self.assertIn('turn Autopilot off on the Autopilot card in Models', text)
            self.assertNotIn('Why not earning?', text)
            self.assertNotRegex(text, TERMINAL)

    def test_a_loaded_model_is_never_held(self):
        self.o.raw = dict(self.o.raw, warm_models=[GPT])
        self.b.observe(self.now)
        self.assertEqual(self.b.state['doesntFit'], {})
        self.assertEqual(self.notices(), [])

    def test_one_notice_with_the_manager_on(self):
        """Beta 53 (BK Guardian, Oct 3): the Manager on with Qwen3.5-9B downloaded announces its own
        move; this notice stays quiet (untold) and the hold still refuses commands for gpt-oss."""
        import manager

        self.o.state['demandPolicy'] = {}  # the Manager's default strategy: on
        self.b.observe(self.now)
        d = self.b.check('manager.watchdog', gbud.RECOVERY, target=GPT, now=self.now + 30)
        self.assertEqual(d['code'], 'doesnt-fit')
        self.assertEqual(self.notices(), [])
        self.assertIsNone(self.b.state['doesntFit'][GPT]['toldAt'])
        # Your pin of gpt-oss or a trip: no switch, so the notice goes out.
        self.o.state['manager'] = {'home': manager.pin(GPT, self.now)}
        self.b.observe(self.now + 60)
        self.assertEqual(len(self.notices()), 1)
        self.assertIn('doesn’t fit in this Mac’s memory', self.notices()[0])

    def test_the_manager_on_without_a_fitting_download_leaves_the_notice(self):
        self.o.state['demandPolicy'] = {}
        self.o.local = [{'id': GPT, 'estimated_memory_gb': 13.53}]
        self.b.observe(self.now)
        self.assertEqual(len(self.notices()), 1)

    def test_the_manager_quiet_never_outlasts_15_minutes_without_its_own_notice(self):
        """BK Guardian's design (Oct 3): the Manager on and Qwen3.5-9B downloaded, but the Manager
        never announces a switch (say the model fails its own checks): quiet for 15 minutes after
        the refusal (NOW - 60), then this notice goes out. Never silent on a model that can't load."""
        self.o.state['demandPolicy'] = {}
        self.b.observe(self.now)
        self.b.observe(self.now + 13 * 60)
        self.assertEqual(self.notices(), [])
        self.b.observe(self.now + 14 * 60 + 1)
        self.assertEqual(len(self.notices()), 1)
        self.assertIn('doesn’t fit in this Mac’s memory', self.notices()[0])

    def test_the_manager_quiet_ends_15_minutes_after_its_own_switch_was_due(self):
        """A Manager notice saved, but no switch by its deadline: quiet until deadline + 15 min."""
        self.o.state['demandPolicy'] = {}
        until = self.now + 30 * 60
        self.o.state['manager'] = {'homeNotice': {
            'model': QWEN9, 'from': GPT, 'at': self.now, 'until': until, 'kind': 'fit'}}  # fmt: skip
        for at in (self.now, self.now + 20 * 60, until, until + 15 * 60 - 1):
            self.b.observe(at)
        self.assertEqual(self.notices(), [])
        self.b.observe(until + 15 * 60 + 1)
        self.assertEqual(len(self.notices()), 1)
        # The pick made (a 'fit' home) and still no switch: the same 15 minutes from the pick.
        self.setUp()
        self.o.state['demandPolicy'] = {}
        self.o.state['manager'] = {'home': {'model': QWEN9, 'source': 'fit', 'at': self.now}}
        self.b.observe(self.now + 15 * 60 - 1)
        self.assertEqual(self.notices(), [])
        self.b.observe(self.now + 15 * 60 + 1)
        self.assertEqual(len(self.notices()), 1)

    def test_no_notice_before_the_account_is_known(self):
        self.o.state['account'] = ''
        self.b.observe(self.now)
        self.assertEqual(self.notices(), [])
        self.o.state['account'] = 'acct'
        self.b.observe(self.now + 120)
        self.assertEqual(len(self.notices()), 1)


class Fake24GBMac(unittest.TestCase):
    """24 hours of a 24 GB M4 whose gpt-oss-20b Darkbloom refuses at every load."""

    HOURS = 24

    def setUp(self):
        models = dict(F.MODELS)
        models[GPT] = Real(GPT, 12104215835, 24, 25)
        models[QWEN9] = Real(QWEN9, 6113952230, 24, 20)
        p = patch.dict(F.MODELS, models)
        p.start()
        self.addCleanup(p.stop)

    def mac(self, manager_on, downloaded=(GPT, QWEN9), mismatch=False):
        mac = idle_command(user_mac(
            models=[GPT], preload=[GPT], memory_gb=24, chip='Apple M4', caps=(),
            downloaded=downloaded, version='0.9.17', traffic_seconds=10, purge=True,
        ))  # fmt: skip
        self.addCleanup(mac.stop)
        self.addCleanup(lambda: self.assertEqual(mac.errors, [], 'the app loops raised'))
        db = mac.darkbloom
        if mismatch:
            # macOS shows ~19 GB free that Darkbloom's admission doesn't count (file-backed pages,
            # a reading that differs): BloomGauge's own check says gpt-oss fits.
            mac.base_used_gb = 1
            db.free_gb = lambda: mac.memory_available() - 5
        mac.network.demand = {m: dict(d) for m, d in R.DEMAND.items()}
        mac.network.demand[QWEN9] = {'active': 10, 'queued': 0, 'warm': 40}
        mac.network.providers = 200
        mac.health_jitter = 60
        mac.restart_budget = True
        mac.launch()
        mac.run(120)
        o = mac.app
        o.automatic_control.action(
            {'action': 'keep-loaded', 'requestId': str(uuid.uuid4()), 'enabled': True}, 'mac'
        )
        o.keep_loaded.applier.join(10)
        self.assertTrue(o.keep_loaded.view()['enabled'])
        if manager_on:
            self.assertIsNone(mac.ui_on())
        self.start = mac.clock.now
        self.lines = set()
        for _ in range(int(self.HOURS * 12)):
            mac.run(300)
            self.lines.add(o.detail or '')
        return mac

    def fit(self, mac):
        c = types.SimpleNamespace(
            optimizer=mac.app, lock=threading.Lock(), hardware={}, network_evidence=None
        )
        advisor = guardian_fit.FitAdvisor(c)
        advisor.runner = lambda *a, **k: types.SimpleNamespace(returncode=1, stdout='')
        return advisor.view(mac.clock.now)

    def check(self, mac, downloaded=True):
        db = mac.darkbloom
        self.assertTrue(db.refusals, 'Darkbloom never refused gpt-oss (the fake changed)')
        self.assertNotIn(GPT, mac.raw().get('warm_models') or [])
        story = R.story(mac, self.start)
        acted = [(at, a) for at, a in R.restarts(mac, self.start)]
        self.assertEqual(acted, [], R.why(mac, self.start, 'restarted for a model that cannot fit'))
        self.assertEqual(R.reloads(mac, self.start), [], story)
        self.assertEqual(R.purges(mac, self.start), [], story)
        notices = [d for _, _, _, d in mac.events(('manager-notice', 'stall-hold'))]
        self.assertEqual(len(notices), 1, R.why(mac, self.start, 'not one notice: %r' % notices))
        text = notices[0]
        self.assertIn('GPT-OSS 20B doesn’t fit in this Mac’s memory', text)
        self.assertIn('Qwen 3.5 9B', text)
        self.assertNotRegex(text, TERMINAL)
        self.assertNotRegex(text, BLAME)
        held = [line for line in self.lines if 'doesn’t fit in this Mac’s memory' in line]
        self.assertTrue(held, self.lines)
        for line in self.lines:
            self.assertNotRegex(line, TERMINAL)
        view = self.fit(mac)
        self.assertEqual(view['status']['code'], 'too-big')
        self.assertEqual(view['status']['model'], GPT)
        rec = view['recommendation']
        if downloaded:
            self.assertEqual(rec['kind'], 'switch')
            self.assertEqual(rec['tryIt']['model'], QWEN9)  # Why not earning?'s Try button
        else:
            self.assertEqual([d['model'] for d in rec['download']], [QWEN9])
        return text

    def test_manager_off(self):
        self.check(self.mac(manager_on=False))

    def moved(self, mac):
        """The Manager-on journeys: with nothing serving, the Manager runs the downloaded model
        that fits best (manager.choose_home, source 'fit'): Qwen3.5-9B, with one start, at once.
        Until 1.66 it gave a 30-minute notice first ("The Manager will switch to … unless you
        keep the current model"); that notice went with the home model, so after On the only
        notice is none at all: the move is said once in the Activity log (a 'manager' event),
        and the watchdog's own "restored" line once it serves is never pushed
        (stall_control.send_pending skips a notice with a 'recovered' event)."""
        db = mac.darkbloom
        self.assertTrue(db.refusals, 'Darkbloom never refused gpt-oss (the fake changed)')
        story = R.story(mac, self.start)
        recovered = {at for at, kind, _, _ in mac.events(('recovered',))}
        # From the Manager's On (self.start): Darkbloom refused gpt-oss at launch, two minutes
        # before, while the Manager was off, so the doesn't-fit notice went out then, as today.
        notices = [d for at, _, _, d in mac.events(('manager-notice', 'stall-hold'))
                   if at >= self.start and at not in recovered]  # fmt: skip
        self.assertEqual(notices, [], R.why(mac, self.start, 'a notice after On'))
        said = [d for at, _, _, d in mac.events(('manager',)) if at >= self.start]
        self.assertIn(
            'Running Qwen 3.5 9B: it is the largest of your downloaded models that fits this Mac.',
            said,
            story,
        )
        for text in said:
            self.assertNotRegex(text, TERMINAL)
        acted = R.restarts(mac, self.start)
        self.assertEqual([a for _, a in acted], ['start'], R.why(mac, self.start, 'not one start'))
        self.assertLess(acted[0][0] - self.start, 15 * 60, story)  # no notice to wait out
        self.assertEqual([m for _, m in R.reloads(mac, self.start) if m == GPT], [], story)
        self.assertEqual(mac.raw()['warm_models'], [QWEN9], story)
        self.assertTrue(db.earning_ready(), story)
        self.assertEqual(mac.app.state['manager']['home']['model'], QWEN9)
        back = [a for at, a in db.commands if at > acted[0][0] and GPT in a]
        self.assertEqual(back, [], story)

    def test_manager_on(self):
        self.moved(self.mac(manager_on=True))

    def test_manager_off_when_bloomgauge_sees_room(self):
        self.check(self.mac(manager_on=False, mismatch=True))

    def test_manager_on_when_bloomgauge_sees_room(self):
        self.moved(self.mac(manager_on=True, mismatch=True))

    def test_manager_on_with_nothing_that_fits_downloaded(self):
        mac = self.mac(manager_on=True, downloaded=(GPT,))
        text = self.check(mac, downloaded=False)
        self.assertIn('once it’s downloaded, pick it in Model controls', text)
        # The watchdog's status line (a dark Mac's) says no model that fits is downloaded.
        self.assertTrue(any('A smaller model that fits isn’t downloaded yet.' in line for line in self.lines), self.lines)
        self.assertIsNone((mac.app.state.get('manager') or {}).get('homeNotice'))

    def test_nothing_that_fits_is_downloaded(self):
        text = self.check(self.mac(manager_on=False, downloaded=(GPT,)), downloaded=False)
        self.assertIn('once it’s downloaded, pick it in Model controls', text)

    def test_your_switch_to_the_model_that_fits_earns_and_stays(self):
        # Yours, a quarter hour after On. Since 1.66 the Manager has usually moved to Qwen3.5-9B
        # by then itself (no 30-minute notice first), so the pick may find it serving already:
        # either way it is yours, it earns, and nothing goes back to gpt-oss.
        self.HOURS = 0.25
        mac = self.mac(manager_on=True)
        self.assertIsNone(mac.ui_select(QWEN9))
        done = ('completed', 'unchanged', 'failed')
        mac.run(900, until=lambda: mac.app.state['manualResult']['status'] in done)
        self.assertIn(
            mac.app.state['manualResult']['status'], ('completed', 'unchanged'), mac.app.detail
        )
        picked = mac.clock.now
        mac.run(12 * HOUR)
        self.assertEqual(mac.raw()['warm_models'], [QWEN9])
        self.assertTrue(mac.darkbloom.earning_ready())
        back = [a for at, a in mac.darkbloom.commands if at > picked and GPT in a]
        self.assertEqual(back, [], R.story(mac, picked))


if __name__ == '__main__':
    unittest.main()
