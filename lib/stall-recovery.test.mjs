import test from 'node:test';
import assert from 'node:assert/strict';
import { stallView, validStallSnapshot } from './stall-recovery.ts';

const now = 1_790_000_000;
const stalled = (over = {}) => ({
  status: 'stalled',
  step: null,
  reason: 'Waiting to see whether work resumes after the probe.',
  model: 'gemma-4-26b',
  silenceSeconds: 420,
  requiredSeconds: 300,
  baselineJobsPerMinute: 9.4,
  demandHeld: true,
  episodeStart: now - 420,
  taken: ['probe'],
  at: now,
  fresh: true,
  ...over,
});
const event = (ago, kind, detail = '', model = 'gemma-4-26b') => ({
  at: now - ago,
  kind,
  model,
  detail,
  downtime: 0,
});

test('an active stall lists the steps taken, the nudge result and what comes next', () => {
  const view = stallView(
    stalled(),
    [
      event(120, 'stall-probe', 'Work stopped abruptly…'),
      event(90, 'stall-nudge', 'Test request through Darkbloom was served.'),
      event(9000, 'stall-hold', 'old episode'),
    ],
    now,
  );
  assert.equal(view.state, 'active');
  assert.equal(view.model, 'gemma-4-26b');
  assert.match(
    view.headline,
    /^No work for 7 min\.$/,
  );
  assert.deepEqual(
    view.steps.map((s) => s.state),
    ['done', 'upcoming', 'upcoming', 'upcoming'],
  );
  assert.equal(
    view.steps[0].note,
    'Test request through Darkbloom was served.',
  );
});

test('a step the snapshot took before its event arrived still shows as done', () => {
  const view = stallView(
    stalled({
      taken: ['probe'],
      nudge: { kind: 'local', ok: false, code: 'timeout' },
    }),
    [],
    now,
  );
  assert.equal(view.steps[0].state, 'done');
  assert.equal(view.steps[0].note, 'Failed (timeout).');
});

test('when demand fell, earlier steps read as skipped', () => {
  const view = stallView(
    stalled({ demandHeld: false, taken: ['escape'] }),
    [event(60, 'stall-escape', 'Moving on')],
    now,
  );
  assert.deepEqual(
    view.steps.map((s) => s.state),
    ['skipped', 'skipped', 'done', 'upcoming'],
  );
  // 58 copy cut: the demand note is the reason's job (Python says when demand fell).
  assert.equal(view.headline, 'No work for 7 min.');
});

test('a recent episode stays visible for a day until work comes back', () => {
  const events = [
    event(3600, 'stall-restart'),
    event(4000, 'stall-nudge', 'Test request … failed (timeout).'),
    event(4100, 'stall-probe'),
  ];
  const quiet = stallView(
    { status: 'quiet', silenceSeconds: 1800, at: now, fresh: true },
    events,
    now,
  );
  assert.equal(quiet.state, 'recent');
  assert.equal(quiet.headline, 'No steady work right now.');
  assert.deepEqual(
    quiet.steps.map((s) => s.state),
    ['done', 'done', 'upcoming', 'upcoming'],
  );
  assert.equal(quiet.since, now - 4100);
  // Work is arriving again: the episode is over and the card goes away.
  assert.equal(
    stallView(
      { status: 'ok', silenceSeconds: 20, at: now, fresh: true },
      events,
      now,
    ),
    null,
  );
  const gaveUp = stallView(
    { status: 'inactive', at: now, fresh: true },
    [...events, event(1000, 'stall-escape'), event(500, 'stall-hold')],
    now,
  );
  assert.equal(
    gaveUp.headline,
    'Stopped trying.',
  );
});

