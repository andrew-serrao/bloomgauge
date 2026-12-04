import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './glossary' ||
        specifier === './my-macs' ||
        specifier === './fleet'
        ? `${specifier}.ts`
        : specifier,
      context,
    );
  },
});
const {
  glanceBanner,
  lastPaidText,
  creditsInLastHour,
  tableBanner,
  validGlanceFleet,
} = await import('./home-glance.ts');

const mac = (name, report, status = 'connected') => ({
  installation: 'a'.repeat(32),
  name,
  local: true,
  status,
  report:
    report === null
      ? null
      : {
          models: ['m'],
          ready: true,
          switching: false,
          ratePerHour: 0.1,
          recentPaidJobs: 3,
          reason: null,
          ...report,
        },
});

test('1.62.2: a running request is said in the neutral banner instead of waiting', () => {
  const idle = [mac('A', { recentPaidJobs: 0 })];
  assert.equal(glanceBanner(idle).title, 'Waiting for paid jobs');
  assert.equal(
    glanceBanner(idle, 'Working on a request · 8 min').title,
    'Working on a request · 8 min',
  );
  // A Mac that needs a look still comes first.
  const stopped = [mac('A', { reason: 'by-you' })];
  assert.equal(glanceBanner(stopped, 'Working on a request').tone, 'attention');
});

test('every Mac serving: All good, n of n earning', () => {
  const b = glanceBanner([mac('A', {}), mac('B', {})]);
  assert.equal(b.tone, 'ok');
  assert.equal(b.title, 'All good');
  assert.equal(b.detail, '2 of 2 Macs earning');
});
test('one Mac stopped: attention, names it', () => {
  const b = glanceBanner([mac('A', {}), mac('Studio', { reason: 'by-you' })]);
  assert.equal(b.tone, 'attention');
  assert.equal(b.title, '1 Mac needs attention');
  assert.equal(b.detail, 'Studio is stopped');
});
test('several Macs in trouble are listed', () => {
  const b = glanceBanner([
    mac('A', { reason: 'not-running' }),
    mac('B', null, 'stale'),
  ]);
  assert.equal(b.title, '2 Macs need attention');
  assert.equal(b.detail, 'A, B');
});
test('idle is not a fault', () => {
  const b = glanceBanner([mac('A', { recentPaidJobs: 0 })]);
  assert.equal(b.tone, 'neutral');
  assert.equal(b.detail, '0 of 1 Mac earning');
});
test('last paid job text and the last-hour count', () => {
  const age = (at, now) => `${Math.floor((now - at) / 60)} min ago`;
  assert.equal(lastPaidText([], 1000, age), 'No paid job in the last hour');
  assert.equal(lastPaidText([880, 700], 1000, age), 'Last paid job 2 min ago');
  assert.equal(creditsInLastHour([10, 5000, 6000], 7000), 2);
});
test('the fleet reading is checked before it paints', () => {
  assert.equal(validGlanceFleet({ machines: [] }), false);
  assert.equal(validGlanceFleet(null), false);
  assert.equal(validGlanceFleet({ machines: [mac('A', {})] }), true);
  assert.equal(validGlanceFleet({ machines: [{ name: 1 }] }), false);
});

const big = (over = {}) => ({
  table: true,
  machines: [],
  total: 500,
  counts: { serving: 440, idle: 20, starting: 5, stopped: 5, attention: 30 },
  problems: 35,
  counted: 498,
  attention: [
    { installation: 'a'.repeat(32), name: 'Mac 7', state: "Can't reach" },
    { installation: 'b'.repeat(32), name: 'Mac 9', state: 'Stopped' },
  ],
  knownInferenceUsd: 12.5,
  ...over,
});

test('a fleet of more than a dozen reads as counts (the home asked for rows before and showed nothing)', () => {
  assert(validGlanceFleet(big()));
  assert(!validGlanceFleet(big({ machines: [mac('A', {})] })));
  assert(!validGlanceFleet(big({ total: 12 })));
  assert(!validGlanceFleet(big({ counts: { serving: 1 } })));
  assert(!validGlanceFleet(big({ attention: [{ name: 1 }] })));
  // Up to twelve Macs come as rows, as a card per Mac.
  const rows = (n) => ({
    machines: Array.from({ length: n }, (_, i) => mac(`M${i}`, {})),
  });
  assert(validGlanceFleet(rows(12)));
  assert(!validGlanceFleet(rows(13)));
  assert(!validGlanceFleet(rows(0)));
});
test('the big fleet banner names the first few Macs that need a look and counts the rest', () => {
  const b = tableBanner(big());
  assert.equal(b.tone, 'attention');
  assert.equal(b.title, '35 Macs need attention');
  assert.equal(b.detail, 'Mac 7, Mac 9 and 33 more');
  assert.equal(b.serving, 440);
  assert.equal(b.total, 498);
  const one = tableBanner(
    big({ problems: 1, attention: [big().attention[0]] }),
  );
  assert.equal(one.title, '1 Mac needs attention');
  assert.equal(one.detail, "Mac 7 is can't reach");
  const good = tableBanner(
    big({
      problems: 0,
      attention: [],
      counted: 500,
      counts: { serving: 500, idle: 0, starting: 0, stopped: 0, attention: 0 },
    }),
  );
  assert.deepEqual(
    [good.tone, good.title, good.detail],
    ['ok', 'All good', '500 of 500 Macs earning'],
  );
  const waiting = tableBanner(
    big({ problems: 0, attention: [] }),
    'Working on a request',
  );
  assert.deepEqual(
    [waiting.tone, waiting.title],
    ['neutral', 'Working on a request'],
  );
});

