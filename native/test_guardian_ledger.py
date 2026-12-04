"""Guardian G11 (WP4): the fake Mac writes the ledger G3 reads, so the real verdict runs (test
only, private).

Why (work/reliability-research-2026-09-29/G11-SHADOW-LOOP-DESIGN.md §9, §11 WP4). The fake
Darkbloom (fake_darkbloom.py) has no earnings poll and no collector sampler, so the replays judged
Darkbloom's verdict with a stand-in (test_guardian_shadow_replay.FakeVerdict, fake_verdict.py)
instead of guardian_verdict.GuardianVerdict. FakeLedger writes what the app's own loops write on a
real Mac, from the fake coordinator's truths:

  samples        the collector's one-a-second sampler: a row every 3 s while the app runs (none
                 while macOS sleeps), so G3's awake minutes (>= 15 samples) are real
  credits        the earnings poll (every 20 s, rows visible LAG_SECONDS after they happen): one
                 row per paid job (db.paid) and one base_reward row per settled epoch the Mac was
                 base-eligible for >= 90% of (flags every 3 s, the last one eligible), settled at
                 `offset` past each 5-minute boundary, as Darkbloom pays it
  opt_credits    the same jobs with this Mac's provider id (opt_identity), so a shared account
                 (another Mac's rows, SharedAccountReplay) is told apart as G3 does
  opt_coverage   the poll's continuous coverage, its end at the last poll

attach_g3(mac) puts a real GuardianVerdict on mac.app.guardian_verdict, as the collector attaches
it (the stall ladder reads stall_signal, G11 reads latest), on this ledger, with the collector's
context read from the fake (daemon-state, the busy flag, G1's scope, power, network_health's
outage, network_evidence's windows), macOS sleeps from mac.sleeps (pmset's role), Darkbloom's own
watchdog.log in the fake's home, and provider-run.json's exit marker from the fake's exits. It is
kept fresh as the collector's loop keeps it (an analysis every REFRESH_SECONDS). Nothing here
reads the real ~/.darkbloom, runs pmset or vm_stat, or touches the network.

The tests below check that the real verdict reads this ledger as the stand-ins judged the fake:
earning, base_only after a lock-out, not_eligible after lost eligibility, offline after a crash,
asleep during a sleep, and the shared account.
"""

import collections
import copy
import math
import unittest
from types import SimpleNamespace

import guardian_verdict
from fake_darkbloom import GEMMA, user_mac

MINUTE = 60
EPOCH = guardian_verdict.EPOCH_SECONDS
SAMPLE_SECONDS = 3  # the collector's cadence in the fake (Mac.background)
POLL_SECONDS = 20  # the earnings poll
LAG_SECONDS = 30  # a credit reaches the table this long after it happened (0-50 s on the Mac)
FIRST_ID = 900_000_000  # credit ids of this ledger (other journeys write their own below this)
ACCOUNT = 'acct'  # fake_darkbloom.Mac.account