test('a model that became ready after the stall ends the card', () => {
  const stale = {
    status: 'ok',
    silenceSeconds: 0,
    at: now - 9000,
    fresh: false,
  };
  const events = [event(1100, 'stall-probe'), event(1000, 'stall-escape')];
  assert.equal(stallView(stale, events, now).state, 'recent');
  for (const later of [
    event(900, 'switched', 'gpt-oss-20b is warm and ready.', 'gpt-oss-20b'),
    event(100, 'recovered', 'Restored gemma.'),
    event(100, 'resumed', 'Saved demand plan resumed.'),
    event(
      100,
      'manager',
      'gemma-4-26b is ready again. Automatic control continues.',
    ),
  ])
    assert.equal(stallView(stale, [...events, later], now), null, later.kind);
  // Other notes after the stall do not end it.
  assert.equal(
    stallView(
      stale,
      [...events, event(100, 'manager', 'Home model is now gemma.')],
      now,
    ).state,
    'recent',
  );
});

test('under the manager the ladder holds the home model instead of trying another model', () => {
  const view = stallView(
    stalled({ taken: ['probe', 'restart'] }),
    [event(120, 'stall-probe'), event(60, 'stall-restart')],
    now,
    { manager: true },
  );
  assert.deepEqual(
    view.steps.map((s) => s.step),
    ['probe', 'restart', 'hold'],
  );
  assert.equal(view.steps[2].label, 'Hold the Manager’s model and notify you');
  assert.ok(!view.steps.some((s) => /another model/i.test(s.label)));
  const held = stallView(
    { status: 'inactive', at: now, fresh: true },
    [event(900, 'stall-probe'), event(600, 'stall-hold')],
    now,
    { manager: true },
  );
  assert.equal(
    held.headline,
    'Held the Manager’s model.',
  );
  // An escape an older (legacy) episode really took is still reported as done.
  const legacy = stallView(
    { status: 'inactive', at: now, fresh: true },
    [event(900, 'stall-probe'), event(600, 'stall-escape')],
    now,
    { manager: true },
  );
  assert.deepEqual(
    legacy.steps.map((s) => [s.step, s.state]),
    [
      ['probe', 'done'],
      ['restart', 'skipped'],
      ['escape', 'done'],
      ['hold', 'upcoming'],
    ],
  );
});

test('Keep this Mac earning keeps the model the user chose: no other model', () => {
  const view = stallView(
    stalled({ taken: ['probe', 'restart'], keepsModel: true }),
    [event(120, 'stall-probe'), event(60, 'stall-restart')],
    now,
  );
  assert.deepEqual(
    view.steps.map((s) => s.step),
    ['probe', 'restart', 'hold'],
  );
  assert.equal(view.steps[2].label, 'Keep your model and notify you');
  const kept = stallView(
    { status: 'inactive', keepsModel: true, at: now, fresh: true },
    [event(900, 'stall-probe'), event(600, 'stall-hold')],
    now,
  );
  assert.equal(kept.headline, 'Kept your model.');
  // Without it (Manual before Keep this Mac earning, the legacy strategy) nothing changes.
  const legacy = stallView(stalled({ taken: ['probe', 'restart'] }), [], now);
  assert.equal(legacy.steps[2].label, 'Try another model');
});

test('two episodes close together show only the latest one', () => {
  const events = [
    event(9000, 'stall-probe', 'first'),
    event(8000, 'stall-restart', 'first'),
    event(7000, 'stall-escape', 'first'),
    event(1200, 'stall-probe', 'second'),
    event(1150, 'stall-nudge', 'Test request through Darkbloom was served.'),
  ];
  const view = stallView(
    { status: 'quiet', silenceSeconds: 900, at: now, fresh: true },
    events,
    now,
  );
  assert.equal(view.since, now - 1200);
  assert.deepEqual(
    view.steps.map((s) => s.state),
    ['done', 'upcoming', 'upcoming', 'upcoming'],
  );
  assert.equal(
    view.steps[0].note,
    'Test request through Darkbloom was served.',
  );
});

