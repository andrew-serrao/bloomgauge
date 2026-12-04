import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './model-label' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const {
  compareDetail,
  compareHeadline,
  compareNotes,
  darkbloomFloor,
  floorDetail,
  floorHeadline,
  floorInfo,
  readAutopilotEarnings,
  showsEarnings,
  signedUsd,
  sinceJoiningDetail,
  sinceJoiningHeadline,
  usd,
} = await import('./autopilot-earnings.ts');

const GEMMA = 'gemma-4-26b-qat-4bit';
const when = () => 'Sep 21, 9:00 AM';

// The shape native/autopilot_compare.py returned on a copy of Andrew's history (joined Sep 21).
const floor = (over = {}) => ({
  multiplier: 1.1,
  rulesPublished: false,
  baseline: [
    { days: 7, daysWithData: 7, usdPerDay: 1.7218 },
    { days: 14, daysWithData: 13, usdPerDay: 1.8999 },
    { days: 30, daysWithData: 13, usdPerDay: null },
  ],
  estimate: { low: 1.894, high: 2.0899 },
  sinceJoining: { days: 9, usdPerDay: 1.6092, todayUsd: 1.7593 },
  readyShare: 0.828,
  macos: { version: '27.0', major: 27, meets: true },
  ...over,
});
const compare = (over = {}) => ({
  status: 'verdict',
  reason: null,
  direction: 'even',
  days: 15,
  daysNeeded: 14,
  tentativeDays: 7,
  small: false,
  homes: [GEMMA],
  autopilotUsdPerDay: 1.4382,
  managerUsdPerDay: 1.522,
  differenceUsdPerDay: -0.0838,
  readyHoursPerDay: 19.3185,
  baseUsdPerDay: 0.4244,
  coverage: 0.9684,
  extrapolatedShare: 0.0242,
  emptyShare: 0.004,
  baseLostUsdPerDay: 0.0012,
  calibrationRatio: 1.06,
  range: { low: -0.3058, high: 0.1381 },
  shared: null,
  daily: [
    {
      date: '2026-09-22',
      readyHours: 21.03,
      coverage: 0.95,
      autopilotUsd: 2.3032,
      managerUsd: 2.5104,
      paidUsd: 2.4987,
      baseUsd: 0.479,
      counted: true,
    },
  ],
  ...over,
});
const view = (over = {}) => ({
  enrolled: true,
  at: 1790900580,
  phase: 'shadow',
  since: 1789999200,
  exact: true,
  floor: floor(),
  compare: compare(),
  ...over,
});

test('a Mac not in Autopilot, a malformed reply and a missing snapshot show nothing', () => {
  const off = readAutopilotEarnings({ enrolled: false, at: 1 });
  assert.deepEqual(off, { enrolled: false, at: 1 });
  assert.equal(showsEarnings(off), false);
  assert.equal(readAutopilotEarnings(null), null);
  assert.equal(readAutopilotEarnings({ enrolled: 'yes', at: 1 }), null);
  assert.equal(
    readAutopilotEarnings(view({ floor: { multiplier: 1.1 } })),
    null,
  );
  assert.equal(
    readAutopilotEarnings(view({ compare: compare({ status: 'great' }) })),
    null,
  );
  assert.equal(
    readAutopilotEarnings(
      view({ compare: compare({ range: { low: 1, high: 0 } }) }),
    ),
    null,
  );
  const pending = readAutopilotEarnings(
    view({ floor: null, compare: null, since: null }),
  );
  assert.equal(showsEarnings(pending), false);
  assert.equal(showsEarnings(readAutopilotEarnings(view())), true);
});

test('money is to the cent with a real minus sign', () => {
  assert.equal(usd(1.4382), '$1.44');
  assert.equal(usd(-0.0838), '−$0.08');
  assert.equal(usd(-0.001), '$0.00');
  assert.equal(signedUsd(0.1381), '+$0.14');
  assert.equal(signedUsd(-0.3058), '−$0.31');
  assert.equal(signedUsd(0.004), '$0.00');
});