// Andrew, Oct 27: a Mac held on purpose (Pause on battery, Pause now, an add-on) reads calm.
const held = (name, pause = 'battery') =>
  mac(name, { ready: false, models: [], ratePerHour: null, reason: 'by-you', pause });

test('a paused Mac is a calm banner, "Paused for power", never "needs attention"', () => {
  const b = glanceBanner([held('Studio')]);
  assert.equal(b.tone, 'neutral');
  assert.equal(b.title, 'Paused for power');
  assert.equal(b.detail, 'Studio serves again when plugged in');
  // The same Mac stopped by you (no pause key, or an older BloomGauge) is still a problem.
  assert.equal(
    glanceBanner([mac('Studio', { ready: false, models: [], reason: 'by-you' })]).tone,
    'attention',
  );
  // Each kind says its own words.
  assert.equal(glanceBanner([held('A', 'user')]).title, 'Paused by you');
  assert.equal(glanceBanner([held('A', 'user')]).detail, 'A serves again when you resume');
  assert.equal(glanceBanner([held('A', 'addon')]).title, 'Paused by an add-on');
  assert.equal(
    glanceBanner([held('A', 'addon')]).detail,
    'A serves again when the add-on lets go',
  );
});

test('a paused Mac among others: calm, with the count, and a problem still comes first', () => {
  const b = glanceBanner([mac('A', {}), held('Studio')]);
  assert.equal(b.tone, 'neutral');
  assert.equal(b.title, 'Paused for power');
  assert.equal(b.detail, 'Studio serves again when plugged in · 1 of 2 Macs earning');
  const two = glanceBanner([mac('A', {}), held('B'), held('C', 'user')]);
  assert.equal(two.title, '2 Macs paused');
  assert.equal(two.detail, 'B, C · 1 of 3 Macs earning');
  // Everything else serving is not "All good" while one Mac is held, but nothing is wrong.
  assert.notEqual(b.title, 'All good');
  // A Mac with a real problem outranks it, and the paused one is not named as a problem.
  const trouble = glanceBanner([held('Studio'), mac('B', null, 'stale')]);
  assert.equal(trouble.tone, 'attention');
  assert.equal(trouble.title, '1 Mac needs attention');
  assert.equal(trouble.detail, 'B is offline');
  // A request still finishing is said first, as for any neutral banner.
  assert.equal(
    glanceBanner([held('Studio')], 'Working on a request · 2 min').title,
    'Working on a request · 2 min',
  );
});

test('a bigger fleet says its paused Macs calmly too', () => {
  const pausedMacs = [
    { installation: 'c'.repeat(32), name: 'Mac 3', by: 'battery' },
    { installation: 'd'.repeat(32), name: 'Mac 4', by: 'user' },
  ];
  assert(validGlanceFleet(big({ paused: 2, pausedMacs })));
  assert(!validGlanceFleet(big({ paused: 'two' })));
  assert(!validGlanceFleet(big({ pausedMacs: [{ name: 'x', by: 'phone' }] })));
  assert(!validGlanceFleet(big({ pausedMacs: 'Mac 3' })));
  // An older Mac sends neither key.
  assert(validGlanceFleet(big()));
  const calm = big({ problems: 0, attention: [], paused: 2, pausedMacs, counts: { serving: 400, idle: 0, starting: 0, stopped: 2, attention: 0 } });
  const b = tableBanner(calm);
  assert.equal(b.tone, 'neutral');
  assert.equal(b.title, '2 Macs paused');
  assert.equal(b.detail, 'Mac 3, Mac 4 · 400 of 498 Macs earning');
  const one = tableBanner({ ...calm, paused: 1, pausedMacs: [pausedMacs[0]] });
  assert.equal(one.title, 'Paused for power');
  assert.equal(one.detail, 'Mac 3 serves again when plugged in · 400 of 498 Macs earning');
  // Problems still come first.
  assert.equal(tableBanner({ ...calm, problems: 3 }).tone, 'attention');
});
