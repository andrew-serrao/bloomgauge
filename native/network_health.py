"""'It's not you': notice when Darkbloom itself stops giving Macs work.

Fed from the app's existing public fetches (Network.listeners and
Network.error_listeners); nothing is polled for this:

- /v1/models/capacity, every 30 s: warm providers per model, and their total;
- /v1/stats, every 60 s: providers online or serving, network-wide and per hardware
  cell, and the network's request counter (requests a minute: shown, never a trigger);
- HTTP 5xx replies from Darkbloom's API.

Each count is compared with its own median over the previous 2 hours. A problem starts
when a count falls far below that and stays there (the rules below), and ends when it
is back to RECOVER of the level before for RECOVER_SECONDS. Readings taken during a
problem never become the baseline for the next one.

Evidence behind the numbers (Andrew's history, read-only: opt_network = every capacity
reading Sep 6 20:00 - Sep 28 08:40 CDT, ~52,700 readings; `network` = per-minute requests;
and the gap-2 /v1/stats poll Sep 26 21:41 - Sep 28 08:34, 10-minute spacing):
- Total warm providers are steady: a 5-minute median is within 0.974-1.03 of its 2-hour
  median 91% of the time, day and night (nightly demand dips move requests, not warm
  Macs). The Sep 26 01:11-09:58 drained night (this Mac's own problem) never went below
  0.98.
- Coordinator restarts collapse it to 0.02-0.25 of the baseline, below half for 30 s to
  3 min (Sep 7 01:43 and 18:54, Sep 8 19:32, Sep 14 23:03, Sep 20 15:56, Sep 23 16:22,
  Sep 27 23:37), while per-minute requests fell to 0.4-2% of normal in five of the seven
  (14% and 36% in the others), usually right after the API stopped answering (/v1/stats
  returned HTTP 503 at Sep 27 23:34). Warm Macs then come back over 5-45 minutes.
- Partial drops to 0.65-0.75 for 20-45 min happen too, with requests steady. This Mac got
  0.0-0.3 jobs a minute through three of them (Sep 11 00:56, Sep 17 12:59, Sep 22 18:56)
  against 2.4-12.5 in the hour before; in others it kept working.
- Replaying every stored reading through these rules flags 14 incidents in three weeks,
  all network-wide (5 coordinator restarts, 9 partial drops); no nightly dip on its own.
- Request throughput is not a trigger: its 5-minute mean fell below 0.2 of its 2-hour
  median in 0.1% of windows with warm counts steady (a big client stopping, e.g. Sep 9
  12:42 12,000 -> 2,400 a minute).
- The Sep 25 09:48-09:55 App Attest drop is not visible network-wide (warm -2%, requests
  up): it hit some Macs' trust (this one's until 11:13), which item 1 (peer stalls) and
  the trust reason cover.
Provider ids are never kept: stats are reduced to counts on arrival. To tell a coordinator
restart (below), the last snapshot's ids are held in memory only as Python's per-process salted
hashes, replaced by the next snapshot's and never written anywhere. Incidents
(aggregates only) are written to network_incidents and kept 90 days (retention.py).

Coordinator restarts (B30, BK Guardian Oct 2; WILT-CROSSCHECK.md sections 1 and 4): Darkbloom
gives a Mac a new id in /v1/stats on every reconnect (all 1,176 ids were new 90 s after the Sep
28 restart), so fewer than RESTART_CARRY of one snapshot's ids in the next (or an empty
snapshot) means its coordinator restarted. An update wave churns ids over ~35 minutes, never in
one step. Only the moments are kept, in memory (restart_spans), and B30's fleet_drop leaves the
readings from the snapshot before the restart to RESTART_SETTLE_SECONDS after it out of its
half-hour-before-the-update baseline. Before this, 0.9.3 and 0.9.11 counted as update waves
because of restarts 19 and 42 minutes after them.
"""

import logging, random, sqlite3, statistics, threading, time
from collections import deque
from history import epoch
from model_combinations import members
from network_evidence import LIVE, cell_of, number
import stall_recovery

log = logging.getLogger('bloom.network_health')

