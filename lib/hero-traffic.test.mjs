// The hero's tokens-per-minute meter (Andrew, Oct 6; Oct 6 round 2: a gauge of the same
// family as the ¢/h one, with an hour-long graph under it, in a right column that fills on
// the phone too): the Throughput meter's own reading as a per-minute figure, the graph from
// the same readings.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
// The bundler's resolution: extensionless .ts imports between lib files.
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
  clippedRuns,
  gaugeFraction,
  graphNow,
  graphX,
  HERO_TRAFFIC_WINDOW,
  niceCeiling,
  percentile,
  seedPoints,
  sparklinePath,
  SPARKLINE_SECONDS,
  tokensPerHourLabel,
  tokensPerMinute,
  trafficState,
  collectTopReadings,
  fixedTop,
  loadModelTops,
  modelSetKey,
  modelTops,
  nominalTop,
  NOMINAL_SPEED_DEFAULT,
  readStoredTops,
  topsDue,
  writeStoredTops,
  TOP_CHUNK_SECONDS,
  TOP_HISTORY_SECONDS,
  TOP_MIN_READINGS,
  TOP_PERCENTILE,
  TOP_REFRESH_SECONDS,
  TOPS_STORAGE_KEY,
  TYPICAL_CONCURRENCY,
} = await import('./hero-traffic.ts');

const traffic = (status, tokensPerSecond) => ({
  at: 1000,
  updatedAt: 1000,
  sessionId: 7,
  models: ['m'],
  status,
  detail: '',
  windows: {
    60: {
      tokensPerSecond,
      requestsPerMinute: 1,
      outputTokens: 1,
      requests: 1,
      seconds: 60,
      start: 940,
      end: 1000,
    },
    300: {
      tokensPerSecond: 99,
      requestsPerMinute: 1,
      outputTokens: 1,
      requests: 1,
      seconds: 300,
      start: 700,
      end: 1000,
    },
  },
  baseline: null,
});

test('tokens per minute is the live 60 s window × 60, never 0 for "no reading"', () => {
  assert.equal(HERO_TRAFFIC_WINDOW, '60');
  assert.equal(tokensPerMinute(traffic('live', 5.5), true), 330);
  assert.equal(tokensPerMinute(traffic('live', 0), true), 0);
  assert.equal(tokensPerMinute(traffic('live', null), true), null);
  assert.equal(tokensPerMinute(traffic('live', -1), true), null);
  assert.equal(tokensPerMinute(traffic('warming', 5), true), null);
  assert.equal(tokensPerMinute(traffic('live', 5), false), null);
  assert.equal(tokensPerMinute(undefined, true), null);
});

test('the words under the number', () => {
  assert.equal(trafficState(traffic('live', 1), true, true), 'View paused');
  assert.equal(trafficState(traffic('live', 1), false, false), 'Reconnecting');
  assert.equal(trafficState(traffic('live', 1), true, false), 'Output tokens');
  assert.equal(
    trafficState(traffic('warming', 1), true, false),
    'Building a reading',
  );
  assert.equal(
    trafficState(traffic('offline', 1), true, false),
    'Waiting for output tokens',
  );
  assert.equal(
    trafficState(undefined, true, false),
    'Waiting for output tokens',
  );
});

test('the graph seeds from /api/traffic-history and then follows live readings', () => {
  assert.equal(SPARKLINE_SECONDS, 3600);
  const seed = seedPoints({
    samples: [
      { at: 30, rate60: 2 },
      { at: 10, rate60: 1 },
      { at: 20, rate60: null },
      { at: 'x', rate60: 1 },
    ],
  });
  assert.deepEqual(seed, [
    { at: 10, rate: 60 },
    { at: 20, rate: null },
    { at: 30, rate: 120 },
  ]);
  assert.deepEqual(seedPoints(null), []);
  assert.deepEqual(seedPoints({ samples: 'no' }), []);
  let points = appendPoint(seed, 40, 180);
  assert.equal(points.length, 4);
  // A repeated snapshot (same second) adds nothing; an older one neither.
  assert.equal(appendPoint(points, 40, 180).length, 4);
  assert.equal(appendPoint(points, 39, 180).length, 4);
  assert.equal(appendPoint(points, NaN, 180).length, 4);
  // Only the last `keep` seconds stay (an hour by default).
  points = appendPoint(points, 4000, 60);
  assert.deepEqual(points, [{ at: 4000, rate: 60 }]);
  points = appendPoint(
    [
      { at: 100, rate: 1 },
      { at: 1900, rate: 2 },
    ],
    2000,
    3,
    1800,
  );
  assert.deepEqual(
    points.map((p) => p.at),
    [1900, 2000],
  );
});