test('trickling work after a stall ends the card; a long silence keeps it', () => {
  const events = [event(3600, 'stall-probe')];
  assert.equal(
    stallView(
      { status: 'quiet', silenceSeconds: 57, at: now, fresh: true },
      events,
      now,
    ),
    null,
  );
  assert.equal(
    stallView(
      { status: 'quiet', silenceSeconds: 1800, at: now, fresh: true },
      events,
      now,
    ).headline,
    'No steady work right now.',
  );
  assert.equal(
    stallView({ status: 'quiet', at: now, fresh: true }, events, now).headline,
    'No steady work right now.',
  );
});

test('nothing to report hides the panel', () => {
  assert.equal(
    stallView(
      { status: 'ok', at: now, fresh: true },
      [event(60, 'switching')],
      now,
    ),
    null,
  );
  assert.equal(
    stallView(
      { status: 'ok', at: now, fresh: true },
      [event(90000, 'stall-probe')],
      now,
    ),
    null,
  );
  assert.equal(stallView(undefined, undefined, now), null);
});

test('a stale or malformed snapshot is never shown as an active stall', () => {
  assert.equal(stallView(stalled({ fresh: false }), [], now), null);
  assert.equal(validStallSnapshot(stalled({ taken: 'probe' })), false);
  assert.equal(validStallSnapshot(stalled({ silenceSeconds: 'x' })), false);
  assert.equal(
    validStallSnapshot({ status: 'inactive', at: now, fresh: true }),
    true,
  );
  assert.equal(
    stallView(stalled({ at: null }), [event(60, 'stall-probe')], now).state,
    'recent',
  );
});
test('a stall episode that ended hours ago is history, not a card (Sep 27 5:44 AM seen at 6 PM)', () => {
  const now = 1_790_550_000;
  const events = [
    { at: now - 12 * 3600, kind: 'stall-escape', model: 'gemma-4-26b-qat-4bit', detail: 'Work stopped.' },
  ];
  // The live snapshot carries no status when no stall is being tracked.
  assert.equal(stallView({ at: now, fresh: true }, events, now, { manager: true }), null);
  assert.equal(stallView({ status: 'inactive', at: now, fresh: true }, events, now), null);
});

test('a stall found through Macs like this one says so in plain words', () => {
  const peers = { busy: true, peers: 7, peerReqPerHour: 486, seconds: 1200, windows: 2 };
  const reason =
    "Macs like yours are getting work; this one isn't. 7 similar Macs got a median of 486 requests an hour; none reached this one in 11 min. Sending a test request to nudge routing.";
  const view = stallView(
    stalled({ trigger: 'peers', peers, reason, step: 'probe', taken: [], baselineJobsPerMinute: 2.4 }),
    [],
    now,
  );
  assert.equal(view.headline, 'Similar Macs are earning · this one isn’t.');
  assert.equal(
    view.detail,
    '7 similar Macs got a median of 486 requests an hour; none reached this one in 11 min. Sending a test request to nudge routing.',
  );
  // 58 copy cut: a waiting reason is shown as it is (no peer figures added).
  const waiting = stallView(stalled({ trigger: 'peers', peers }), [], now);
  assert.equal(waiting.headline, 'Similar Macs are earning · this one isn’t.');
  assert.match(waiting.detail, /^Waiting to see/);
  // The wider levels (Oct 1): the reason names them, and a waiting reason says which.
  const chip =
    "Macs like yours are getting work; this one isn't. 6 M1 Ultra Macs (any memory) got a median of 420 requests an hour; none reached this one in 10 min. Sending a test request to nudge routing.";
  assert.equal(
    stallView(stalled({ trigger: 'peers', peers: { ...peers, level: 'chip' }, reason: chip }), [], now).detail,
    chip.slice(chip.indexOf('6 M1')),
  );
  assert.match(
    stallView(stalled({ trigger: 'peers', peers: { ...peers, level: 'network' } }), [], now).detail,
    /^Waiting to see/,
  );
  // The own trigger keeps its headline; malformed peer figures never hide the card.
  assert.match(stallView(stalled({ trigger: 'own', peers }), [], now).headline, /^No work for 7 min/);
  const odd = stallView(stalled({ trigger: 'peers', peers: { busy: true, peers: 'x' } }), [], now);
  assert.equal(odd.state, 'active');
  assert.match(odd.headline, /^No work for 7 min/);
  assert.equal(validStallSnapshot(stalled({ trigger: 3 })), false);
});

