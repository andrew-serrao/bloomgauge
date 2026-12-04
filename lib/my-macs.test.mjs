import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './glossary' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const {
  fleetPaceWindow,
  macMode,
  macModels,
  macPaceWindow,
  macState,
  macsCount,
  offlineFor,
  pausedBy,
  stateText,
} = await import('./my-macs.ts');
const { MAC_STATES, macStateFromPace } = await import('./glossary.ts');

const name = (m) => m.toUpperCase();

test('a Mac with more models than it names says how many more', () => {
  assert.equal(
    macModels(['a', 'b', 'c', 'd'], 11, name),
    'A + B + C + D and 7 more',
  );
  assert.equal(macModels(['a', 'b'], 2, name), 'A + B');
  // Older peers send no count.
  assert.equal(macModels(['a'], undefined, name), 'A');
  assert.equal(macModels([], 0, name), 'No verified model reading');
});

test('manager Macs read Manager, not Following demand', () => {
  assert.equal(macMode('demand', 'manager'), 'Manager');
  assert.equal(macMode('demand', null), 'Following demand');
  assert.equal(macMode('demand'), 'Following demand');
  // Pass 3 (phone P2-7): Observe mode is Manual, as Control's mode picker names it.
  assert.equal(macMode('observe', 'manager'), 'Manual');
  assert.equal(macMode('observe'), 'Manual');
  assert.equal(macMode('week'), 'Scheduled trials');
  assert.equal(macMode('unknown'), 'Manual');
  // Never an "optimiz-" word in user text.
  assert.equal(macMode('optimize'), 'Best earnings');
});

test('each Mac reads one glossary state word', () => {
  const r = (o) => ({
    ready: false,
    switching: false,
    ratePerHour: null,
    models: ['gemma'],
    ...o,
  });
  assert.equal(macState('connected', r({ ready: true, ratePerHour: 0.02 })), 'Serving');
  assert.equal(macState('connected', r({ ready: true, ratePerHour: null })), 'Serving');
  assert.equal(macState('connected', r({ ready: true, ratePerHour: 0 })), 'Idle');
  // Beta 56: the summary's paid jobs in the last 10 min decide when a Mac sends them
  // (lib/glossary macStateFromPace, the same test as Glance).
  assert.equal(macState('connected', r({ ready: true, ratePerHour: 0.02, recentPaidJobs: 0 })), 'Idle');
  assert.equal(macState('connected', r({ ready: true, ratePerHour: 0, recentPaidJobs: 3 })), 'Serving');
  assert.equal(macState('connected', r({ ready: true, ratePerHour: null, recentPaidJobs: null })), 'Serving');
  assert.equal(macState('connected', r({ ready: false, recentPaidJobs: 2 })), 'Loading');
  assert.equal(macStateFromPace(true, 0.02, 0), 'Idle');
  assert.equal(macState('connected', r({ ready: true, switching: true })), 'Switching');
  assert.equal(macState('connected', r({})), 'Loading');
  assert.equal(macState('connected', r({ models: [] })), 'Stopped');
  assert.equal(macState('stale', null), 'Offline');
  assert.equal(macState('unreachable', null), "Can't reach");
  assert.equal(macState('connecting', null), null);
  assert.equal(macState('connected', null), null);
  for (const s of ['connected', 'stale', 'unreachable'])
    for (const o of [{}, { ready: true }, { ready: true, ratePerHour: 0 }, { switching: true }]) {
      const w = macState(s, r(o));
      assert.ok(MAC_STATES.includes(w), `${s} ${JSON.stringify(o)} → ${w}`);
    }
  assert.equal(offlineFor(1000, 1000 + 15 * 60), '15m');
  assert.equal(offlineFor(1000, 1000 + 2 * 3600 + 59), '2h');
  assert.equal(offlineFor(1000, 1000 + 3 * 86400), '3d');
});