test('the path spans the last hour, scales to the gauge’s top and breaks at gaps', () => {
  const end = 7200;
  const points = [
    { at: 3600, rate: 0 },
    { at: 3720, rate: 100 },
    { at: 5520, rate: null },
    { at: 7200, rate: 50 },
  ];
  // Its own peak when no ceiling is given…
  const own = sparklinePath(points, 120, 28, end);
  assert.equal(own.max, 100);
  // 3600 → x 0; 3720 → x 4; 7200 → x 120. Peak at the top (y = pad), zero at the bottom;
  // the 28-minute hole before the last reading breaks the line.
  assert.equal(own.d, 'M0.0 26.5L4.0 1.5M120.0 14.0');
  // …the gauge's top when it is: the peak then sits at its share of that top.
  const scaled = sparklinePath(points, 120, 28, end, 3600, 200);
  assert.equal(scaled.max, 200);
  assert.equal(scaled.d, 'M0.0 26.5L4.0 14.0M120.0 20.3');
  // A reading over the ceiling is clipped to the top, never drawn above the graph.
  assert.equal(
    sparklinePath(
      [
        { at: 7100, rate: 500 },
        { at: 7200, rate: 500 },
      ],
      120,
      28,
      end,
      3600,
      100,
    ).d,
    'M116.7 1.5L120.0 1.5',
  );
  assert.deepEqual(sparklinePath([{ at: 7200, rate: 1 }], 120, 28, end), {
    d: '',
    max: 0,
  });
  assert.deepEqual(sparklinePath([], 120, 28, end), { d: '', max: 0 });
  // Readings before the span are left out.
  assert.equal(
    sparklinePath(
      [
        { at: 100, rate: 5 },
        { at: 200, rate: 5 },
        { at: 7200, rate: 5 },
      ],
      120,
      28,
      end,
    ).d,
    '',
  );
});

test('nice steps (1 · 1.5 · 2 · 2.5 · 3 · 4 · 5 · 6 · 8 × a power of ten), never under 100; the needle pins at the top', () => {
  assert.equal(niceCeiling(0), 100);
  assert.equal(niceCeiling(NaN), 100);
  assert.equal(niceCeiling(250), 250);
  assert.equal(niceCeiling(251), 300);
  assert.equal(niceCeiling(2171), 2500);
  assert.equal(niceCeiling(7000), 8000);
  assert.equal(niceCeiling(9000), 10000);
  // The needle's travel: a share of the top, pinned at the end above it, unread without a
  // reading.
  assert.equal(gaugeFraction(250, 500), 0.5);
  assert.equal(gaugeFraction(900, 500), 1);
  assert.equal(gaugeFraction(0, 500), 0);
  assert.equal(gaugeFraction(null, 500), null);
  assert.equal(gaugeFraction(5, 0), null);
  assert.equal(percentile([], 0.99), null);
  assert.equal(percentile([5], 0.99), 5);
  assert.equal(percentile([3, 1, 2], 0.5), 2);
  const hundred = Array.from({ length: 100 }, (_, i) => i + 1);
  assert.equal(percentile(hundred, 0.99), 99);
  assert.equal(percentile(hundred, 1), 100);
  assert.equal(percentile(hundred, 0), 1);
});

// A history answer as the collector sends it (60-s buckets, rate60 in tokens/s, sessions with
// their models).
const answer = (sessions, samples) => ({
  scope: 'models',
  bucketSeconds: 60,
  sessions: sessions.map(([id, models]) => ({ id, models })),
  samples: samples.map(([at, sessionId, rate60]) => ({ at, sessionId, rate60, rate300: null })),
});

