// The hero's tokens graph across sessions (Andrew, Oct 6 round 2: "it only shows the current
// model's tok/m rather than showing all data from models that it just switched from"): the
// last hour from every session of this Mac, continuous through a model switch, the switch
// marked with the model it switched to. A new session never starts a new line.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const {
  appendPoint,
  dropVendor,
  loadTrafficSeed,
  mergeSeed,
  RESEED_SECONDS,
  seedDue,
  seedPoints,
  seedRetry,
  SEED_RETRY_SECONDS,
  switchLabels,
  switchMarks,
} = await import('./hero-traffic.ts');

// What /api/traffic-history?scope=models answers: every session of this Mac in the span,
// each sample tagged with its session, the sessions with their models.
const answer = {
  scope: 'models',
  sessionId: 270,
  sessions: [
    { id: 268, models: ['gemma-4-26b'], firstAt: 100, lastAt: 1000 },
    { id: 269, models: ['nemotron-3.5'], firstAt: 1010, lastAt: 1600 },
    { id: 270, models: ['gemma-4-26b'], firstAt: 1800, lastAt: 2000 },
    { id: 271, models: 'bad', firstAt: 2001, lastAt: 2002 },
  ],
  samples: [
    { at: 900, rate60: 1, sessionId: 268 },
    { at: 1000, rate60: 2, sessionId: 268 },
    { at: 1010, rate60: 50, sessionId: 269 },
    { at: 1600, rate60: 40, sessionId: 269 },
    { at: 1800, rate60: 3, sessionId: 270 },
    { at: 2000, rate60: 4, sessionId: 270 },
    { at: 2002, rate60: 4, sessionId: 271 },
    { at: 2003, rate60: 4 },
  ],
};

test('the seed keeps every session, each point carrying its session’s models', () => {
  const points = seedPoints(answer);
  assert.deepEqual(
    points.map((p) => [p.at, p.rate, p.models ?? null]),
    [
      [900, 60, ['gemma-4-26b']],
      [1000, 120, ['gemma-4-26b']],
      [1010, 3000, ['nemotron-3.5']],
      [1600, 2400, ['nemotron-3.5']],
      [1800, 180, ['gemma-4-26b']],
      [2000, 240, ['gemma-4-26b']],
      // A session with no usable models, or a sample without one, is a point without.
      [2002, 240, null],
      [2003, 240, null],
    ],
  );
});

test('a session change never resets the line: live readings append with their models', () => {
  let points = seedPoints(answer);
  const before = points.length;
  // The snapshot's session changed (270 → 272): the line keeps going.
  points = appendPoint(points, 2100, 300, undefined, ['qwen-3.5']);
  points = appendPoint(points, 2103, 310, undefined, ['qwen-3.5']);
  assert.equal(points.length, before + 2);
  assert.equal(points[0].at, 900);
  assert.deepEqual(points.at(-1), { at: 2103, rate: 310, models: ['qwen-3.5'] });
  // No models (no session yet): the point still lands, without any.
  points = appendPoint(points, 2106, null, undefined, []);
  assert.deepEqual(points.at(-1), { at: 2106, rate: null });
});

test('a fresh seed merges under the live readings that arrived while it loaded', () => {
  const live = [
    { at: 1990, rate: 999, models: ['gemma-4-26b'] },
    { at: 2010, rate: 250, models: ['gemma-4-26b'] },
  ];
  const merged = mergeSeed(seedPoints(answer), live);
  // The seed's own samples win up to its last reading; later live points stay.
  assert.equal(merged.filter((p) => p.rate === 999).length, 0);
  assert.deepEqual(merged.at(-1), { at: 2010, rate: 250, models: ['gemma-4-26b'] });
  assert.equal(merged[0].at, 900);
});