BASELINE_SECONDS = 2 * 3600
# Too little data until a count has 20 readings spanning 30 minutes (outage() is None).
BASELINE_MIN_SECONDS = 1800
BASELINE_MIN_READINGS = 20
GAP_SECONDS = 150  # readings further apart (sleep, a missed fetch) break a low run
STALE_SECONDS = 600  # an incident with no fresh evidence is not reported as current
MAX_SECONDS = 6 * 3600  # then the lower level is the new normal
# Recovery: back to 0.85 of the level before for 2 minutes. The partial drops above sat
# at 0.65-0.75 until they ended; normal 5-minute medians are >= 0.974 of it 95% of the time.
RECOVER = 0.85
RECOVER_SECONDS = 120
RECOVER_READINGS = 3
WRITE_SECONDS = 60
# Rules: (at most this share of the baseline, on at least this many readings in a row,
# spanning at least this many seconds). Warm providers in total (capacity, every 30 s):
# a collapse to half on two readings (only coordinator restarts went below 0.5; a single
# low reading is a blip), or a drop to 0.8 held for 5 minutes (the partial drops).
WARM_RULES = ((0.5, 2, 25), (0.8, 5, 300))
MIN_NETWORK_WARM = 100
# Online + serving providers (/v1/stats, every 60 s). Steady: the lowest reading in the
# poll was 0.978 of its 2-hour median, even across two coordinator restarts (providers
# reconnect within seconds), so a 25% drop for 2 minutes means Macs were dropped or
# marked untrusted.
LIVE_RULES = ((0.75, 3, 120),)
MIN_NETWORK_LIVE = 100
# One model's warm providers. Models with demand never went below 0.51 of their median in
# three weeks outside network-wide problems; a model without demand swings freely
# (qwen3-vl-30b: 4-55 warm, no requests), so a model needs active requests to count.
MODEL_RULES = ((0.35, 10, 300),)
MIN_MODEL_WARM = 20
MIN_MODEL_ACTIVE = 1.0
# One hardware cell's online providers ('M5 Pro|48'). Cells with >= 20 never went below
# 0.85 in the poll (>= 40: 0.93).
CELL_RULES = ((0.6, 3, 120),)
MIN_CELL_LIVE = 20
# Darkbloom's API down: two HTTP 5xx replies in a row from /v1/models/capacity at least
# 25 s apart, with another public endpoint also answering 5xx. A dropped connection
# (this Mac's own network) is not Darkbloom's reply and never counts.
API_FAILURES = 2
API_SECONDS = 25
API_CORROBORATE_SECONDS = 180
API_OTHER = ('stats', 'totals', 'series', 'pricing')
SCOPES = ('network', 'cell', 'model')
# Coordinator restarts: fewer than this share of the previous /v1/stats snapshot's provider ids
# in the next (or an empty one), between snapshots at most RESTART_GAP_SECONDS apart (a sleep's
# gap churns ids too) and from at least RESTART_MIN_IDS providers. The readings until
# RESTART_SETTLE_SECONDS after it stay out of B30's baseline: restarts since Sep 23 recovered to
# 90% in 0.5-14 minutes. Moments are kept RESTART_KEEP_SECONDS (B30's 2 h and its half hour).
RESTART_CARRY = 0.5
RESTART_GAP_SECONDS = 180
RESTART_MIN_IDS = 100
RESTART_SETTLE_SECONDS = 15 * 60
RESTART_KEEP_SECONDS = 3 * 3600
# After a problem ends, the stall ladder counts this Mac's silence from its end: the silence
# during it was the network's. Otherwise every Mac that went quiet in it has minutes of
# silence the moment it clears and the whole fleet probes and restarts at once (a restart
# storm on a coordinator just back). Each install adds its own random 0-5 minutes on top, so
# the Macs still quiet after it do not all act in the same minute either. Ended problems are
# remembered for an hour (the longest wait is 20 + 5 minutes).
AFTER_JITTER_SECONDS = 300
ENDED_SECONDS = 3600
ENDED_KEEP = 32
# "Similar Macs lost work too" after a Darkbloom self-update: the public capacity feed's
# routable Macs (opt_network) fell by FLEET_DROP. One value for B30 (the stall ladder holds its
# restart, fleet_drop below) and G9's othersAffected (guardian_report). Measured on Andrew's
# opt_network, Sep 9-30 (work/b30-2026-09-30/THRESHOLD.md): the sustained 15-minute drop
# against the same hour on the 3 days before has a 95th percentile of 5.7% (all models) and
# 6.3-9.2% (gemma, gpt-oss, qwen3.6, qwen3.5-35b, Qwen3.5-9B) on normal days; G9's before/after
# comparison 1.3-5.5%. 10% is the lowest round value above both. The Sep 30 0.9.12 wave: gpt-oss
# 15-35% (500 -> ~380), all models 8-12%, gemma only 6-10% (inside its own noise).
FLEET_DROP = 0.10
# Sudden drop (58; BK Strategy Lab, Oct 8, strategylab/drop_rule.py): per minute, each model's
# mean active requests and warm Macs over that minute's capacity readings, summed over models,
# against the medians of the 30 minutes before (at least 15 minutes with a reading). A minute
# is low when active is at most 1 - DROP_ACTIVE of its median and warm at most 1 - DROP_WARM of
# its; two low minutes at least DROP_SEP_SECONDS apart within DROP_WINDOW_SECONDS open the
# network problem. It ends when active and warm are both above DROP_CLEAR of the medians frozen
# at the first low minute. Replayed on Andrew's opt_network (29.7 days, Sep 9 - Oct 8): 5
# episodes (~1.2/week), 4 of them within ~70 min of a Darkbloom release (0.9.1, 0.9.7, 0.9.11,
# 0.9.18) with this Mac's paid jobs dipping too; the warm rules above caught only Oct 6. At
# -50%/-20% it found Oct 6 alone.
DROP_ACTIVE = 0.40
DROP_WARM = 0.15
DROP_SEP_SECONDS = 120
DROP_WINDOW_SECONDS = 600
DROP_CLEAR = 0.8
DROP_PRIOR_SECONDS = 30 * 60
DROP_PRIOR_MINUTES = 15
# Right after a Darkbloom version change (work/b30-2026-09-30/PROPOSAL-B30-SIGNAL.md, BK Main
# Oct 1, BK Strategy Lab's check of 14 real updates Sep 6 - Oct 1): for FLEET_SINCE_SECONDS
# after it, the baseline is the median routable in the FLEET_BEFORE_SECONDS before the change
# instead of the same hour on the days before (their day-to-day drift hid Sep 30's wave on
# gemma), and the drop is the larger of this model's and all models' (the wave showed in all
# models when gemma barely moved). Past 2 h that baseline drifts with the time of day (~30% of
# ordinary moments would hold at 6 h), so after it, and without enough readings before the
# change, fleet_drop judges as before. FLEET_READING is how the 15 minutes are read then:
# 'median' (a majority of the minutes with a reading at or past FLEET_DROP: 8 of 15, 7 of 12),
# 'any', 'every', or a number of minutes. On the 14 updates: median held after 4 of them
# (Sep 30's 0.9.12 at ~01:33, 80 min after it was promoted at 00:13) and in 13% of ordinary
# moments; any minute after 9 (62%); every minute after 3 (3%), missing Sep 30.
FLEET_SINCE_SECONDS = 2 * 3600
FLEET_BEFORE_SECONDS = 30 * 60
FLEET_BEFORE_READINGS = 30  # readings needed in that half hour (one every 30 s)
FLEET_READING = 'median'
FLEET_SUSTAIN_SECONDS = 15 * 60  # every minute of the last 15 at or past FLEET_DROP
FLEET_DAYS = 3  # the baseline: the same hour on each of the 3 days before ...
FLEET_HALF_SECONDS = 30 * 60  # ... +-30 min, pooled
FLEET_DAY_READINGS = 30  # a baseline day needs this many readings (one every 30 s)
FLEET_MIN_DAYS = 2
FLEET_MIN_MINUTES = 12  # of the last 15 with a reading
FLEET_FRESH_SECONDS = 180  # the newest reading this old at most, else the feed is stale
# A model with fewer routable Macs than this in its baseline is judged by all models together:
# nemotron (~100) and Qwen3.8 (~66) swing 14-21% at the 95th percentile.
FLEET_MIN_MACS = 150
# The Overview banner (view(), lib/network-health.ts), 1.60. The stall ladder and reports use
# outage() as before; only what is shown changes. A problem shows once it has lasted
# BANNER_MIN_SECONDS (a coordinator restart's 30 s - 3 min collapse alone stays in the log),
# never once it is older than BANNER_MAX_SECONDS (every signal expires at MAX_SECONDS, so an
# older one is a bookkeeping fault, as in 1.58's stuck banner: hidden and logged), and once over
# it shows as recovered for RECOVERED_SECONDS.
BANNER_MIN_SECONDS = 5 * 60
BANNER_MAX_SECONDS = MAX_SECONDS + 15 * 60
RECOVERED_SECONDS = 15 * 60


def http_code(error):
    """'HTTP 503' (network.py) -> 503; anything else (a dropped connection) -> None."""
    if isinstance(error, int) and not isinstance(error, bool):
        return error
    if isinstance(error, str) and error.startswith('HTTP '):
        try:
            return int(error[5:])
        except ValueError:
            return None
    return None


def clock_time(at):
    return time.strftime('%H:%M', time.localtime(at))


def count(value):
    return '{:,}'.format(int(round(value)))