test('each model’s top is its 99th-percentile working minute over 30 days, rounded up: a one-minute lump never sets it (Andrew, Oct 7)', () => {
  assert.equal(TOP_HISTORY_SECONDS, 30 * 86400);
  assert.equal(TOP_CHUNK_SECONDS, 36000);
  assert.equal(TOP_PERCENTILE, 0.99);
  assert.equal(TOP_MIN_READINGS, 60);
  // Gemma: 1,000 working minutes at 50…80 tokens/s (3,000…4,800/min), idle minutes (0), and
  // Oct 7 14:59's lump: one request's 33k tokens counted when it finished read 553 tokens/s
  // for the window's minute (2.0M/h) and stretched the old grow-to-peak top to 2,400k/h.
  const samples = [];
  let at = 0;
  for (let i = 0; i < 1000; i++) samples.push([(at += 60), 1, 50 + (i % 31)]);
  for (let i = 0; i < 200; i++) samples.push([(at += 60), 1, 0]);
  samples.push([(at += 60), 1, 553]);
  const readings = new Map();
  collectTopReadings(answer([[1, ['gemma-4-26b-qat-4bit']]], samples), readings);
  // Idle minutes and the session's first reading (a short window) aren't working minutes.
  assert.equal(readings.get('gemma-4-26b-qat-4bit').length, 1000);
  const tops = modelTops(readings);
  // 99th percentile 80 tokens/s = 4,800/min → 5,000/min (300k/h); the lump is ignored.
  assert.equal(tops['gemma-4-26b-qat-4bit'], 5000);
  assert.equal(tokensPerHourLabel(tops['gemma-4-26b-qat-4bit'] * 60, true), '300k');
});

test('a reading right after a hole (restart, pause) is left out; a pair keeps its own key; under an hour of work has no top', () => {
  const readings = new Map();
  collectTopReadings(
    answer(
      [
        [1, ['Qwen3.5-9B']],
        [2, ['gpt-oss-20b', 'Qwen3.5-9B']],
      ],
      [
        [60, 1, 10],
        [120, 1, 10],
        [180, 1, null], // the app restarted
        [240, 1, 900], // the first window after it: 20 s, reads high
        [300, 1, 10],
        [360, 2, 20],
        [420, 2, 20],
        [480, 3, 999], // a session the answer doesn't list: no model, not counted
        [540, 3, 999],
      ],
    ),
    readings,
  );
  assert.deepEqual(readings.get('Qwen3.5-9B'), [600, 600]);
  assert.deepEqual(readings.get('Qwen3.5-9B|gpt-oss-20b'), [1200]);
  assert.equal(readings.size, 2);
  // Malformed answers add nothing and never throw.
  for (const bad of [null, {}, { samples: 'x' }, { samples: [{ at: 'x' }] }])
    collectTopReadings(bad, readings);
  assert.equal(readings.size, 2);
  assert.deepEqual(modelTops(readings), {});
  readings.set('Qwen3.5-9B', Array.from({ length: 59 }, () => 600));
  assert.deepEqual(modelTops(readings), {});
  readings.set('Qwen3.5-9B', Array.from({ length: 60 }, () => 600));
  assert.deepEqual(modelTops(readings), { 'Qwen3.5-9B': 600 });
});

test('the 30 days are read in 10-hour requests (60-s buckets), one after another; failures skip, none answered is null', async () => {
  const calls = [];
  const ok = (url) => {
    calls.push(url);
    return Promise.resolve({
      ok: true,
      json: async () => answer([[1, ['m']]], Array.from({ length: 3 }, (_, i) => [i * 60, 1, 10])),
    });
  };
  const tops = await loadModelTops(ok, 3000000);
  assert.equal(calls.length, 72);
  assert.equal(
    calls[0],
    `/api/traffic-history?metric=tokens&scope=models&from=${3000000 - 30 * 86400}&to=${3000000 - 30 * 86400 + 36000}`,
  );
  assert.equal(calls.at(-1), `/api/traffic-history?metric=tokens&scope=models&from=${3000000 - 36000}&to=3000000`);
  // 72 answers × 2 working minutes = 144 ≥ an hour.
  assert.deepEqual(tops, { m: 600 });
  assert.equal(await loadModelTops(async () => ({ ok: false, json: async () => ({}) }), 3000000), null);
  assert.equal(await loadModelTops(async () => { throw new Error('offline'); }, 3000000), null);
  const controller = new AbortController();
  controller.abort();
  assert.equal(await loadModelTops(ok, 3000000, controller.signal), null);
});