test('switch marks: where the model changed, named by the model it changed to', () => {
  const points = seedPoints(answer);
  assert.deepEqual(switchMarks(points, 2100), [
    { at: 1010, models: ['nemotron-3.5'] },
    { at: 1800, models: ['gemma-4-26b'] },
  ]);
  // The hour's first model has no mark; points without models neither make nor break one.
  assert.deepEqual(switchMarks(points.slice(0, 2), 2100), []);
  assert.deepEqual(
    switchMarks(
      [
        { at: 10, rate: 1, models: ['a'] },
        { at: 20, rate: 1 },
        { at: 30, rate: 1, models: ['a'] },
        { at: 40, rate: 1, models: ['b', 'a'] },
        { at: 50, rate: 1, models: ['a', 'b'] },
      ],
      100,
    ),
    [{ at: 40, models: ['b', 'a'] }],
  );
  // A live switch marks itself without any refetch.
  const live = appendPoint(points, 2100, 300, undefined, ['qwen-3.5']);
  assert.deepEqual(switchMarks(live, 2100).at(-1), {
    at: 2100,
    models: ['qwen-3.5'],
  });
  // Only switches inside the span are marked (the change from before it is not a change
  // the graph shows).
  assert.deepEqual(switchMarks(points, 2100, 500), [
    { at: 1800, models: ['gemma-4-26b'] },
  ]);
  assert.deepEqual(switchMarks(points, 1500, 3600), [
    { at: 1010, models: ['nemotron-3.5'] },
  ]);
});

test('two quick switches take two label rows, so neither writes over the other', () => {
  const end = 3600;
  const marks = [
    { at: 1000, models: ['a'] },
    { at: 1360, models: ['b'] }, // 10% later: the second row
    { at: 2800, models: ['c'] }, // far enough: back on the first
    { at: 2900, models: ['d'] },
    { at: 3000, models: ['e'] },
    { at: 4000, models: ['never'] }, // after the end: no label
  ];
  assert.deepEqual(
    switchLabels(marks, end).map((l) => [l.models[0], Math.round(l.x), l.row]),
    [
      ['a', 28, 0],
      ['b', 38, 1],
      ['c', 78, 0],
      ['d', 81, 1],
      ['e', 83, 0],
    ],
  );
});

test('a slow seed still lands, a failed one retries after 30 s, never on every poll (adversary)', async () => {
  assert.equal(RESEED_SECONDS, 300);
  assert.equal(SEED_RETRY_SECONDS, 30);
  // The scheduler: due when never tried, when the session changed, or every five minutes.
  assert.equal(seedDue(null, 7, 1000), true);
  assert.equal(seedDue({ session: 7, at: 1000 }, 7, 1003), false);
  assert.equal(seedDue({ session: 7, at: 1000 }, 8, 1003), true);
  assert.equal(seedDue({ session: 7, at: 1000 }, 7, 1299), false);
  assert.equal(seedDue({ session: 7, at: 1000 }, 7, 1300), true);
  assert.equal(seedDue({ session: null, at: 1000 }, null, 1003), false);
  // An attempt is recorded before its answer: the 3-second polls that follow a slow answer
  // (3 s, 6 s, 9 s…) are not due, so the answer is never abandoned.
  const attempt = { session: 7, at: 1000 };
  for (const tick of [1003, 1006, 1009, 1060]) assert.equal(seedDue(attempt, 7, tick), false);
  // A failure: due again after 30 s, not on the next poll.
  const failed = seedRetry(7, 1000);
  assert.equal(seedDue(failed, 7, 1003), false);
  assert.equal(seedDue(failed, 7, 1029), false);
  assert.equal(seedDue(failed, 7, 1030), true);
  // The loader: the hour's answer (the 24 h one no longer sizes the gauge: Oct 7's fixed
  // tops), never a throw.
  const calls = [];
  const answer = (samples) => ({ ok: true, json: async () => ({ samples, sessions: [] }) });
  const slow = (url) => {
    calls.push(url);
    return new Promise((resolve) =>
      setTimeout(() => resolve(answer([{ at: 5, rate60: 1 }])), 20),
    );
  };
  const seed = await loadTrafficSeed(slow, 4000);
  assert.deepEqual(seed, [{ at: 5, rate: 60 }]);
  assert.deepEqual(calls, ['/api/traffic-history?metric=tokens&scope=models&from=400&to=4000']);
  // A 500 or no answer: null (the caller schedules the retry).
  assert.equal(await loadTrafficSeed(async () => ({ ok: false, json: async () => ({}) }), 4000), null);
  assert.equal(await loadTrafficSeed(async () => { throw new Error('offline'); }, 4000), null);
  // The component: the attempt recorded before the fetch; the abort tied to the session (and
  // unmount), never to the poll's effect cleanup; a failure books the retry.
  const component = read('../components/dashboard/hero-meters.tsx');
  assert.match(
    component,
    /if \(!seedDue\(seededAt\.current, session, nowSeconds\)\) return;\s*seededAt\.current = \{ session, at: nowSeconds \};\s*const signal = scope\.current\?\.signal;\s*void loadTrafficSeed\(fetch, Math\.floor\(nowSeconds\), signal\)/,
  );
  assert.match(component, /if \(signal\?\.aborted\) return;/);
  assert.match(component, /seededAt\.current = seedRetry\(session, nowSeconds\);/);
  assert.match(component, /return \(\) => scope\.current\?\.abort\(\);\s*\}, \[session\]\);/);
  assert.doesNotMatch(component, /controller\.abort\(\)/);
  assert.match(component, /setPoints\(\(live\) => mergeSeed\(seed, live\)\);/);
});