class Watch:
    """One count against its own 2-hour median: a low run, then an incident, then recovery."""

    def __init__(self, rules, minimum):
        self.rules, self.minimum = rules, minimum
        self.loosest = max(r[0] for r in rules)
        self.readings = deque()  # [at, value, excluded from baselines]
        self.run = []  # consecutive low readings: (at, value, ratio)
        self.active = None
        self.bad_at = None  # the last reading that showed the problem
        self.base = None  # baseline at the last reading
        self.ended = None  # how the last incident ended: 'recovered', 'expired' or 'stale'

    def baseline(self, t):
        values, first = [], None
        for at, value, excluded in self.readings:
            if t - BASELINE_SECONDS <= at < t and not excluded:
                values.append(value)
                first = at if first is None else first
        if len(values) < BASELINE_MIN_READINGS or t - first < BASELINE_MIN_SECONDS:
            return None
        return statistics.median(values)

    def add(self, t, value, allow=True):
        """Record a reading; returns 'start', 'end' or None."""
        if self.readings and t <= self.readings[-1][0]:
            return None
        previous = self.readings[-1][0] if self.readings else None
        self.base = base = self.active['before'] if self.active else self.baseline(t)
        self.readings.append([t, value, self.active is not None])
        while self.readings and self.readings[0][0] < t - BASELINE_SECONDS - GAP_SECONDS:
            self.readings.popleft()
        if self.active:
            return self._track(t, value, previous)
        if base is None or base < self.minimum:
            self.run = []
            return None
        ratio = value / base
        if ratio > self.loosest:
            self.run = []
            return None
        if self.run and t - self.run[-1][0] > GAP_SECONDS:
            self.run = []
        self.run.append((t, value, ratio))
        del self.run[:-64]
        self.bad_at = t
        if not allow:
            return None
        for limit, readings, seconds in self.rules:
            tail = []
            for r in reversed(self.run):
                if r[2] > limit:
                    break
                tail.append(r)
            if len(tail) >= readings and tail[0][0] - tail[-1][0] >= seconds:
                since = self.run[0][0]
                self.active = {
                    'since': since,
                    'before': base,
                    'worst': min(r[1] for r in self.run),
                    'value': value,
                    'at': t,
                    'recover': None,
                    'recovered': 0,
                }
                for r in self.readings:
                    if r[0] >= since:
                        r[2] = True
                self.run = []
                return 'start'
        return None

    def _track(self, t, value, previous):
        a = self.active
        a['worst'], a['value'], a['at'] = min(a['worst'], value), value, t
        if value >= RECOVER * a['before'] and not (
            previous is not None and t - previous > GAP_SECONDS
        ):
            if a['recover'] is None:
                a['recover'], a['recovered'] = t, 0
            a['recovered'] += 1
            if t - a['recover'] >= RECOVER_SECONDS and a['recovered'] >= RECOVER_READINGS:
                return self.close('recovered')
        else:
            a['recover'] = None
            if value < RECOVER * a['before']:
                self.bad_at = t
        if t - a['since'] > MAX_SECONDS:
            return self.close('expired')
        return None

    def close(self, how):
        self.active, self.run, self.ended = None, [], how
        return 'end'

    def pending(self, at):
        """A low run still building at `at`: one older than GAP_SECONDS is broken already."""
        return bool(self.run) and at - self.run[-1][0] <= GAP_SECONDS