test('the top for the serving model(s): its own, else its nominal speed × 60 × 2 at once; several loaded: the largest', () => {
  const tops = { 'gemma-4-26b-qat-4bit': 5000, 'Qwen3.5-9B': 25000, 'a|b': 40000 };
  assert.equal(fixedTop(['gemma-4-26b-qat-4bit'], tops), 5000);
  assert.equal(fixedTop(['Qwen3.5-9B'], tops), 25000);
  // A pair: the larger of each model's top, or the pair's own when higher.
  assert.equal(fixedTop(['gemma-4-26b-qat-4bit', 'Qwen3.5-9B'], tops), 25000);
  assert.equal(fixedTop(['b', 'a'], tops), 40000);
  // Little history: the nominal top (Gemma 4 26B 70 tokens/s × 60 × 2 = 8,400/min → 10,000).
  assert.equal(TYPICAL_CONCURRENCY, 2);
  assert.equal(nominalTop('gemma-4-26b'), 10000);
  assert.equal(nominalTop('Qwen3.5-9B'), 8000);
  assert.equal(nominalTop('qwen3.5-35b-a3b'), 10000);
  assert.equal(nominalTop('EigenLabs/Qwen3.8-27B-4bit-mtp'), 3000);
  assert.equal(nominalTop('something-new'), niceCeiling(NOMINAL_SPEED_DEFAULT * 60 * 2));
  assert.equal(fixedTop(['gemma-4-26b'], null), 10000);
  assert.equal(fixedTop(['gemma-4-26b-qat-4bit'], {}), 10000);
  assert.equal(fixedTop(['gemma-4-26b-qat-4bit'], { 'gemma-4-26b-qat-4bit': -1 }), 10000);
  // Nothing serving: the unlisted model's nominal top.
  assert.equal(fixedTop(undefined, tops), nominalTop(''));
  assert.equal(fixedTop([], tops), nominalTop(''));
  assert.equal(modelSetKey(['b', 'a', 'a', '']), 'a|b');
});

test('the tops are kept in the browser a day; unreadable storage is no tops', () => {
  assert.equal(TOP_REFRESH_SECONDS, 86400);
  const store = new Map();
  const storage = {
    getItem: (k) => (store.has(k) ? store.get(k) : null),
    setItem: (k, v) => store.set(k, v),
  };
  assert.equal(readStoredTops(storage), null);
  writeStoredTops(storage, { at: 100, tops: { m: 5000 } });
  assert.deepEqual(readStoredTops(storage), { at: 100, tops: { m: 5000 } });
  assert.equal(topsDue(readStoredTops(storage), 100 + 86399), false);
  assert.equal(topsDue(readStoredTops(storage), 100 + 86400), true);
  assert.equal(topsDue(null, 100), true);
  store.set(TOPS_STORAGE_KEY, '{"at":1,"tops":{"m":"x","n":-5,"o":2500}}');
  assert.deepEqual(readStoredTops(storage), { at: 1, tops: { o: 2500 } });
  for (const bad of ['nope', '[]', '{"tops":{}}', '{"at":1,"tops":[]}']) {
    store.set(TOPS_STORAGE_KEY, bad);
    assert.equal(readStoredTops(storage), null);
  }
  const blocked = {
    getItem: () => { throw new Error('SecurityError'); },
    setItem: () => { throw new Error('QuotaExceeded'); },
  };
  assert.equal(readStoredTops(blocked), null);
  writeStoredTops(blocked, { at: 1, tops: {} });
  assert.equal(readStoredTops(null), null);
});