test('a restart that could not start fills the restart step', () => {
  const view = stallView(
    stalled({ taken: ['probe', 'unstarted'] }),
    [
      { at: now - 600, kind: 'stall-probe', detail: 'Sending a test request.' },
      { at: now - 60, kind: 'stall-unstarted', detail: 'The restart could not start for 5 minutes.' },
    ],
    now,
  );
  const restart = view.steps.find((s) => s.step === 'restart');
  assert.equal(restart.state, 'done', JSON.stringify(view.steps));
});


test('a stall over a missing base reward says so in its headline', () => {
  // B23's restart (trigger 'base'): the base reward stopped 18 min ago; the reason is its own.
  const reason =
    'Darkbloom has paid this Mac no base reward for 3 epochs in a row (since 00:00) while its model was loaded, and a test request came back “model not loaded”. Restarting Darkbloom on the same model once for a fresh session.';
  const restart = stallView(
    stalled({ trigger: 'base', step: 'restart', reason, base: { since: now - 18 * 60 }, taken: [] }),
    [],
    now,
  );
  assert.equal(restart.state, 'active');
  assert.equal(restart.headline, 'No base reward for 18 min.');
  assert.equal(restart.detail, reason);
  assert.doesNotMatch(restart.headline, /No work/);
  // While its one restart holds the ladder the ladder's trigger shows, with B23's record: a
  // night without the base reward reads in hours.
  const waiting = stallView(
    stalled({ trigger: 'own', taken: ['restart'], base: { since: now - (5 * 3600 + 46 * 60) } }),
    [],
    now,
  );
  assert.equal(waiting.headline, 'No base reward for 5 h 46 min.');
  // Without a usable start time it still says what is missing, with no number.
  for (const base of [{}, { since: 'x' }, { since: now + 600 }]) {
    const view = stallView(stalled({ trigger: 'base', step: 'hold', base }), [], now);
    assert.equal(view.headline, 'No base reward from Darkbloom.', JSON.stringify(base));
  }
  // Other stalls keep their headline; a malformed record is ignored and never hides the card.
  assert.match(stallView(stalled({ trigger: 'own' }), [], now).headline, /^No work for 7 min/);
  assert.match(stallView(stalled({ trigger: 'own', base: 'x' }), [], now).headline, /^No work for 7 min/);
});

test('B30 holding for Darkbloom after an update keeps the card, hours after work stopped', () => {
  // The ladder went quiet 3 h after work stopped; B30's hold (native stall_control.base_check)
  // reports the stall as 'stalled' with no trigger of its own and its reason.
  const reason =
    'No base reward from Darkbloom since 12:01 AM. Darkbloom updated itself to 0.9.12 at 12:02 AM and many Macs lost work too (Macs serving gemma-4-26b: 380, usually 500). BloomGauge is waiting for Darkbloom; if other Macs recover and this one doesn’t, it restarts Darkbloom once.';
  const since = now - (4 * 3600 + 10 * 60);
  const view = stallView(
    stalled({ trigger: null, taken: ['hold'], reason, episodeStart: since, base: { since, update: true } }),
    [event(4 * 3600 - 23 * 60, 'stall-hold', 'Darkbloom updated itself to 0.9.12 at 12:02 AM…')],
    now,
  );
  assert.equal(view.state, 'active');
  assert.equal(view.headline, 'No base reward for 4 h 10 min.');
  assert.equal(view.detail, reason);
});