test('My Macs uses the glossary words: Now ¢/h, Serving, Load; no pace, warm & serving, optimizing', () => {
  const page = readFileSync(
    new URL('../components/dashboard/my-macs.tsx', import.meta.url),
    'utf8',
  ).replace(/\/\/.*$|\/\*[\s\S]*?\*\//gm, '');
  // What the page shows: JSX text and quoted strings, minus code identifiers.
  const shown = [...page.matchAll(/>([^<>{}]+)</g), ...page.matchAll(/'([^'\n]*)'|`([^`]*)`/g)]
    .map((m) => m[1] ?? m[2] ?? '')
    .join('\n');
  assert.doesNotMatch(shown, /[Ww]arm & serving|WARM & SERVING|[Ll]ive pace|LIVE PACE|\bPace\b|\bpace\b|optimiz|Optimiz|quiet|how busy|\/hr\b|Not ready|Unreachable|Readings stale/);
  // 1.62 polish: stat labels in the Your Macs combined card, no eyebrows.
  // Pass 3 (phone P2-7): "Earning now", not "Now ¢/h" (the unit is the value's).
  assert.match(page, /<span className="mac-stat-label">Earning now<\/span>/);
  assert.match(page, /<span role="columnheader">Earning now<\/span>/);
  assert.doesNotMatch(page, /Dashboard host|Observing/);
  assert.match(page, /<span className="mac-stat-label">Serving<\/span>/);
  assert.match(page, /title="Your Macs combined"/);
  assert.match(page, /<span role="columnheader">Load<\/span>/);
});

test('Now ¢/h is labelled by the window each Mac used: 30 minutes, 5 on an older Mac', () => {
  assert.equal(macPaceWindow(1800), '30 minutes');
  assert.equal(macPaceWindow(300), '5 minutes');
  // An older peer sends no window: it paced over 5 minutes.
  assert.equal(macPaceWindow(undefined), '5 minutes');
  assert.equal(macPaceWindow(null), '5 minutes');
  assert.equal(macPaceWindow(-1), '5 minutes');
  assert.equal(fleetPaceWindow([1800]), 'last 30 minutes');
  assert.equal(fleetPaceWindow([300]), 'last 5 minutes');
  assert.equal(
    fleetPaceWindow([300, 1800]),
    'last 30 minutes (5 minutes on a Mac with an older BloomGauge)',
  );
  // Nobody reporting a pace, or an older backend: this BloomGauge's own window.
  assert.equal(fleetPaceWindow([]), 'last 30 minutes');
  assert.equal(fleetPaceWindow(undefined), 'last 30 minutes');
  assert.equal(fleetPaceWindow([0, 'x', 1800]), 'last 30 minutes');
});

test('Mac counts never read "1 of 1 Macs" (UI review, Oct 6)', () => {
  assert.equal(macsCount(1, 1, 'reporting'), 'This Mac reporting');
  assert.equal(macsCount(0, 1, 'reporting'), 'This Mac not reporting yet');
  assert.equal(macsCount(1, 1, 'included'), 'This Mac included');
  assert.equal(macsCount(2, 2, 'reporting'), 'Both Macs reporting');
  assert.equal(macsCount(3, 3, 'reporting'), 'All 3 Macs reporting');
  assert.equal(macsCount(1, 3, 'included'), '1 of 3 Macs included');
  assert.equal(macsCount(0, 3, 'reporting'), '0 of 3 Macs reporting');
  for (const [n, total] of [[1, 1], [0, 1], [2, 2], [3, 3]])
    assert.doesNotMatch(macsCount(n, total, 'reporting'), /\b(\d+) of \1 Macs/);
  const page = readFileSync(
    new URL('../components/dashboard/my-macs.tsx', import.meta.url),
    'utf8',
  );
  assert.match(
    page,
    /macsCount\(\s*current\.rateMacs,\s*total,\s*'reporting',?\s*\)/,
  );
  assert.match(
    page,
    /macsCount\(\s*current\.included,\s*total,\s*'included',?\s*\)/,
  );
  assert.doesNotMatch(page, /of \$\{current\.machines\.length\} Macs/);
});

test('one Idle test everywhere: warm with a zero Now ¢/h is Idle, else Serving', () => {
  assert.equal(macStateFromPace(true, 0), 'Idle');
  assert.equal(macStateFromPace(true, 0.061), 'Serving');
  // No rate reading: loaded and ready, nothing says it went quiet.
  assert.equal(macStateFromPace(true, null), 'Serving');
  assert.equal(macStateFromPace(true, undefined), 'Serving');
  assert.equal(macStateFromPace(false, 0), null);
  // My Macs reads it the same way.
  const report = (ratePerHour) => ({
    ready: true,
    switching: false,
    ratePerHour,
    models: ['gemma-4-26b-qat-4bit'],
  });
  for (const rate of [0, 0.05, null])
    assert.equal(
      macState('connected', report(rate)),
      macStateFromPace(true, rate),
    );
});

test('Models screens take the same Serving vs Idle test as My Macs and the phone (adversary, Oct 6)', async () => {
  const { recentPaidJobsOf } = await import('./my-macs.ts');
  // Last paid job 15 min ago, 30-min rate 9.8¢/h: My Macs and the phone say Idle, and so does
  // Control › Now, from the same summary.
  const summary = { ready: true, switching: false, ratePerHour: 0.098, models: ['gemma'], recentPaidJobs: 0 };
  assert.equal(macState('connected', summary), 'Idle');
  assert.equal(macStateFromPace(true, 0.098, recentPaidJobsOf(summary)), 'Idle');
  assert.equal(macStateFromPace(true, 0, recentPaidJobsOf({ recentPaidJobs: 3 })), 'Serving');
  // Unknown: Now ¢/h decides, as before.
  for (const bad of [null, undefined, 7, {}, { recentPaidJobs: null }, { recentPaidJobs: -1 }, { recentPaidJobs: 1.5 }, { recentPaidJobs: '3' }])
    assert.equal(recentPaidJobsOf(bad), null);
  assert.equal(macStateFromPace(true, 0.098, recentPaidJobsOf({})), 'Serving');
  // Every Models call site passes the count as the third argument; none reads the pace alone.
  const read = (p) => readFileSync(new URL(`../components/dashboard/${p}`, import.meta.url), 'utf8');
  const tab = read('optimizer-tab.tsx');
  const control = read('optimizer-control.tsx');
  const manual = read('manual-model.tsx');
  // (The tab only fetches the count and hands it down: the Manager card and the model controls
  // read it; 1.61 took the evidence panel, its other reader, off the screen.)
  for (const src of [tab, control, manual]) {
    assert.doesNotMatch(src, /macStateFromPace\(true, nowRate\)/);
    if (src !== tab)
      assert.match(src, /macStateFromPace\(true, nowRate, recentPaidJobs\)/);
  }
  // Two, each with the count: the pill's older rule and (1.61) the switch readout's pill, which
  // reads Idle for a ready model when nothing was paid in 10 min.
  assert.equal(manual.match(/macStateFromPace\(true, nowRate, recentPaidJobs\)/g).length, 2);
  // The count comes from this Mac's own summary, the one My Macs' local row is.
  assert.match(tab, /sharedGet\('\/api\/machines\/summary\?hours=1', 15000, signal\)/);
  assert.match(tab, /recentPaidJobs=\{recentPaidJobs\}/);
  assert.match(control, /recentPaidJobs=\{recentPaidJobs\}/);
});

test('a hard state outranks paid jobs in the last 10 min on My Macs too (BK Main, Oct 6)', () => {
  const r = (o) => ({ ready: true, switching: false, ratePerHour: 0.098, models: ['gemma'], recentPaidJobs: 1, ...o });
  // Stopped by you 3 min after a paid job: Stopped, not Serving.
  assert.equal(macState('connected', r({ reason: 'by-you' })), 'Stopped');
  assert.equal(macState('connected', r({ reason: 'by-bloomgauge', ready: false })), 'Stopped');
  assert.equal(macState('connected', r({ reason: 'update' })), 'Stopped');
  assert.equal(macState('connected', r({ reason: 'not-running' })), 'Not earning');
  // Guardian's soft verdicts give way to paid jobs; an unknown reason is no reason.
  assert.equal(macState('connected', r({ reason: 'not-routed' })), 'Serving');
  assert.equal(macState('connected', r({ reason: 'not-counted' })), 'Serving');
  assert.equal(macState('connected', r({ reason: 'brand-new' })), 'Serving');
  // Not ready (Loading), Offline and Can't reach hold with paid jobs as before.
  assert.equal(macState('connected', r({ ready: false })), 'Loading');
  assert.equal(macState('stale', r({})), 'Offline');
  assert.equal(macState('unreachable', r({})), "Can't reach");
  // Switching is decided first, as before.
  assert.equal(macState('connected', r({ switching: true, reason: 'by-you' })), 'Switching');
});

test('a Mac held on purpose is Stopped to others and Paused on this screen (Andrew, Oct 27)', () => {
  const r = (o) => ({
    ready: false,
    switching: false,
    ratePerHour: null,
    models: [],
    reason: 'by-you',
    ...o,
  });
  for (const [pause, line] of [
    ['battery', 'Paused for power'],
    ['user', 'Paused by you'],
    ['addon', 'Paused by an add-on'],
  ]) {
    const report = r({ pause });
    // The state every other Mac and the website reads is unchanged.
    assert.equal(macState('connected', report), 'Stopped');
    assert.equal(pausedBy('connected', report), pause);
    assert.equal(stateText('connected', report), line);
  }
  // Your own Stop, and a Mac on an older BloomGauge (no key), read as they did.
  assert.equal(pausedBy('connected', r({})), null);
  assert.equal(stateText('connected', r({})), 'Stopped');
  assert.equal(pausedBy('connected', r({ pause: null })), null);
  // A key the app doesn't know is no pause.
  assert.equal(pausedBy('connected', r({ pause: 'phone' })), null);
  // A pause only describes a Mac that is Stopped: offline stays offline, serving stays serving.
  assert.equal(stateText('stale', r({ pause: 'battery' })), 'Offline');
  assert.equal(stateText('unreachable', r({ pause: 'battery' })), "Can't reach");
  assert.equal(pausedBy('connected', r({ pause: 'battery', reason: null, ready: true, models: ['m'], recentPaidJobs: 2 })), null);
  assert.equal(stateText('connected', r({ pause: 'battery', reason: null, ready: true, models: ['m'], recentPaidJobs: 2 })), 'Serving');
  // The quiet state keeps its words.
  assert.equal(stateText('connected', r({ reason: null, ready: true, models: ['m'], recentPaidJobs: 0 })), 'Waiting for paid jobs');
  assert.equal(stateText('connecting', null), null);
  assert.equal(pausedBy('connecting', null), null);
});