test('the meter holds its top for the session: set on a model change, once when the own tops arrive, never by the hour', () => {
  const component = read('../components/dashboard/hero-meters.tsx');
  assert.doesNotMatch(component, /typicalScale|trafficScale/);
  assert.match(
    component,
    /held\.current\.key !== modelsKey \|\|\s*\(!held\.current\.own && tops != null\)/,
  );
  assert.match(component, /top: fixedTop\(traffic\?\.models, tops\?\.tops\)/);
  assert.match(component, /const scale = held\.current\.top;/);
});

test('a spike above the top clips: one ▲ per run, at its highest reading', () => {
  const end = 7200;
  const points = [
    { at: 3600, rate: 50 },
    { at: 3700, rate: 1500 }, // run 1
    { at: 3800, rate: 2500 }, // run 1's peak
    { at: 3900, rate: 1200 },
    { at: 4000, rate: 900 },
    { at: 4100, rate: null },
    { at: 5400, rate: 1100 }, // run 2
    { at: 7300, rate: 9000 }, // after the end
  ];
  assert.deepEqual(clippedRuns(points, end, 1000), [
    { x: graphX(3800, end), peak: 2500 },
    { x: 50, peak: 1100 },
  ]);
  // A spiky burst (runs within 3% of the width) is one ▲, at its highest reading.
  assert.deepEqual(
    clippedRuns(
      [
        { at: 5400, rate: 1200 },
        { at: 5410, rate: 500 },
        { at: 5420, rate: 1800 },
        { at: 5430, rate: 500 },
        { at: 5440, rate: 1300 },
        { at: 5450, rate: 200 },
        { at: 6400, rate: 1100 },
      ],
      end,
      1000,
    ),
    [
      { x: graphX(5420, end), peak: 1800 },
      { x: graphX(6400, end), peak: 1100 },
    ],
  );
  assert.deepEqual(clippedRuns(points, end, 10000), []);
  assert.deepEqual(clippedRuns([], end, 100), []);
  // The line itself clips to the top (sparklinePath's ceiling), never drawn above the graph.
  assert.equal(
    sparklinePath(points.slice(0, 3), 100, 100, end, 3600, 1000).d,
    'M0.0 93.7L2.8 1.5L5.6 1.5',
  );
});

test('the time axis and the "now" dot', () => {
  const end = 7200;
  assert.equal(graphX(3600, end), 0);
  assert.equal(graphX(5400, end), 50);
  assert.equal(graphX(7200, end), 100);
  assert.equal(graphX(3599, end), null);
  assert.equal(graphX(7201, end), null);
  assert.equal(graphX(NaN, end), null);
  const points = [
    { at: 5400, rate: 10 },
    { at: 7200, rate: 250 },
    { at: 7210, rate: null },
  ];
  // The newest live reading, at its share of the gauge's top, measured from the top.
  assert.deepEqual(graphNow(points, end, 500), { x: 100, y: 50, rate: 250 });
  assert.equal(graphNow([{ at: 100, rate: 5 }], end, 500), null);
  assert.equal(graphNow([], end, 500), null);
  // A reading older than the line's hole rule (two minutes) is not "now": no dot mid-graph.
  assert.equal(graphNow([{ at: end - 121, rate: 5 }], end, 500), null);
  assert.deepEqual(graphNow([{ at: end - 120, rate: 500 }], end, 500), {
    x: graphX(end - 120, end),
    y: 0,
    rate: 500,
  });
});