class DropWatch:
    """The sudden-drop rule (DROP_*) on per-minute network totals. Exposes `active` ({'since',
    'before', 'worst', ...} while a drop is open) and `run` (low minutes waiting for a second)
    like Watch, for NetworkHealth._settle."""

    def __init__(self):
        self.minute = None  # the minute being collected: its start
        self.sums = {}  # model -> [active sum, warm sum, readings] in that minute
        self.minutes = deque()  # (minute start, active total, warm total), the prior half hour
        self.run = []  # low minutes not yet paired: (minute start, active median, warm median)
        self.active = None
        self.ended = None

    def add(self, at, models, allow=True):
        """One capacity reading ({model: (active, warm)}); returns 'start', 'end' or None
        when the previous minute closes."""
        minute = int(at // 60) * 60
        event = None
        if self.minute is not None and minute < self.minute:
            return None
        if self.minute is not None and minute > self.minute and self.sums:
            event = self._close(self.minute, allow)
        if minute != self.minute:
            self.minute, self.sums = minute, {}
        for model, (active, warm) in models.items():
            row = self.sums.setdefault(model, [0.0, 0.0, 0])
            row[0] += active
            row[1] += warm
            row[2] += 1
        return event

    def _close(self, t, allow):
        a = sum(r[0] / r[2] for r in self.sums.values())
        w = sum(r[1] / r[2] for r in self.sums.values())
        prior = [(x[1], x[2]) for x in self.minutes if t - DROP_PRIOR_SECONDS <= x[0] < t]
        self.minutes.append((t, a, w))
        while self.minutes and self.minutes[0][0] < t - DROP_PRIOR_SECONDS:
            self.minutes.popleft()
        if self.active:
            a0 = self.active
            a0['worst'], a0['value'], a0['at'] = min(a0['worst'], w), w, t
            if a > DROP_CLEAR * a0['activeBefore'] and w > DROP_CLEAR * a0['before']:
                self.active, self.run, self.ended = None, [], 'recovered'
                return 'end'
            if t - a0['since'] > MAX_SECONDS:
                self.active, self.run, self.ended = None, [], 'expired'
                return 'end'
            return None
        if len(prior) < DROP_PRIOR_MINUTES:
            self.run = []
            return None
        # Every minute, low or not: a low minute that found no partner within the window is
        # forgotten (kept, it held the network problem open for good: 1.59, stuck banner).
        self.run = [r for r in self.run if t - r[0] <= DROP_WINDOW_SECONDS]
        ma = statistics.median(p[0] for p in prior)
        mw = statistics.median(p[1] for p in prior)
        if not (a <= (1 - DROP_ACTIVE) * ma and w <= (1 - DROP_WARM) * mw):
            return None
        if allow and any(t - r[0] >= DROP_SEP_SECONDS for r in self.run):
            first = self.run[0]
            self.active = {
                'since': first[0],
                'before': first[2],  # warm Macs: the incident's before
                'activeBefore': first[1],
                'worst': w,
                'value': w,
                'at': t,
            }
            self.run = []
            return 'start'
        self.run.append((t, ma, mw))
        return None

    def pending(self, at):
        """A low minute at `at` that a second one could still pair with (DROP_WINDOW_SECONDS)."""
        return any(at - r[0] <= DROP_WINDOW_SECONDS + 60 for r in self.run)


class NetworkHealth:
    def __init__(self, history, context=None, clock=time.time, jitter=None):
        """context() -> (this Mac's cell, [models it offers]): which model and cell problems
        concern this Mac. Network-wide problems always do. jitter: this install's extra wait
        after a problem ends (seconds; default random in 0-AFTER_JITTER_SECONDS)."""
        self.h, self.context, self.clock = history, context, clock
        self.jitter = random.uniform(0, AFTER_JITTER_SECONDS) if jitter is None else jitter
        self.ended = deque(maxlen=ENDED_KEEP)  # problems that ended (public fields + end, how)
        self.lock = threading.RLock()
        self.warm = Watch(WARM_RULES, MIN_NETWORK_WARM)
        self.live = Watch(LIVE_RULES, MIN_NETWORK_LIVE)
        self.drop = DropWatch()
        self.models, self.demand, self.cells = {}, {}, {}
        self.requests = deque()  # (at, requests a minute)
        self.counter = None  # (snapshot time, total_requests)
        self.stats_t = None
        self.stats_ids = None  # the last /v1/stats snapshot's ids as salted hashes: memory only
        self.restarts = deque()  # (snapshot before, snapshot after) of each coordinator restart
        self.failures = {}  # endpoint -> {'first', 'last', 'count', 'code'} of HTTP 5xx
        self.api = None
        self.incidents = {}  # (scope, key) -> incident
        with history.lock:
            history.db.execute(
                'CREATE TABLE IF NOT EXISTS network_incidents(start REAL,end REAL,scope TEXT,'
                'key TEXT,before REAL,during REAL,detail TEXT)'
            )
            history.db.execute(
                'CREATE INDEX IF NOT EXISTS network_incidents_start ON network_incidents(start)'
            )
            history.db.commit()
        self._seed()

    # --- input -------------------------------------------------------------

    def _seed(self):
        """Warm counts from saved capacity readings (opt_network), so a restart needs no
        new 30-minute baseline. Seeded readings never start an incident."""
        now = self.clock()
        try:
            with self.h.lock:
                rows = self.h.db.execute(
                    'SELECT at,model,active,warm FROM opt_network WHERE at>=? AND at<=? '
                    'ORDER BY at',
                    (now - BASELINE_SECONDS, now),
                ).fetchall()
        except sqlite3.Error:
            return
        grouped = {}
        for at, model, active, warm in rows:
            grouped.setdefault(at, []).append(
                {'id': model, 'active_requests': active, 'warm_providers': warm}
            )
        with self.lock:
            for at in sorted(grouped):
                self._capacity(grouped[at], at, allow=False)
            for watch in (self.warm, *self.models.values(), self.drop):
                watch.run = []

    def on_network(self, key, data, at):
        """Network.listeners hook: every successful public fetch."""
        with self.lock:
            self.failures.pop(key, None)
            models = data.get('models') if isinstance(data, dict) else None
            if key == 'capacity' and isinstance(models, list):
                self._capacity(models, at)
            elif key == 'stats' and isinstance(data, dict):
                self._stats(data, at)
            self._api_state(at)
            self._persist(self._settle(at), at)

    def on_error(self, key, error, at):
        """Network.error_listeners hook: a failed fetch ('HTTP 503', 'Connection unavailable')."""
        code = http_code(error)
        if code is None or not 500 <= code <= 599:
            return
        with self.lock:
            f = self.failures.get(key)
            if f is None or at - f['last'] > GAP_SECONDS:
                f = self.failures[key] = {'first': at, 'last': at, 'count': 0, 'code': code}
            f['last'], f['count'], f['code'] = at, f['count'] + 1, code
            self._api_state(at)
            self._persist(self._settle(at), at)

    def _capacity(self, models, at, allow=True):
        total, seen, minute = 0, 0, {}
        blocked = not allow or ('network', None) in self.incidents
        for m in models:
            if not isinstance(m, dict) or not isinstance(m.get('id'), str):
                continue
            warm, active = number(m.get('warm_providers')), number(m.get('active_requests'))
            if warm is None or warm < 0:
                continue
            total += warm
            seen += 1
            minute[m['id']] = (active if active is not None and active >= 0 else 0.0, warm)
            demand = self.demand.setdefault(m['id'], deque())
            if active is not None and active >= 0:
                demand.append((at, active))
            while demand and demand[0][0] < at - BASELINE_SECONDS:
                demand.popleft()
            watch = self.models.setdefault(m['id'], Watch(MODEL_RULES, MIN_MODEL_WARM))
            wanted = not blocked and self._has_demand(m['id'], at)
            self._change(('model', m['id']), watch, watch.add(at, warm, wanted), at)
        if seen:
            self._change(('network', None), self.warm, self.warm.add(at, total, allow), at)
            self.drop.add(at, minute, allow)
        old = [n for n, w in self.models.items() if w.readings[-1][0] < at - BASELINE_SECONDS]
        for name in old:
            if not self.models[name].active:
                del self.models[name]
                self.demand.pop(name, None)

    def _has_demand(self, model, at):
        values = [a for t, a in self.demand.get(model, ()) if t < at]
        enough = len(values) >= BASELINE_MIN_READINGS
        return enough and statistics.median(values) >= MIN_MODEL_ACTIVE

    def _stats(self, data, at):
        providers = data.get('providers')
        if not isinstance(providers, list):
            return
        try:
            t = epoch(data['snapshot_at'])
        except (KeyError, TypeError, ValueError, AttributeError):
            t = at
        if self.stats_t is not None and t <= self.stats_t:
            return  # the server's cached snapshot
        self._restart(providers, self.stats_t, t)
        self.stats_t = t
        live, cells = 0, {}
        for p in providers:
            if isinstance(p, dict) and p.get('status') in LIVE:
                live += 1
                cell = cell_of(p.get('chip_family'), p.get('chip_tier'), p.get('memory_gb'))
                if cell:
                    cells[cell] = cells.get(cell, 0) + 1
        total = number(data.get('total_requests'))
        if total is not None:
            last_t, last = self.counter or (None, None)
            if last is not None and 30 <= t - last_t <= GAP_SECONDS * 2 and total >= last:
                self.requests.append((at, (total - last) * 60 / (t - last_t)))
            self.counter = (t, total)
            while self.requests and self.requests[0][0] < at - BASELINE_SECONDS:
                self.requests.popleft()
        self._change(('network', None), self.live, self.live.add(at, live), at)
        blocked = ('network', None) in self.incidents
        for cell in set(cells) | set(self.cells):
            watch = self.cells.setdefault(cell, Watch(CELL_RULES, MIN_CELL_LIVE))
            self._change(('cell', cell), watch, watch.add(at, cells.get(cell, 0), not blocked), at)
        for cell in [c for c, w in self.cells.items() if not w.active and not cells.get(c)]:
            if all(v == 0 for _, v, _ in self.cells[cell].readings):
                del self.cells[cell]

    def _restart(self, providers, before, t):
        """A coordinator restart between the snapshot at `before` and this one at `t`: fewer
        than RESTART_CARRY of the previous snapshot's ids carried over, or none listed now. Only
        their salted hashes (hash(), random per process) live in self.stats_ids, until the next
        snapshot replaces them."""
        ids = {
            hash(p['id']) for p in providers if isinstance(p, dict) and isinstance(p.get('id'), str)
        }
        last, self.stats_ids = self.stats_ids, ids
        if not last or len(last) < RESTART_MIN_IDS or before is None:
            return
        if not 0 < t - before <= RESTART_GAP_SECONDS:
            return
        if not ids or len(ids & last) < RESTART_CARRY * len(last):
            self.restarts.append((before, t))
        while self.restarts and self.restarts[0][1] < t - RESTART_KEEP_SECONDS:
            self.restarts.popleft()

    def restart_spans(self, now=None):
        """[(from, to)]: the readings each coordinator restart of the last
        RESTART_KEEP_SECONDS touched, from the snapshot before it to RESTART_SETTLE_SECONDS after
        it (B30's fleet_drop leaves them out of its baseline). Times only."""
        now = self.clock() if now is None else now
        with self.lock:
            return [
                (before, t + RESTART_SETTLE_SECONDS)
                for before, t in self.restarts
                if now - RESTART_KEEP_SECONDS <= t <= now + 60
            ]

    def _api_state(self, at):
        cap = self.failures.get('capacity')
        corroborated = cap and any(
            self.failures[k]['last'] >= cap['first'] - API_CORROBORATE_SECONDS
            for k in API_OTHER
            if k in self.failures
        )
        if (
            cap
            and corroborated
            and cap['count'] >= API_FAILURES
            and cap['last'] - cap['first'] >= API_SECONDS
        ):
            latest = max(f['last'] for f in self.failures.values())
            self.api = {'since': cap['first'], 'at': latest, 'code': cap['code']}
        else:
            self.api = None

    # --- incidents -----------------------------------------------------------

    @staticmethod
    def _incident(scope, key, since, at, watch):
        return {
            'scope': scope,
            'key': key,
            'since': since,
            'at': at,  # latest evidence either way
            'bad': at,  # latest evidence of the problem: the end once it is over
            'watch': watch,  # the count behind before/lowest
            'before': None,
            'lowest': None,
            'signals': set(),
            'code': None,
            'row': None,
            'written': None,
            'saved': None,  # the values last written to its row
            'closed': None,
            'how': None,  # 'recovered', 'expired' (the lower level is the new normal), 'stale'
        }

    def _change(self, ident, watch, event, at):
        """Keep a model or cell incident in step with its watch; note fresh evidence."""
        incident = self.incidents.get(ident)
        if incident is not None:
            incident['at'] = at
            if watch.bad_at == at:
                incident['bad'] = at
        if event == 'start' and ident[0] != 'network':
            incident = self.incidents[ident] = self._incident(
                ident[0], ident[1], watch.active['since'], at, watch
            )
            incident['signals'].add(ident[0])

    def _settle(self, at):
        """Open, update or close incidents; returns those whose row needs writing."""
        changes = []
        net = self.incidents.get(('network', None))
        sources = {
            'warm': self.warm.active,
            'live': self.live.active,
            'api': self.api,
            'drop': self.drop.active,
        }
        signals = {name for name, on in sources.items() if on}
        if signals:
            since = min(sources[name]['since'] for name in signals)
            if net is None:
                measure = self.live if signals == {'live'} else self.warm
                net = self._incident('network', None, since, at, measure)
                self.incidents[('network', None)] = net
            net['since'] = min(net['since'], since)
            net['signals'] |= signals
            net['at'] = at
            if self.api:
                net['bad'] = max(net['bad'], self.api['at'])
                net['code'] = self.api['code']
        elif net is not None and not any(w.pending(at) for w in (self.warm, self.live, self.drop)):
            # Every signal has recovered and no new drop is building up (a run that can no
            # longer complete doesn't count: the readings may have stopped coming).
            watches = {'warm': self.warm, 'live': self.live, 'drop': self.drop}
            expired = any(watches[s].ended == 'expired' for s in net['signals'] if s in watches)
            self._end(net, 'expired' if expired else 'recovered')
            del self.incidents[('network', None)]
        if net is not None:
            changes.append(net)
        for ident, incident in list(self.incidents.items()):
            watch = incident['watch']
            if incident['closed'] is None:
                if watch.active:
                    incident['before'] = watch.active['before']
                    incident['lowest'] = watch.active['worst']
                elif incident['before'] is None:
                    incident['before'] = watch.base
                last = watch.readings[-1] if watch.readings else None
                if last and last[0] >= incident['since']:
                    low = incident['lowest']
                    incident['lowest'] = last[1] if low is None else min(low, last[1])
            if ident[0] != 'network':
                last = watch.readings[-1][0] if watch.readings else None
                if watch.active is not None and (last is None or at - last > STALE_SECONDS):
                    # The model left the capacity list (or the cell the stats): no evidence
                    # either way any more, so stop tracking it rather than keep it open.
                    watch.close('stale')
                if watch.active is None:
                    self._end(incident, watch.ended or 'recovered')
                    del self.incidents[ident]
                changes.append(incident)
        return changes

    def _end(self, incident, how):
        incident['closed'], incident['how'] = incident['bad'], how
        self.ended.append(
            {
                'scope': incident['scope'],
                'key': incident['key'],
                'since': incident['since'],
                'end': incident['closed'],
                'how': how,
            }
        )

    def _drop(self, incident):
        if 'api' in incident['signals']:
            # With the API down (capacity missing for 1.5-4.5 min, ten times in three weeks),
            # per-minute requests fell to 0.4-20% of normal, 2% in the middle case.
            return 1.0
        before, lowest = incident['before'], incident['lowest']
        return max(0.0, 1 - lowest / before) if before and lowest is not None else 0.0

    def _detail(self, incident):
        before, during = incident['before'], incident['lowest']
        parts = []
        if 'api' in incident['signals']:
            parts.append(
                "Darkbloom's API answered HTTP %s instead of network data" % incident['code']
            )
        if before is not None and during is not None:
            label = {
                'model': 'Macs warm on ' + str(incident['key']),
                'cell': 'Online Macs of this type (' + str(incident['key']) + ')',
            }.get(
                incident['scope'],
                'Online Macs' if incident['watch'] is self.live else 'Macs ready to serve',
            )
            parts.append(
                '%s: %s before, %s at the lowest' % (label, count(before), count(during))
            )
        rates = [r for t, r in self.requests if t < incident['since']]
        now = [r for t, r in self.requests if t >= incident['since']]
        if incident['scope'] == 'network' and rates and now:
            parts.append(
                'requests: %s a minute before, %s at the lowest'
                % (count(statistics.median(rates)), count(min(now)))
            )
        return ('; '.join(parts) or 'Darkbloom network readings fell sharply') + '.'

    def _public(self, incident):
        return {
            'since': incident['since'],
            'scope': incident['scope'],
            'key': incident['key'],
            'dropPct': round(100 * self._drop(incident), 1),
            'detail': self._detail(incident),
        }

    def _persist(self, changes, at):
        """Write new, changed (at most once a minute) and closed incidents: counts, times,
        scope and model or cell name only; a row whose values did not change is not written
        again. Called with self.lock held."""
        rows = []
        for incident in changes:
            closed = incident['closed'] is not None
            if not closed and incident['written'] is not None:
                if at - incident['written'] < WRITE_SECONDS:
                    continue
            if incident['row'] is None and not closed:
                log.info(
                    'Network problem started: %s, %d%% down',
                    incident['scope'],
                    round(100 * self._drop(incident)),
                )
            elif closed:
                log.info('Network problem ended (%s): %s', incident['how'], incident['scope'])
            incident['written'] = at
            end = incident['closed'] if closed else incident['bad']
            values = (
                incident['since'],
                end,
                incident['before'],
                incident['lowest'],
                self._detail(incident),
            )
            if incident['row'] is None or values != incident['saved']:
                rows.append((incident, values))
        if not rows:
            return
        try:
            with self.h.lock:
                for incident, values in rows:
                    if incident['row'] is None:
                        incident['row'] = self.h.db.execute(
                            'INSERT INTO network_incidents'
                            '(start,end,before,during,detail,scope,key) VALUES(?,?,?,?,?,?,?)',
                            (*values, incident['scope'], incident['key']),
                        ).lastrowid
                    else:
                        self.h.db.execute(
                            'UPDATE network_incidents SET start=?,end=?,before=?,during=?,detail=? '
                            'WHERE rowid=?',
                            (*values, incident['row']),
                        )
                self.h.db.commit()
            for incident, values in rows:
                incident['saved'] = values
        except sqlite3.Error:
            log.exception('Could not save a network incident')

    # --- output ------------------------------------------------------------

    def _context(self):
        try:
            cell, models = self.context() if self.context else (None, ())
            return cell, set(models or ())
        except Exception:
            log.debug('Network health context unavailable', exc_info=True)
            return None, set()

    def _current(self, now):
        with self.lock:
            return [
                (i, self._public(i))
                for i in self.incidents.values()
                if i['closed'] is None and 0 <= now - i['at'] <= STALE_SECONDS
            ]

    def _relevant(self, model):
        """(scope, key) -> whether a problem there concerns this Mac: network-wide always,
        its own cell, and a model it offers (or, given `model`, that model only)."""
        cell, offered = self._context()
        models = (set(members(model)) or {model}) if model else offered

        def concerns(scope, key):
            return (
                scope == 'network'
                or (scope == 'cell' and key == cell)
                or (scope == 'model' and key in models)
            )

        return concerns

    def outage(self, now=None, model=None):
        """The Darkbloom problem that concerns this Mac now, or None (also while there is
        too little data): {'since': epoch s, 'scope': 'network'|'model'|'cell', 'key': model,
        cell or None, 'dropPct': share of Macs that stopped getting work (0-100),
        'detail': str}. Network-wide problems come first. `model`: a problem of one model
        counts only for that model (the stall ladder's stalled model), not every one offered."""
        now = self.clock() if now is None else now
        current = self._current(now)
        network = [p for i, p in current if i['scope'] == 'network']
        if network:
            return network[0]
        others = [p for i, p in current if i['scope'] != 'network']
        if not others:
            return None
        concerns = self._relevant(model)
        relevant = [p for p in others if concerns(p['scope'], p['key'])]
        return max(relevant, key=lambda p: p['dropPct']) if relevant else None

    def signal(self, now=None, model=None):
        """What the current outage was measured on: 'api', 'warm', 'live', 'model' or 'cell'."""
        return self._signal(self.outage(now, model))

    def ended_outage(self, now=None, model=None):
        """The latest problem concerning this Mac (as in outage()) that ended in the last
        ENDED_SECONDS, or None: {'scope', 'key', 'since', 'end', 'how'}."""
        now = self.clock() if now is None else now
        concerns = self._relevant(model)
        with self.lock:
            ended = [
                dict(e)
                for e in self.ended
                if 0 <= now - e['end'] <= ENDED_SECONDS and concerns(e['scope'], e['key'])
            ]
        return max(ended, key=lambda e: e['end']) if ended else None

    def status_of(self, scope, key, since):
        """How a problem outage() reported stands now: 'open' (maybe without fresh
        evidence), 'recovered', 'expired' (the lower level became the new normal), 'stale'
        (its model left the list: no evidence either way) or None (not known any more)."""
        with self.lock:
            # An open problem's start only ever moves earlier (a second signal joining it).
            incident = self.incidents.get((scope, key))
            if incident is not None and incident['since'] <= since:
                return 'open'
            return next(
                (
                    e['how']
                    for e in reversed(self.ended)
                    if (e['scope'], e['key']) == (scope, key) and e['since'] <= since <= e['end']
                ),
                None,
            )

    def _signal(self, outage):
        if not outage:
            return None
        if outage['scope'] != 'network':
            return outage['scope']
        with self.lock:
            incident = self.incidents.get(('network', None))
            signals = incident['signals'] if incident else set()
        return next((s for s in ('api', 'warm', 'live') if s in signals), 'warm')

    def _banner(self, outage, now, mac_working):
        """outage() for the banner, with the measured count now, or None when it is too young
        (a blip) or too old to be believed (BANNER_*)."""
        age = now - outage['since']
        if age < BANNER_MIN_SECONDS:
            return None
        with self.lock:
            incident = self.incidents.get((outage['scope'], outage['key']))
            if incident is None:
                return None
            if age > BANNER_MAX_SECONDS:
                if not incident.get('overdue'):
                    incident['overdue'] = True
                    log.warning(
                        'Network problem open %d h, past every signal limit: not shown (%s)',
                        age // 3600,
                        sorted(incident['signals']),
                    )
                return None
            watch = incident['watch']
            last = watch.readings[-1] if watch.readings else None
            fresh = last is not None and 0 <= now - last[0] <= GAP_SECONDS
            before = incident['before']
            measure = (
                outage['scope']
                if outage['scope'] != 'network'
                else 'live' if watch is self.live else 'warm'
            )
        return {
            **outage,
            'signal': self._signal(outage),
            'measure': measure,
            'before': before,
            'lowest': incident['lowest'],
            'current': last[1] if fresh and before else None,
            'macWorking': mac_working,
        }

    def _recovered(self, now):
        """The problem concerning this Mac that recovered in the last RECOVERED_SECONDS after
        lasting long enough to be shown, or None: {'scope', 'key', 'since', 'end'}."""
        ended = self.ended_outage(now)
        if (
            not ended
            or ended['how'] != 'recovered'
            or now - ended['end'] > RECOVERED_SECONDS
            or ended['end'] - ended['since'] < BANNER_MIN_SECONDS
        ):
            return None
        return {k: ended[k] for k in ('scope', 'key', 'since', 'end')}

    def view(self, now=None, mac_working=None):
        """For the snapshot (`networkHealth`): the outage, if any, and the latest counts.
        `outage` is what the banner shows (_banner); `recovered` a problem that just ended.
        mac_working: this Mac completed requests in the last 5 minutes (traffic_pulse), or None."""
        now = self.clock() if now is None else now
        found = self.outage(now)
        outage = self._banner(found, now, mac_working) if found else None
        recovered = None if found else self._recovered(now)
        with self.lock:
            warm, live = self.warm, self.live
            rates = [r for _, r in self.requests]
            numbers = {
                'warm': warm.readings[-1][1] if warm.readings else None,
                'warmBaseline': warm.base,
                'live': live.readings[-1][1] if live.readings else None,
                'liveBaseline': live.base,
                'requestsPerMinute': rates[-1] if rates else None,
                'requestsBaseline': statistics.median(rates) if len(rates) >= 3 else None,
                'updatedAt': max(
                    (w.readings[-1][0] for w in (warm, live) if w.readings), default=None
                ),
            }
        learning = numbers['warmBaseline'] is None and numbers['liveBaseline'] is None
        return {
            'status': 'outage' if found else 'learning' if learning else 'ok',
            'outage': outage,
            'recovered': recovered,
            'network': numbers,
        }


def describe(outage, signal=None):
    """One sentence for the activity log and stall reasons (lib/network-health.ts words
    the banner the same way)."""
    at = clock_time(outage['since'])
    if signal == 'api':
        return (
            'Darkbloom network problem since %s: Darkbloom’s servers stopped answering, '
            'so Macs aren’t getting work.' % at
        )
    if outage['scope'] == 'model':
        who = 'of Macs serving %s' % outage['key']
    elif outage['scope'] == 'cell':
        name, _, memory = str(outage['key']).rpartition('|')
        who = 'of %s %s GB Macs' % (name, memory)
    else:
        who = 'of Macs'
    return 'Darkbloom network problem since %s: %d%% %s stopped getting work.' % (
        at,
        round(outage['dropPct']),
        who,
    )


def after_wait(result, ended):
    """Silence the stall ladder needs after `ended` (ended_outage) before `result`'s step, when
    that silence began before the problem ended, else None."""
    start = result.get('episodeStart')
    if not ended or not isinstance(start, (int, float)) or start >= ended['end']:
        return None
    if result['step'] == 'probe':
        required = result.get('requiredSeconds')
        if not isinstance(required, (int, float)):
            required = stall_recovery.SILENCE_SECONDS
    elif result.get('trigger') == 'peers':
        required = stall_recovery.PEER_RESTART_SILENCE_SECONDS
    elif result.get('trigger') == 'base':
        # B23 counts epochs without base reward: those during the problem say nothing.
        required = stall_recovery.BASE_OUTAGE_SECONDS
    else:
        required = stall_recovery.RESTART_SILENCE_SECONDS
    return required


def stall_wait(result, health, now):
    """Stall ladder (stall_control.py): no restart or escape while Darkbloom's network is
    down, since neither fixes it; wait with a reason naming the problem. A single model's
    problem still lets the ladder try another model, and only holds a restart for a stall on
    that model. After a problem ends, silence is counted from its end, plus this install's
    jitter (AFTER_JITTER_SECONDS), so Macs do not all probe and restart the moment it clears."""
    step = result.get('step') if isinstance(result, dict) else None
    if step not in ('probe', 'restart', 'escape') or health is None:
        return result
    model = result.get('model')
    try:
        outage = health.outage(now, model=model)
        ended = None
        if not outage and hasattr(health, 'ended_outage'):
            ended = health.ended_outage(now, model=model)
    except Exception:
        log.exception('Network health unavailable to the stall ladder')
        return result
    if outage:
        if step == 'probe' or (outage['scope'] == 'model' and step == 'escape'):
            return result
        action = 'restarting' if step == 'restart' else 'switching models'
        return {
            **result,
            'step': None,
            'networkOutage': outage,
            'reason': describe(outage, health.signal(now, model=model))
            + ' Not %s: nothing to fix on this Mac. Waiting for Darkbloom to recover.' % action,
        }
    required = after_wait(result, ended)
    if required is None:
        return result
    due = ended['end'] + required + (getattr(health, 'jitter', 0) or 0)
    if now >= due:
        return result
    action = {
        'probe': 'sending a test request',
        'restart': 'restarting',
        'escape': 'switching models',
    }[step]
    return {
        **result,
        'step': None,
        'afterOutage': ended,
        'reason': 'The Darkbloom network problem that began at %s ended at %s. Not %s yet: '
        'waiting until %s to see whether work comes back by itself.'
        % (clock_time(ended['since']), clock_time(ended['end']), action, clock_time(due)),
    }


def fleet_drop(rows, models, now, since=None, reading=None, skip=None):
    """How far the public capacity feed's routable Macs are below their usual level now (B30),
    or None when it can't tell (a stale or missing feed, too few readings on the days before).

    rows: opt_network (at, model, routable), covering the last FLEET_SUSTAIN_SECONDS, the
    FLEET_BEFORE_SECONDS before `since` and FLEET_HALF_SECONDS around this time on each of the
    FLEET_DAYS days before. models: this Mac's model(s); under FLEET_MIN_MACS routable (or not in
    the feed) all models together are judged. since: when Darkbloom's version changed, or None.
    Within FLEET_SINCE_SECONDS of it, with FLEET_BEFORE_READINGS before it, the usual level is the
    median of the FLEET_BEFORE_SECONDS before it, this model and all models are both judged and
    the worse one is returned, and the 15 minutes are read as `reading` (FLEET_READING). Else (no
    change, an older one, no readings before it) the same hour on the days before, every minute.
    Returns {'scope': 'model' or 'all', 'models', 'basis': 'update' (with 'since') or 'days',
    'baseline', 'now': the latest minute's median, 'drop': its share below the baseline,
    'sustained': the smallest drop over the last 15 minutes (every minute was down at least this
    much), 'peak': the largest, 'level': the 15 minutes as read ('reading'), 'minutes': minutes
    with a reading, 'state'}. state, against FLEET_DROP: 'down' (level), 'dipping' (the latest
    minute, not the level yet), 'easing' (an earlier minute, not the latest) or 'usual' (none).
    skip: [(from, to)] spans of coordinator restarts (NetworkHealth.restart_spans): their
    readings stay out of the half-hour-before baseline; with fewer than FLEET_BEFORE_READINGS
    left, the same hour on the days before is the baseline, as without readings before."""
    wanted = set(models or ())
    spans = [(a, b) for a, b in skip or () if number(a) is not None and number(b) is not None]
    per_at = {}  # at -> [all models, this Mac's models, this Mac's model listed]
    for at, model, routable in rows or ():
        if number(at) is None or number(routable) is None or at > now:
            continue
        slot = per_at.setdefault(at, [0.0, 0.0, False])
        slot[0] += routable
        if model in wanted:
            slot[1] += routable
            slot[2] = True
    after = since if number(since) is not None and 0 <= now - since <= FLEET_SINCE_SECONDS else None

    def usual(points):
        pooled, days = [], 0
        for middle in baseline_middles(now):
            day = [v for at, v in points if abs(at - middle) <= FLEET_HALF_SECONDS]
            if len(day) >= FLEET_DAY_READINGS:
                days += 1
                pooled += day
        return statistics.median(pooled) if days >= FLEET_MIN_DAYS else None

    def before(points):
        found = [
            v
            for at, v in points
            if after - FLEET_BEFORE_SECONDS <= at < after
            and not any(a <= at <= b for a, b in spans)
        ]
        return statistics.median(found) if len(found) >= FLEET_BEFORE_READINGS else None

    def judge(points, baseline, how):
        recent = [(at, v) for at, v in points if now - FLEET_SUSTAIN_SECONDS < at <= now]
        if not baseline or baseline <= 0 or not recent or now - recent[-1][0] > FLEET_FRESH_SECONDS:
            return None
        minutes = {}
        for at, v in recent:
            minutes.setdefault(int(at // 60), []).append(v)
        if len(minutes) < FLEET_MIN_MINUTES:
            return None
        values = [statistics.median(v) for _, v in sorted(minutes.items())]
        drops = [round(1 - v / baseline, 6) for v in values]  # 1 - 900/1000 is 10%, not 9.99..%
        level = fleet_level(drops, how)
        down = [d >= FLEET_DROP for d in drops]
        return {
            'state': 'down'
            if level >= FLEET_DROP
            else 'dipping'
            if down[-1]
            else 'easing'
            if any(down)
            else 'usual',
            'baseline': round(baseline, 1),
            'now': round(values[-1], 1),
            'drop': round(drops[-1], 3),
            'sustained': round(min(drops), 3),
            'peak': round(max(drops), 3),
            'level': round(level, 3),
            'reading': how,
            'minutes': len(drops),
        }

    ordered = sorted(per_at.items())
    mine_points = [(at, s[1]) for at, s in ordered if s[2]]
    every_points = [(at, s[0]) for at, s in ordered]
    if after is not None and before(every_points) is not None:
        how = FLEET_READING if reading is None else reading
        judged = []
        if wanted:
            base = before(mine_points)
            mine = judge(mine_points, base, how) if base and base >= FLEET_MIN_MACS else None
            if mine:
                judged.append({'scope': 'model', **mine})
        every = judge(every_points, before(every_points), how)
        if every:
            judged.append({'scope': 'all', **every})
        if judged:
            worst = max(judged, key=lambda j: (FLEET_RANK[j['state']], j['level'], j['drop']))
            return {**worst, 'models': sorted(wanted), 'basis': 'update', 'since': after}
    if wanted:
        mine = judge(mine_points, usual(mine_points), 'every')
        if mine and mine['baseline'] >= FLEET_MIN_MACS:
            return {'scope': 'model', 'models': sorted(wanted), 'basis': 'days', **mine}
    every = judge(every_points, usual(every_points), 'every')
    return {'scope': 'all', 'models': sorted(wanted), 'basis': 'days', **every} if every else None


FLEET_RANK = {'usual': 0, 'easing': 1, 'dipping': 2, 'down': 3}


def fleet_level(drops, how=None):
    """The 15 minutes' drops read as `how` (FLEET_READING): the largest drop that this many of
    them reach at least: 'median' a majority of them (the lower median: 8 of 15, 7 of 12), 'any'
    one, 'every' all, a number that many (at most all)."""
    how = FLEET_READING if how is None else how
    ranked = sorted(drops, reverse=True)
    if how == 'any':
        need = 1
    elif how == 'every':
        need = len(ranked)
    elif how == 'median':
        need = len(ranked) // 2 + 1
    else:
        need = max(1, min(int(how), len(ranked)))
    return ranked[need - 1]


def baseline_middles(now):
    """The moments fleet_drop's baseline is taken around: this local clock time on each of the
    FLEET_DAYS days before (across a daylight-saving change that is 23 or 25 hours back)."""
    lt = time.localtime(now)
    return [
        time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - k, lt.tm_hour, lt.tm_min, lt.tm_sec,
                     0, 0, -1)) + (now - int(now))  # fmt: skip
        for k in range(1, FLEET_DAYS + 1)
    ]


def fleet_now(query, models, now, since=None, skip=None):
    """fleet_drop() for `models` now, read from opt_network through query(sql, args) (rows, or
    None without the table): the last FLEET_SUSTAIN_SECONDS, the FLEET_BEFORE_SECONDS before
    Darkbloom's version change at `since` (within FLEET_SINCE_SECONDS of it) and
    FLEET_HALF_SECONDS around this time on the days before. B30 (StallControl.fleet) and Why not
    earning? (guardian_report) read it the same way. skip: coordinator-restart spans
    (NetworkHealth.restart_spans), left out of the baseline before the change."""
    spans = [(now - FLEET_SUSTAIN_SECONDS, now)] + [
        (m - FLEET_HALF_SECONDS, m + FLEET_HALF_SECONDS) for m in baseline_middles(now)
    ]
    if number(since) is not None and 0 <= now - since <= FLEET_SINCE_SECONDS:
        spans.append((since - FLEET_BEFORE_SECONDS, since))
    rows = query(
        'SELECT at,model,routable FROM opt_network WHERE '
        + ' OR '.join('(at>=? AND at<=?)' for _ in spans),
        [v for span in spans for v in span],
    )
    return fleet_drop([tuple(r) for r in rows or ()], models, now, since, skip=skip)


def restart_spans(health, now):
    """health.restart_spans(now) (a NetworkHealth, or None: no spans), never raising: B30,
    Why not earning? and G11 pass the same spans to fleet_now."""
    try:
        spans = health.restart_spans(now) if health is not None else None
    except Exception:
        log.exception('Coordinator restarts unavailable')
        return []
    return spans if isinstance(spans, list) else []


def others_affected(fleet, holding=False):
    """Did other Macs lose work too, now? One answer for B30's hold (stall_recovery) and Why not
    earning? (guardian_report's othersAffected). True: the routable Macs in `fleet` (fleet_drop,
    fleet_now) have been down FLEET_DROP for 15 minutes; while B30's notice holds (`holding`),
    also until 15 clear minutes have passed (dipping, easing). False: they haven't. None: the
    feed can't tell."""
    state = fleet.get('state') if isinstance(fleet, dict) else None
    if state not in ('down', 'dipping', 'easing', 'usual'):
        return None
    return state == 'down' or (bool(holding) and state in ('dipping', 'easing'))