class FakeLedger:
    """The rows a real Mac's collector and earnings poll write (module docstring)."""

    def __init__(self, mac, offset=guardian_verdict.DEFAULT_OFFSET_SECONDS):
        self.mac = mac
        self.offset = offset
        now = mac.clock.now
        self.flags = collections.deque(maxlen=EPOCH // SAMPLE_SECONDS * 4)  # (at, eligible)
        self.judged = guardian_verdict.last_settlement(now, offset)
        self.base = []  # settled epochs paid, waiting to become visible
        self.written_jobs = now  # db.paid rows after this are not written yet
        self.last_sample = None
        self.polled = -math.inf
        self.coverage_start = now
        self.next_id = FIRST_ID
        self.rows = collections.Counter()  # what was written, for the tests
        if mac.darkbloom.base_eligible(now):  # the Mac earned before the ledger was attached
            self.base.append(guardian_verdict.last_settlement(now - LAG_SECONDS, offset))
        self.poll(now)

    def set_offset(self, offset):
        """A journey's settlement phase (EligibilityLossNightReplay's 90 s)."""
        now = self.mac.clock.now
        self.offset = offset
        self.judged = guardian_verdict.last_settlement(now, offset)

    # -- the collector's sampler -----------------------------------------------------------------

    def tick(self, now):
        """Every collect of the fake (3 s, or the sim's 5 s provider steps): samples, the
        coordinator's eligibility, settled epochs, and the poll when due."""
        h = self.mac.history
        last = self.last_sample
        if last is not None and 0 < now - last <= 4 * SAMPLE_SECONDS:
            times = range(int(last) + SAMPLE_SECONDS, int(now) + 1, SAMPLE_SECONDS)
        else:  # the first reading, or the first after a gap (asleep: nothing ran)
            times = [int(now)]
        times = [t for t in times if last is None or t > last]
        if times:
            with h.lock:
                h.db.executemany(
                    'INSERT OR IGNORE INTO samples(at,tokens,cpu,gpu,memory,cpu_temp,gpu_temp) '
                    'VALUES(?,NULL,NULL,NULL,NULL,NULL,NULL)',
                    [(t,) for t in times],
                )
            self.last_sample = times[-1]
            self.rows['samples'] += len(times)
        self.flags.append((now, bool(self.mac.darkbloom.base_eligible(now))))
        settle = guardian_verdict.last_settlement(now, self.offset)
        while self.judged + EPOCH <= settle:
            self.judged += EPOCH
            flags = [ok for at, ok in self.flags if self.judged - EPOCH < at <= self.judged]
            if len(flags) >= 3 and sum(flags) >= 0.9 * len(flags) and flags[-1]:
                self.base.append(self.judged)
        if now - self.polled >= POLL_SECONDS:
            self.poll(now)

    # -- the earnings poll -------------------------------------------------------------------------

    def provider(self, device):
        h = self.mac.history
        try:
            with h.lock:
                row = h.db.execute(
                    'SELECT provider FROM opt_identity WHERE device=? LIMIT 1', (device,)
                ).fetchone()
        except Exception:  # the optimizer's tables aren't there yet
            return None
        return row[0] if row else None

    def poll(self, now):
        self.polled = now
        mac, db, h = self.mac, self.mac.darkbloom, self.mac.history
        visible = now - LAG_SECONDS
        raw = mac.raw() if mac.app else {}
        model = (raw.get('advertised_models') or [raw.get('current_model') or GEMMA])[0]
        o = mac.app
        device = ((o.live or {}).get('device') or (o.state or {}).get('device') or '') if o else ''
        provider = self.provider(device) if device else None
        jobs = [t for t in db.paid[-5000:] if self.written_jobs < t <= visible]
        base = [t for t in self.base if t <= visible]
        self.base = [t for t in self.base if t > visible]
        credits, mine = [], []
        for at in jobs:
            self.next_id += 1
            credits.append((ACCOUNT, self.next_id, at, model, 40, 120))
            if provider:
                mine.append((ACCOUNT, self.next_id, provider, at, model, 40, 120))
        for at in base:
            self.next_id += 1
            credits.append((ACCOUNT, self.next_id, at, 'base_reward', 1852, 0))
        if jobs:
            self.written_jobs = jobs[-1]
        with h.lock:
            if credits:
                h.db.executemany('INSERT OR REPLACE INTO credits VALUES(?,?,?,?,?,?)', credits)
            if mine:
                try:
                    h.db.executemany(
                        'INSERT OR REPLACE INTO opt_credits VALUES(?,?,?,?,?,?,?)', mine
                    )
                except Exception:  # no optimizer store yet
                    pass
            try:
                h.db.execute(
                    'INSERT OR REPLACE INTO opt_coverage VALUES(?,?,?)',
                    (ACCOUNT, self.coverage_start, now),
                )
            except Exception:
                h.cache('credit-coverage:' + ACCOUNT, {'start': self.coverage_start, 'end': now})
            h.db.commit()
        self.rows['jobs'] += len(jobs)
        self.rows['base'] += len(base)


# ---- the real verdict on the ledger -------------------------------------------------------------


def marker(mac):
    """provider-run.json as Darkbloom writes it when its process exits: an update's exit, a
    lifecycle command (`darkbloom stop`, BloomGauge's restart), or a crash."""
    db = mac.darkbloom
    if db.proc is not None or not db.exits:
        return None
    at, reason = db.exits[-1]
    reason = str(reason)
    if reason.startswith('update'):
        return {'state': 'clean', 'exit_cause': 'update', 'exited_at': at}
    if reason in ('stopped', 'restart', 'stopped for a start', 'stop --force'):
        return {'state': 'clean', 'exit_cause': 'lifecycle_command', 'exited_at': at}
    if reason == 'crashed':
        return {'state': 'crashed', 'exit_cause': 'crash', 'exited_at': at}
    return None


def context(mac, now):
    """guardian_verdict.collector_context for the fake Mac (no vm_stat: memory pressure is
    unknown, as on a Mac whose reading failed)."""
    o, db = mac.app, mac.darkbloom
    with o.lock:
        settings = copy.deepcopy(o.state) if isinstance(o.state, dict) else {}
        warmup = o.warmup if isinstance(getattr(o, 'warmup', None), dict) else {}
        worker = getattr(o, 'worker', None)
        device = (o.live or {}).get('device') or settings.get('device') or ''
        busy = bool(
            settings.get('pending')
            or settings.get('requestedModel')
            or warmup.get('status') == 'warming'
            or (worker is not None and worker.is_alive())
        )
    out = {
        'account': mac.account,
        'device': device,
        'raw': mac.raw(),
        'busy': busy,
        'scope': guardian_verdict.guardian_scope(settings),
        'hardware': {
            'thermal': mac.thermal,
            'powerSource': 'Battery Power' if db.battery else 'AC Power',
        },
    }
    disabled = guardian_verdict.agent_disabled()
    if disabled is not None:
        out['disabled'] = disabled
    health = getattr(o, 'network_health', None)
    if health is not None:
        out['outage'] = health.outage(now)
    evidence = getattr(o, 'network_evidence', None)
    if evidence is not None and callable(getattr(evidence, 'own_windows', None)):
        out['peers'] = evidence.own_windows(now)
    return out


class RealVerdict(guardian_verdict.GuardianVerdict):
    """The real GuardianVerdict on a FakeLedger. `log` keeps every analysis (for timelines and
    fake_verdict's EligibilityLossNight checks); hold(seconds) serves the latest analysis for that
    long, as G3's loop running late (fake_verdict.ReplayVerdict.hold)."""

    def __init__(self, mac, ledger):
        super().__init__(
            mac.history,
            mac.home,
            context=lambda now: context(mac, now),
            sleeps=lambda now, needed=True: (0, [(s, e, 'Sleep') for s, e in mac.sleeps]),
            marker=lambda: marker(mac),
            clock=mac.clock.time,
        )
        self.mac, self.fake_ledger = mac, ledger
        self.held_until = None
        self.log = []  # (at, code, missedEpochs, link)
        self.fake = SimpleNamespace(peers=None)  # fake_verdict's API; the real one reads windows

    def fresh(self, now):
        if self.held_until is not None and now < self.held_until:
            return True
        return super().fresh(now)

    def analyze(self, now, ctx):
        self.held_until = None
        result = super().analyze(now, ctx)
        v = result['verdict']
        self.log.append((now, v['code'], v.get('missedEpochs') or 0, v.get('link')))
        return result

    def hold(self, seconds):
        now = self.mac.clock.now
        self.result = None
        self.health(now)
        self.held_until = now + seconds
        return self.result['verdict']


def attach_g3(mac, offset=guardian_verdict.DEFAULT_OFFSET_SECONDS):
    """A FakeLedger and the real GuardianVerdict on it (module docstring). Call after
    mac.launch(); returns the verdict (the FakeLedger at .fake_ledger)."""
    ledger = FakeLedger(mac, offset)
    verdict = RealVerdict(mac, ledger)
    mac.app.guardian_verdict = verdict
    collect = mac.collect
    background = mac.background

    def collected(now):
        collect(now)
        if mac.app is not None and not mac.app.stop.is_set():
            ledger.tick(now)

    def keep_fresh():
        background()
        app = mac.app
        if app is None or app.stop.is_set() or app.guardian_verdict is not verdict:
            return
        now = mac.clock.now
        if not verdict.fresh(now):
            verdict.health(now)

    mac.collect = collected
    mac.background = keep_fresh
    verdict.health(mac.clock.now)
    return verdict


# ---- tests --------------------------------------------------------------------------------------


class RealVerdictOnTheLedgerTests(unittest.TestCase):
    """The real G3 reads the fake's ledger as the stand-ins judged the fake coordinator."""

    def mac(self, **spec):
        spec = {'models': [GEMMA], 'preload': [GEMMA], 'traffic_seconds': 10, **spec}
        mac = user_mac(**spec)
        self.addCleanup(mac.stop)
        mac.launch()
        mac.run(120)
        self.verdict = attach_g3(mac)
        return mac

    def code(self, mac):
        return self.verdict.current(mac.clock.now)

    def test_steady_work_is_earning_with_base_rows_and_samples(self):
        mac = self.mac()
        mac.run(30 * MINUTE)
        v = self.code(mac)
        self.assertEqual(v['code'], 'earning', v)
        rows = self.verdict.fake_ledger.rows
        self.assertGreater(rows['jobs'], 50)
        self.assertGreaterEqual(rows['base'], 5)
        self.assertGreaterEqual(rows['samples'], 30 * 19)
        health = self.verdict.health(mac.clock.now)
        self.assertEqual(health['settlementOffsetSec'], guardian_verdict.DEFAULT_OFFSET_SECONDS)
        self.assertEqual(health['ledger']['eligibility'], 'base')

    def test_a_lock_out_is_base_only(self):
        mac = self.mac()
        mac.run(20 * MINUTE)
        mac.darkbloom.lock_out()
        mac.run(25 * MINUTE)
        v = self.code(mac)
        self.assertEqual(v['code'], 'base_only', v)
        self.assertGreaterEqual(v['minutes'], guardian_verdict.BASE_ONLY_MINUTES)

    def test_lost_eligibility_is_not_eligible(self):
        mac = self.mac()
        mac.run(20 * MINUTE)
        db = mac.darkbloom
        mac.app.stall.tick = lambda *args, **kwargs: False  # no repair resets G3's count here
        db.traffic_seconds = None
        db.base_eligible = lambda now: False
        mac.run(30 * MINUTE)
        v = self.code(mac)
        self.assertEqual(v['code'], 'not_eligible', v)
        self.assertGreaterEqual(v['missedEpochs'], guardian_verdict.MISSED_EPOCHS)

    def test_a_crash_is_offline_and_a_sleep_is_asleep(self):
        mac = self.mac()
        mac.run(20 * MINUTE)
        mac.darkbloom.crash()
        mac.run(3 * MINUTE)
        v = self.code(mac)
        self.assertEqual((v['code'], v['link']), ('offline', 'provider_offline'), v)
        mac.darkbloom.relaunch()
        mac.run(20 * MINUTE)
        mac.system_sleep(2 * 3600)
        v = self.verdict.analyze(mac.clock.now, context(mac, mac.clock.now))['verdict']
        self.assertEqual(v['code'], 'asleep', v)

    def test_another_mac_on_the_account_turns_off_base_only(self):
        import test_guardian_replay as replay

        mac = self.mac()
        replay.SharedAccountReplay.other_mac(None, mac, hours=2)
        self.verdict.ledger.built_at = None  # G3's next refresh is a full read
        mac.run(20 * MINUTE)
        mac.darkbloom.lock_out()
        mac.run(25 * MINUTE)
        v = self.code(mac)
        self.assertTrue(self.verdict.health(mac.clock.now)['ledger']['accountShared'])
        self.assertNotEqual(v['code'], 'base_only', v)
        self.assertIn('account_shared', v['reasons'], v)


if __name__ == '__main__':
    unittest.main()