test('the pulse animates opacity only (adversary): no stroke-width or text-shadow keyframes', () => {
  const css = read('../app/globals.css');
  const ping = css.slice(css.indexOf('@keyframes tokens-ping'), css.indexOf('.pulse-tokens-tick {'));
  assert.doesNotMatch(ping, /stroke-width|text-shadow/);
  const glow = css.slice(css.indexOf('@keyframes tokens-glow'), css.indexOf('}\n}', css.indexOf('@keyframes tokens-glow')));
  assert.doesNotMatch(glow, /text-shadow/);
  assert.match(glow, /opacity: 1;[\s\S]*opacity: 0;/);
  assert.match(css, /\.pulse-tokens-tick::after \{\s*content: attr\(data-glow\);/);
  assert.doesNotMatch(css, /@keyframes tokens-tick/);
  const component = read('../components/dashboard/hero-meters.tsx');
  assert.match(component, /data-glow=\{tick && perHour != null \? tokensPerHourLabel\(perHour\) : undefined\}/);
});

test('the meter reads every session of this Mac and never starts a new line on a switch', () => {
  const component = read('../components/dashboard/hero-meters.tsx');
  // scope=models: the collector answers for this Mac's sessions (never a client-chosen
  // one); no session filter, the hour's from/to only.
  const lib = read('./hero-traffic.ts');
  assert.match(
    lib,
    /`\/api\/traffic-history\?metric=tokens&scope=models&from=\$\{now - SPARKLINE_SECONDS\}&to=\$\{now\}`/,
  );
  assert.doesNotMatch(lib, /&session=/);
  assert.doesNotMatch(component, /&session=|\/api\/traffic-history/);
  // No reset on a session change; the seed merges under live readings, which carry the
  // snapshot's models for the marks.
  assert.doesNotMatch(component, /setPoints\(\[\]\)/);
  assert.match(component, /setPoints\(\(live\) => mergeSeed\(seed, live\)\)/);
  assert.match(
    component,
    /appendPoint\(all, traffic\.at, rate, undefined, traffic\.models\)/,
  );
  // The marks: a tick in the model's colour and its name.
  assert.match(component, /className="pulse-traffic-switch"/);
  assert.match(component, /className="pulse-traffic-switch-label"/);
  assert.match(component, /modelColor\(label\.models\[0\]\)/);
  // Named by the one model name every screen uses (lib/model-label.ts), size kept ("Gemma 4
  // 26B", never "Gemma 4"), so two sizes of one family never read as one model; the label
  // ellipsizes when it doesn't fit (globals.css .pulse-traffic-switch-label).
  assert.match(
    component,
    /label\.models\s*\.map\(\(m\) => dropVendor\(modelLabel\(m\)\)\)\s*\.join\(' \+ '\)/,
  );
  assert.doesNotMatch(component, /shortName\(/);
  assert.equal(dropVendor('Nvidia Nemotron 3.5'), 'Nemotron 3.5');
  assert.equal(dropVendor('Gemma 4'), 'Gemma 4');
  assert.equal(dropVendor('Nvidia'), 'Nvidia');
  assert.equal(dropVendor('Meta Llama 4'), 'Llama 4');
  assert.match(component, /import \{ modelLabel \} from '@\/lib\/model-label';/);
  // The ⓘ says so.
  assert.match(component, /across every model this Mac served, with earnings per hour\s+beside it; a model switch is marked/);
  // The collector already serves it: scope=models walks this Mac's sessions and tags each
  // sample with its session.
  const collector = read('../native/collector.py');
  assert.match(collector, /scope = q\.get\('scope', \['session'\]\)\[0\]/);
  assert.match(collector, /'traffic_intervals',\s*lambda sid, step: self\.collector\.traffic\.rate_history/);
});