// Oct 7: no floor (none in Darkbloom then). Beta 58 (Andrew's Autopilot pivot, Oct 8; PR #1392):
// only Darkbloom's own floor (floor.darkbloom) shows; the old 7/14/30-day range estimate never.
test('only Darkbloom’s floor shows, never the old range estimate', () => {
  const lib = readFileSync(
    new URL('./autopilot-earnings.ts', import.meta.url),
    'utf8',
  );
  const card = readFileSync(
    new URL('../components/dashboard/autopilot-earnings.tsx', import.meta.url),
    'utf8',
  );
  for (const [name, text] of [
    ['lib', lib],
    ['card', card],
  ]) {
    // The reader checks `estimate`; nothing shows its numbers.
    assert.doesNotMatch(text, /estimate\.(low|high)|Earnings floor/, name);
    assert.doesNotMatch(
      text,
      /30-day floor for Macs|the floor was announced/,
      name,
    );
  }
  // The reply's floor block still carries the since-joining facts, so it is still read.
  const v = readAutopilotEarnings(view());
  assert.equal(showsEarnings(v), true);
  assert.equal(v.floor.multiplier, 1.1);
});

test('since joining says what is known, never eligibility', () => {
  const v = readAutopilotEarnings(view());
  assert.equal(sinceJoiningHeadline(v.floor), '$1.61 a day from paid work');
  assert.equal(
    sinceJoiningDetail(v, when),
    'In Autopilot since Sep 21, 9:00 AM · 9 full days · ready to serve 83% of the time',
  );
  const late = readAutopilotEarnings(
    view({
      exact: false,
      floor: floor({
        sinceJoining: { days: 0, usdPerDay: null, todayUsd: null },
        macos: { version: '26.4', major: 26, meets: false },
        readyShare: null,
      }),
    }),
  );
  assert.equal(sinceJoiningHeadline(late.floor), 'No full day yet');
  assert.equal(
    sinceJoiningDetail(late, when),
    'BloomGauge first saw Autopilot on Sep 21, 9:00 AM',
  );
});