test('placement: the tokens dial left of its own plot, after the ¢/h pair, no half-width hole', () => {
  const hero = read('../components/dashboard/earnings-pulse.tsx');
  const meter = hero.indexOf('<HeroTrafficMeter');
  assert.ok(meter > 0);
  assert.ok(meter > hero.indexOf('<div className="pulse-meter">'));
  assert.ok(meter < hero.indexOf('<div className="pulse-instrument-details">'));
  // 1.63 (JMe Oct 22): the ¢/h dial's plot, then the tokens dial, then its plot.
  assert.ok(hero.indexOf('<HeroPaceGraph') < meter);
  assert.ok(meter < hero.indexOf('<HeroTokensGraph'));
  // The hourly bars (1.62.1: back beside the gauges) come after the meter; End of day sits in them.
  assert.ok(meter < hero.indexOf('<PulseHourlyBars'));
  assert.ok(hero.indexOf('<PulseHourlyBars') < hero.indexOf('<PulseDayOutlook'));
  // The side column holds the meter. No price line on the card (Andrew, Oct 7).
  const side = hero.indexOf('<div className="pulse-side">');
  const sideEnd = hero.indexOf('</div>', meter);
  assert.ok(side < meter && meter < sideEnd);
  assert.equal(hero.indexOf('<HeroPriceLine'), -1);
  assert.match(hero, /traffic\?: TrafficPulseData;/);
  assert.match(read('../app/page.tsx'), /traffic=\{data\?\.traffic\}/);
  const component = read('../components/dashboard/hero-meters.tsx');
  assert.match(component, /tokensPerMinute\(traffic, connected\)/);
  // The seed comes through the lib's loader (lib/hero-traffic: loadTrafficSeed).
  assert.match(component, /loadTrafficSeed\(fetch, Math\.floor\(nowSeconds\), signal\)/);
  const lib = read('./hero-traffic.ts');
  assert.match(lib, /\/api\/traffic-history\?metric=tokens/);
  assert.match(component, /<InfoTip label="About tokens per hour">/);
  assert.match(component, /tokens \/ hour/);
  assert.doesNotMatch(component, /tokens \/ min/);
  assert.match(component, /const top = tokensPerHourLabel\(scale \* 60, true\);/);
  assert.match(component, /\{tokensPerHourLabel\(\(scale \* 60\) \/ 2, true\)\}/);
  assert.match(component, /\{perHour == null \? '—' : tokensPerHourLabel\(perHour\)\}/);
  // The same gauge family as the ¢/h one: the arc, the needle, the ticks, a pulse on each
  // new reading (the ping along the arc and the glow on the number, remounted by key).
  assert.match(component, /className="pulse-gauge pulse-tokens-gauge"/);
  assert.match(component, /d="M 32 142 A 118 118 0 0 1 268 142"/);
  assert.match(component, /className=\{`pulse-needle /);
  assert.match(component, /className="pulse-arc-ping"/);
  assert.match(
    component,
    /<strong\s+key=\{tick \?\? 'still'\}\s+className=\{tick \? 'pulse-tokens-tick' : ''\}\s+data-glow=/,
  );
  // A real graph: ticks at 0, half and the top; a time axis from -60 m to now; the current
  // value marked.
  // The graph is the shared HeroLineGraph, one per dial (1.63: HeroTokensGraph and
  // HeroPaceGraph in hero-pace.tsx), its ticks in its own unit, its colour from its tone.
  assert.match(component, /className=\{`pulse-traffic-graph is-\$\{tone\}`\}/);
  assert.match(component, /<span>\{format\(scale\)\}<\/span>\s*<span>\{format\(scale \/ 2\)\}<\/span>\s*<span>0<\/span>/);
  const hour = read('../components/dashboard/hero-pace.tsx');
  assert.match(hour, /<HeroLineGraph\s+title=\{title\}\s+scale=\{scale\}\s+format=\{\(n\) => tokensPerHourLabel\(n \* 60, true\)\}/);
  // Beta 57: the $/h plot also carries its ▲ runs and the 'avg' mark (lib/pulse-ruler).
  assert.match(hour, /clipped=\{clipped\}\s+unit="per hour"\s+tone="pace"\s+overflow/);
  assert.match(component, /<span>-60 m<\/span>\s*<span>-30 m<\/span>\s*<span>now<\/span>/);
  assert.match(component, /className="pulse-traffic-now"/);
  // A fixed top per serving model (Oct 7: from its last 30 days, held for the session); a
  // reading above it clips with a ▲ on the gauge and over the graph.
  assert.match(lib, /export async function loadModelTops\(/);
  assert.match(component, /top: fixedTop\(traffic\?\.models, tops\?\.tops\)/);
  assert.match(component, /className="pulse-gauge-over"/);
  assert.match(component, /className="pulse-traffic-over"/);
  assert.match(
    component,
    /sparklinePath\(\s*points,\s*PLOT_W,\s*PLOT_H,\s*end,\s*SPARKLINE_SECONDS,\s*scale,\s*overflow,\s*\)/,
  );
  assert.doesNotMatch(component, /trafficScale\(/);
  // Live, the number and unit say it; the state line appears only when there is news.
  assert.match(component, /state !== 'Output tokens' && \(/);
  assert.doesNotMatch(component, /Optimizer|Terminal/);
  // Activity's Traffic meter reads the same window (redesign pass 2: fixed at 60 s, no picker).
  assert.match(
    read('../components/dashboard/traffic-pulse.tsx'),
    /const windowSeconds = '60';/,
  );
  // "12,240" under 100k; the dial end and the axis ticks compact from 1,000 up.
  assert.equal(tokensPerHourLabel(12240), '12,240');
  assert.equal(tokensPerHourLabel(12240.4), '12,240');
  assert.equal(tokensPerHourLabel(24000), '24,000');
  assert.equal(tokensPerHourLabel(123456), '123k');
  assert.equal(tokensPerHourLabel(0), '0');
  assert.equal(tokensPerHourLabel(Number.NaN), '0');
  assert.equal(tokensPerHourLabel(24000, true), '24k');
  assert.equal(tokensPerHourLabel(12500, true), '12.5k');
  assert.equal(tokensPerHourLabel(900, true), '900');
  assert.equal(tokensPerHourLabel(123456, true), '123k');
  // A million and up: "1M" and "1.5M", never "1000k" or "1500k" (the 1.62 review).
  assert.equal(tokensPerHourLabel(1000000, true), '1M');
  assert.equal(tokensPerHourLabel(1500000, true), '1.5M');
  assert.equal(tokensPerHourLabel(999800, true), '1M');
  assert.equal(tokensPerHourLabel(999400, true), '999k');
  assert.equal(tokensPerHourLabel(2340000), '2.3M');
  const css = read('../app/globals.css');
  // Wide: a dial and its plot on each row, the serving row above and the details under both…
  assert.match(
    css,
    /\.earnings-pulse-panel \.pulse-instrument \{\s*--pulse-dial: 248px;\s*display: grid;\s*grid-template-columns: var\(--pulse-dial\) minmax\(0, 1fr\);\s*grid-template-areas:\s*'now now'\s*'meter pace'\s*'side tokens'\s*'details details';/,
  );
  assert.match(
    css,
    /\.earnings-pulse-panel \.pulse-instrument > \.pulse-side \{\s*grid-area: side;/,
  );
  // …and on a narrow card (the container's own width, never the device) the two dials share a
  // row, each column filling, the plots beneath in the dials' order.
  const phone = css.slice(
    css.indexOf('/* A narrow card'),
    css.indexOf('/* Narrower than a phone'),
  );
  assert.match(phone, /@container pulse-card \(max-width: 559px\)/);
  assert.match(
    phone,
    /grid-template-columns: minmax\(0, 1fr\) minmax\(0, 1fr\);\s*grid-template-areas:\s*'now now'\s*'meter side'\s*'pace pace'\s*'tokens tokens'\s*'details details';/,
  );
  // Under 300 px the parts stack, each full width.
  const narrow = css.slice(css.indexOf('/* Narrower than a phone'));
  assert.match(narrow, /@container pulse-card \(max-width: 299px\)/);
  assert.match(
    narrow,
    /grid-template-columns: minmax\(0, 1fr\);\s*grid-template-areas:\s*'now'\s*'meter'\s*'pace'\s*'side'\s*'tokens'\s*'details';/,
  );
  // The details span the card.
  assert.match(
    css,
    /\.earnings-pulse-panel \.pulse-instrument > \.pulse-instrument-details \{\s*grid-area: details;/,
  );
  // The graph is a real one: 120 px tall at the least on every screen.
  assert.match(css, /\.pulse-traffic-graph \{[^}]*grid-template-rows: 120px auto;/);
  assert.match(css, /\.pulse-graph > \.pulse-traffic-graph \{[^}]*grid-template-rows: minmax\(120px, 1fr\) auto;/);
});