test('the comparison: too early, early estimates and verdicts', () => {
  const early = compare({
    status: 'too-early',
    direction: null,
    days: 1,
    range: null,
    autopilotUsdPerDay: 1.2,
    managerUsdPerDay: 1.3,
    differenceUsdPerDay: -0.1,
  });
  assert.equal(compareHeadline(early), 'Too early to tell');
  assert.equal(
    compareDetail(early),
    '1 full day so far. First numbers after 7 full days, a verdict after about 14.',
  );
  assert.equal(
    compareDetail(
      compare({
        status: 'too-early',
        days: 0,
        range: null,
        small: true,
        daysNeeded: 21,
      }),
    ),
    "No full day yet. First numbers after 7 full days, a verdict after about 21 (this Mac's daily pay is small, so it takes longer).",
  );
  const tentative = compare({
    status: 'tentative',
    direction: 'autopilot',
    days: 8,
  });
  assert.equal(compareHeadline(tentative), 'Early estimate: Autopilot ahead');
  assert.match(compareDetail(tentative), / · 8 of 14 days$/);
  assert.equal(
    compareHeadline(compare({ status: 'tentative', direction: 'manager' })),
    'Early estimate: the Manager ahead',
  );
  assert.equal(
    compareHeadline(compare({ status: 'tentative' })),
    'Early estimate: no clear difference',
  );
  assert.equal(compareHeadline(compare()), 'No clear difference');
  assert.equal(
    compareHeadline(compare({ direction: 'autopilot' })),
    'Autopilot is earning more',
  );
  assert.equal(
    compareHeadline(compare({ direction: 'manager' })),
    'The Manager would likely have earned more',
  );
  assert.equal(
    compareDetail(compare()),
    'Autopilot $1.44 a day · Manager estimate $1.52 · difference −$0.08 a day (90% range −$0.31 to +$0.14) · 15 days',
  );
  const none = compare({
    status: 'unavailable',
    reason: 'no-curve',
    direction: null,
    range: null,
  });
  assert.equal(compareHeadline(none), "Can't compare yet");
  assert.match(compareDetail(none), /needs a few days of this Mac's own pay/);
  assert.deepEqual(compareNotes(none), []);
});

test('notes: base rewards apart, gemma sharing memory, thin coverage and the method', () => {
  assert.deepEqual(compareNotes(compare()), [
    'Base rewards: $0.42 a day for the account, on top of both and not compared.',
    "Both sides count the same minutes: the 19.3 h a day Darkbloom was running and connected (asleep, offline and restart time count on neither). Manager estimate: what BloomGauge's Manager would have earned with its own model (Gemma 4 26B), from this Mac's pay before it joined, matched to its last 14 days. Past weeks aren't compared: demand per Mac keeps changing.",
  ]);
  const notes = compareNotes(
    compare({
      coverage: 0.85,
      extrapolatedShare: 0.3,
      emptyShare: 0.12,
      baseLostUsdPerDay: 0.031,
      homes: [GEMMA, 'gpt-oss-20b'],
      shared: {
        model: GEMMA,
        hours: 3.2,
        share: 0.06,
        costLow: 0.0479,
        costHigh: 0.0551,
        realizedUsd: 0.05,
        gemmaAloneUsd: 0.102,
      },
    }),
  );
  assert.equal(
    notes[1],
    'Base rewards lost to time with no model loaded: about $0.03 a day (estimated).',
  );
  assert.equal(
    notes[2],
    'Gemma 4 26B shared memory with another model for 3.2 h (6% of ready time). On Macs like yours it earns about half while sharing: about $0.05–$0.06 less (estimated).',
  );
  assert.match(notes[3], /covers 85% of ready time/);
  assert.equal(
    notes[4],
    'No model was loaded for 12% of ready time. That counts against Autopilot here: the Manager estimate assumes its model stays loaded.',
  );
  assert.match(notes[5], /less certain/);
  assert.match(notes[6], /its own models \(Gemma 4 26B, GPT-OSS 20B\)/);
  assert.equal(notes.length, 7);
  for (const note of notes)
    assert.doesNotMatch(note, /routing rule|must run alone|only gemma/i);
  const brief = compareNotes(
    compare({
      shared: {
        model: GEMMA,
        hours: 0.25,
        share: null,
        costLow: null,
        costHigh: null,
        realizedUsd: 0,
        gemmaAloneUsd: null,
      },
    }),
  );
  assert.equal(
    brief[1],
    'Gemma 4 26B shared memory with another model for 15 min. On Macs like yours it earns about half while sharing.',
  );
});

// Beta 58: Darkbloom's floor (native/autopilot_floor.py program).
const END = Date.UTC(2026, 10, 8) / 1000;
const offer = (over = {}) => ({
  status: 'ok',
  sevenDayMicro: 28_000_000,
  dailyMicro: 4_400_000,
  coverage: 1,
  approximate: false,
  todayUtcMicro: 1_500_000,
  dueTodayMicro: 2_900_000,
  endsAt: END,
  ...over,
});

test('Darkbloom floor: read, shown until Nov 7, no number for new Macs or thin weeks', () => {
  // Older builds have no darkbloom field; null once it's over.
  assert.equal(darkbloomFloor(readAutopilotEarnings(view()).floor, 0), null);
  const v = readAutopilotEarnings(view({ floor: floor({ darkbloom: offer() }) }));
  const d = darkbloomFloor(v.floor, END - 1);
  assert.equal(floorHeadline(d), 'About $4.40 a day · until Nov 7');
  assert.equal(floorDetail(d), 'Today (UTC): $1.50 so far, $2.90 under it');
  assert.equal(
    floorDetail(offer({ todayUtcMicro: 5_000_000, dueTodayMicro: 0 })),
    'Today (UTC): $5.00 so far, at or over it',
  );
  assert.equal(darkbloomFloor(v.floor, END), null);
  assert.match(floorInfo(d, true), /^Darkbloom’s offer: 110% /);
  assert.doesNotMatch(floorInfo(d, true), /first joined|may be low/);
  assert.match(floorInfo(offer({ approximate: true, coverage: 0.857 }), false), /first joined.*86% of that week/);
  const fresh = offer({ status: 'new', sevenDayMicro: null, dailyMicro: null, dueTodayMicro: null });
  assert.equal(floorHeadline(fresh), 'Set by Darkbloom from Macs like yours');
  assert.equal(floorDetail(fresh), '');
  assert.match(floorInfo(fresh, true), /Macs like it/);
  assert.equal(floorHeadline(offer({ status: 'thin', sevenDayMicro: null, dailyMicro: null })), 'Not enough data to estimate');
  // A number without 'ok', or 'ok' without one, doesn't fit: the section hides.
  for (const bad of [
    offer({ status: 'new' }),
    offer({ dailyMicro: null }),
    offer({ status: 'maybe' }),
    offer({ endsAt: 'soon' }),
  ])
    assert.equal(readAutopilotEarnings(view({ floor: floor({ darkbloom: bad }) })), null);
  assert.ok(readAutopilotEarnings(view({ floor: floor({ darkbloom: null }) })));
});
