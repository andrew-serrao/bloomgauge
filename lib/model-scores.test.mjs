import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import { readFileSync } from 'node:fs';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const {
  DEFAULT_SCORE_WINDOW,
  LEAD_SECONDS,
  NOW_AVERAGE,
  averageWords,
  SCORE_AVERAGES,
  SCORE_WINDOWS,
  SMOOTH_SECONDS,
  TOP_SHOWN,
  WINDOW_SMOOTH,
  defaultShown,
  latestScore,
  pointWords,
  rankModels,
  readScores,
  readingsStart,
  scorePlan,
  scoreWindow,
  scoresAt,
  scoreRange,
  smoothSeries,
  timeTicks,
  windowHours,
  windowSmooth,
  windowWords,
} = await import('./model-scores.ts');
const { yTicks } = await import('./analysis-compare.ts');

// A real answer of GET /api/opportunities (native/opportunity_lab.py report on three saved
// minutes, price-pressure-v1), cut to a few of its fields: model "a" is on this Mac and serving,
// "b" is on the network only.
const REAL = {
  at: 1788739321,
  version: 'price-pressure-v1',
  passive: true,
  bucketSeconds: 60,
  coverageStart: 1788739200,
  coverageEnd: 1788739320,
  observations: 3,
  fresh: true,
  latest: {
    at: 1788739320,
    models: [
      {
        id: 'b',
        available: false,
        pressure: 2,
        mixBasis: 'assumed',
        blend: 0.08750000000000001,
        score: 0.17500000000000002,
        reason: null,
      },
      {
        id: 'a',
        available: true,
        pressure: 2,
        mixBasis: 'assumed',
        blend: 0.06870000000000001,
        score: 0.13740000000000002,
        reason: null,
      },
    ],
    selected: ['a'],
    ready: true,
    leader: 'a',
    decision: null,
  },
  history: [
    { at: 1788739200, scores: { b: 0.17500000000000002, a: 0.1374 } },
    { at: 1788739260, scores: { b: 0.17500000000000002, a: 0.1374 } },
    { at: 1788739320, scores: { b: 0.17500000000000002, a: 0.1374 } },
  ],
  evaluations: [],
  switches: [],
};

// The same three saved minutes as the Mac's light answer (GET /api/opportunities?view=scores, the
// chart's read since 1.63), cut to a few fields: each bucket carries the mean load behind its
// scores, and none of the study (evaluations, switches, smoothing) comes with it.
const REAL_LIGHT = {
  at: 1788739321,
  version: 'price-pressure-v1',
  passive: true,
  from: 1788735600,
  to: 1788739321,
  bucketSeconds: 60,
  coverageStart: 1788739200,
  coverageEnd: 1788739320,
  observations: 3,
  readings: 3,
  fresh: true,
  latest: {
    at: 1788739320,
    models: [
      {
        id: 'b',
        available: false,
        pressure: 2.5,
        mixBasis: 'assumed',
        blend: 0.08750000000000001,
        score: 0.21875000000000003,
        reason: null,
      },
      {
        id: 'a',
        available: true,
        pressure: 2.5,
        mixBasis: 'assumed',
        blend: 0.06870000000000001,
        score: 0.17175,
        reason: null,
      },
    ],
    selected: ['a'],
    ready: true,
    leader: 'a',
    decision: null,
  },
  history: [
    {
      at: 1788739200,
      scores: { b: 0.21875000000000003, a: 0.17175 },
      loads: { b: 2.5, a: 2.5 },
    },
    {
      at: 1788739260,
      scores: { b: 0.21875000000000003, a: 0.17175 },
      loads: { b: 2.5, a: 2.5 },
    },
    {
      at: 1788739320,
      scores: { b: 0.21875000000000003, a: 0.17175 },
      loads: { b: 2.5, a: 2.5 },
    },
  ],
};

test('a real answer is read: the models on this Mac, what it serves, its saved minutes', () => {
  const r = readScores(REAL);
  assert.equal(r.at, 1788739321);
  assert.deepEqual(r.serving, ['a']);
  assert.deepEqual(r.models, [{ id: 'a', blend: 0.06870000000000001 }]);
  assert.equal(r.history.length, 3);
  assert.deepEqual(r.history[0].scores, { b: 0.17500000000000002, a: 0.1374 });
});

test('the light answer is read: the load behind each score, where this Mac starts, and its step', () => {
  const r = readScores(REAL_LIGHT);
  assert.deepEqual(r.serving, ['a']);
  assert.deepEqual(r.models, [{ id: 'a', blend: 0.06870000000000001 }]);
  assert.equal(r.since, 1788739200);
  assert.equal(r.step, 60);
  assert.deepEqual(r.history[2].loads, { b: 2.5, a: 2.5 });
  // The whole report reads the same, its history just has no loads.
  const whole = readScores(REAL);
  assert.equal(whole.since, 1788739200);
  assert.equal(whole.step, 60);
  assert.equal('loads' in whole.history[0], false);
});

test('an answer that is not ours is refused; a malformed part is left out, never read as 0', () => {
  for (const bad of [
    null,
    undefined,
    3,
    'x',
    [],
    {},
    { at: 1 },
    { at: 'x', history: [] },
  ])
    assert.equal(readScores(bad), null);
  const r = readScores({
    at: 100,
    coverageStart: 'x',
    bucketSeconds: 0,
    history: [
      { at: 'x', scores: {} },
      { at: 50, scores: 'no' },
      null,
      { at: 40, scores: { a: 1, b: -1, c: NaN, d: '3', e: null, f: Infinity } },
      { at: 30, scores: { a: 2 } },
      {
        at: 20,
        scores: { a: 3 },
        loads: { a: 5, b: -1, c: NaN, d: '3', e: null, f: Infinity },
      },
      { at: 10, scores: { a: 4 }, loads: 'no' },
    ],
    latest: {
      models: [
        { id: 'a', available: true, blend: 0 },
        { id: 'b', available: true, blend: -1 },
        { id: 'c', available: true, blend: 'x' },
        { id: 'd', available: 'yes', blend: 1 },
        { id: '', available: true, blend: 1 },
        { id: 'e', available: false, blend: 1 },
        { available: true, blend: 1 },
        { id: 'f', available: true, blend: 0.5 },
      ],
      selected: ['a', 3, null, 'f'],
    },
  });
  // Oldest first; only readable scores (and loads) kept.
  assert.deepEqual(r.history, [
    { at: 10, scores: { a: 4 } },
    { at: 20, scores: { a: 3 }, loads: { a: 5 } },
    { at: 30, scores: { a: 2 } },
    { at: 40, scores: { a: 1 } },
  ]);
  assert.equal(r.since, null);
  assert.equal(r.step, null);
  assert.deepEqual(r.models, [
    { id: 'a', blend: null },
    { id: 'b', blend: null },
    { id: 'c', blend: null },
    { id: 'f', blend: 0.5 },
  ]);
  assert.deepEqual(r.serving, ['a', 'f']);
  // No latest reading at all (a new Mac): an empty, valid answer.
  const empty = readScores({ at: 5, latest: null, history: [] });
  assert.deepEqual(empty, {
    at: 5,
    serving: [],
    models: [],
    history: [],
    since: null,
    step: null,
  });
});

test('a model id like __proto__ is an ordinary name', () => {
  const r = readScores(
    JSON.parse(
      '{"at":10,"history":[{"at":1,"scores":{"__proto__":0.5}}],"latest":{"models":[{"id":"__proto__","available":true,"blend":1}],"selected":[]}}',
    ),
  );
  const [point] = smoothSeries(r.history, '__proto__');
  assert.equal(point.score, 0.5);
  assert.equal(smoothSeries(r.history, 'toString')[0].score, null);
});

test('a line is the mean of the readings in the three hours up to each point; a gap stays a gap', () => {
  const at = (h) => h * 3600;
  const history = [
    { at: at(0), scores: { a: 1 } },
    { at: at(1), scores: { a: 3 } },
    { at: at(2), scores: {} },
    { at: at(3), scores: { a: 5 } },
    { at: at(4), scores: { a: 7 } },
  ];
  assert.equal(SMOOTH_SECONDS, 3 * 3600);
  assert.deepEqual(
    smoothSeries(history, 'a').map((p) => p.score),
    // 1; (1+3)/2; gap; the reading exactly three hours back is out: (3+5)/2; (5+7)/2.
    [1, 2, null, 4, 6],
  );
  assert.deepEqual(
    smoothSeries(history, 'a').map((p) => p.at),
    history.map((h) => h.at),
  );
  // A model with no readings is all gaps.
  assert.ok(smoothSeries(history, 'zzz').every((p) => p.score === null));
});

test('a latest score older than the three hours it averages is no score', () => {
  const series = [
    { at: 0, score: 1 },
    { at: 100, score: null },
  ];
  assert.equal(latestScore(series, 100), 1);
  assert.equal(latestScore(series, SMOOTH_SECONDS), 1);
  assert.equal(latestScore(series, SMOOTH_SECONDS + 1), null);
  assert.equal(latestScore([], 100), null);
  assert.equal(latestScore([{ at: 0, score: null }], 100), null);
});

test('the ranking: best score first, ties by id, only what this Mac has and has scored', () => {
  const report = {
    at: 20000,
    serving: ['b'],
    models: [
      { id: 'a', blend: 0.5 },
      { id: 'b', blend: 0.1 },
      { id: 'c', blend: null },
      { id: 'd', blend: 0.2 },
    ],
    history: [
      { at: 18000, scores: { a: 0.25, b: 0.75, c: 0.125, z: 9 } },
      { at: 20000, scores: { a: 0.75, b: 0.25, c: 0.125, z: 9 } },
    ],
  };
  const rank = rankModels(report);
  assert.deepEqual(
    rank.map((r) => [r.id, r.score, r.serving]),
    [
      ['a', 0.5, false],
      ['b', 0.5, true],
      ['c', 0.125, false],
    ],
  );
  // The load a score implies (for the worked example); none without a price.
  assert.equal(rank[0].load, 1);
  assert.ok(Math.abs(rank[1].load - 5) < 1e-9);
  assert.equal(rank[2].load, null);
  assert.equal(rank[2].blend, null);
  // Nothing recent: nothing listed.
  assert.deepEqual(rankModels({ ...report, at: 20000 + 4 * 3600 }), []);
});

test('the real answer ranks its one local model, serving, at the load its price implies', () => {
  const rank = rankModels(readScores(REAL));
  assert.equal(rank.length, 1);
  assert.equal(rank[0].id, 'a');
  assert.ok(Math.abs(rank[0].score - 0.1374) < 1e-9);
  assert.ok(Math.abs(rank[0].load - 2) < 1e-6);
  assert.equal(rank[0].serving, true);
});

test('the chart starts with the best five and whatever this Mac serves', () => {
  const rank = ['a', 'b', 'c', 'd', 'e', 'f', 'g'].map((id, i) => ({
    id,
    score: 1 - i / 10,
    load: 1,
    blend: 1,
    serving: id === 'g',
  }));
  assert.equal(TOP_SHOWN, 5);
  assert.deepEqual(defaultShown(rank), ['a', 'b', 'c', 'd', 'e', 'g']);
  assert.deepEqual(defaultShown(rank.slice(0, 2)), ['a', 'b']);
  assert.deepEqual(defaultShown([]), []);
});

test('a window asks for the twelve hours before it too, whichever average is chosen', () => {
  assert.equal(LEAD_SECONDS, 12 * 3600);
  assert.deepEqual(scoreRange(24, 100000), {
    from: 100000 - 86400 - 43200,
    to: 100000,
  });
  // A caller that knows its average asks for no more than that, and gets the Mac's finer buckets.
  assert.deepEqual(scoreRange(24, 100000, 1200), {
    from: 100000 - 86400 - 1200,
    to: 100000,
  });
  assert.deepEqual(scoreRange(168, 1_000_000.9), {
    from: 1_000_000 - 604800 - 43200,
    to: 1_000_000,
  });
  assert.deepEqual(
    SCORE_WINDOWS.map((w) => [w.id, w.hours, w.label]),
    [
      ['1d', 24, '1 d'],
      ['3d', 72, '3 d'],
      ['7d', 168, '7 d'],
      ['30d', 720, '30 d'],
    ],
  );
  // A month and its twelve hours: the read before the window is the same twelve.
  assert.deepEqual(scoreRange(720, 10_000_000), {
    from: 10_000_000 - 2592000 - 43200,
    to: 10_000_000,
  });
  assert.deepEqual(
    SCORE_AVERAGES.map((a) => [a.id, a.seconds]),
    [
      ['20m', 1200],
      ['1h', 3600],
      ['3h', SMOOTH_SECONDS],
      ['12h', LEAD_SECONDS],
    ],
  );
  // No average reaches back past what a read starts with.
  assert.ok(SCORE_AVERAGES.every((a) => a.seconds <= LEAD_SECONDS));
});

test('the chart window: a day, 3 days, a week or 30 days; anything else read back is the day', () => {
  assert.equal(DEFAULT_SCORE_WINDOW, '1d');
  for (const w of SCORE_WINDOWS) assert.equal(scoreWindow(w.id), w.id);
  for (const bad of [null, undefined, '', '24h', '7D', 7, {}, '__proto__'])
    assert.equal(scoreWindow(bad), '1d');
  assert.deepEqual(
    SCORE_WINDOWS.map((w) => windowHours(w.id)),
    [24, 72, 168, 720],
  );
  assert.deepEqual([24, 72, 168, 720].map(windowWords), [
    '24 hours',
    '3 days',
    '7 days',
    '30 days',
  ]);
});

test('a point is worded by the longer of the average and the Mac’s step', () => {
  assert.equal(pointWords(1200, 300), '20-minute');
  assert.equal(pointWords(1200, null), '20-minute');
  assert.equal(pointWords(1200, 2040), '34-minute');
  assert.equal(pointWords(1200, 8700), '2.4-hour');
  assert.equal(pointWords(1200, 5400), '1.5-hour');
  assert.equal(pointWords(10800, 300), '3-hour');
  assert.equal(pointWords(86400, 8700), '24-hour');
});

test('a longer window averages more: a day keeps its screen’s average, 3 days an hour, a week 3 hours, 30 days a day (Andrew, Oct 22)', () => {
  assert.deepEqual(WINDOW_SMOOTH, {
    '1d': 0,
    '3d': 3600,
    '7d': 3 * 3600,
    '30d': 24 * 3600,
  });
  const wins = ['1d', '3d', '7d', '30d'];
  // The home and Control average 20 minutes on a day; a longer window is smoothed up to its own.
  assert.deepEqual(
    wins.map((w) => windowSmooth(w, 1200)),
    [1200, 3600, 10800, 86400],
  );
  // Analysis averages 3 hours: never cut to less, and a day keeps it.
  assert.deepEqual(
    wins.map((w) => windowSmooth(w, SMOOTH_SECONDS)),
    [10800, 10800, 10800, 86400],
  );
  // A longer average chosen on a screen is never shortened by the window.
  assert.deepEqual(
    wins.map((w) => windowSmooth(w, LEAD_SECONDS)),
    [43200, 43200, 43200, 86400],
  );
  // Every window's average fits inside the window it smooths.
  for (const w of SCORE_WINDOWS)
    assert.ok(WINDOW_SMOOTH[w.id] < w.hours * 3600);
});

test('30 days: a day’s average flattens the daily wave a 20 minute average leaves, so the line shows the trend', () => {
  // One model whose pay swings 40% with the hour of the day, in the Mac's 30 day buckets.
  const step = 8700;
  const history = [];
  for (let at = 0; at < 30 * 86400; at += step)
    history.push({
      at,
      scores: { a: 10 * (1 + 0.4 * Math.sin((2 * Math.PI * at) / 86400)) },
    });
  const swing = (series) => {
    const kept = series.filter((p) => p.at >= 2 * 86400).map((p) => p.score);
    return Math.max(...kept) - Math.min(...kept);
  };
  const raw = swing(smoothSeries(history, 'a', windowSmooth('1d', 1200)));
  const month = swing(smoothSeries(history, 'a', windowSmooth('30d', 1200)));
  assert.ok(raw > 7, `the 20 minute average keeps the wave (${raw})`);
  assert.ok(
    month < raw * 0.15,
    `a day's average flattens it (${month} of ${raw})`,
  );
  // A slow trend survives it: pay rising by 1 a day still rises across the month.
  const rising = history.map((h) => ({
    at: h.at,
    scores: { a: 10 + h.at / 86400 },
  }));
  const line = smoothSeries(rising, 'a', windowSmooth('30d', 1200));
  assert.ok(line[line.length - 1].score > line[80].score + 15);
});

test('a Mac whose readings begin inside a longer window says where, and a day says nothing', () => {
  const at = 1_800_000_000;
  const report = (since) => ({
    at,
    serving: [],
    models: [],
    history: [],
    since,
    step: 8700,
  });
  const day = (secondsAgo) =>
    new Date((at - secondsAgo) * 1000).toLocaleDateString([], {
      month: 'short',
      day: 'numeric',
    });
  // Eleven days of readings cover a week, not a month.
  assert.equal(readingsStart(report(at - 11 * 86400), 168), '');
  assert.equal(
    readingsStart(report(at - 11 * 86400), 720),
    `Readings start ${day(11 * 86400)}.`,
  );
  // Five days cover 3 days, not a week; a day's empty left side is not a fault worth a note.
  assert.equal(readingsStart(report(at - 5 * 86400), 72), '');
  assert.equal(
    readingsStart(report(at - 5 * 86400), 168),
    `Readings start ${day(5 * 86400)}.`,
  );
  assert.equal(readingsStart(report(at - 3600), 24), '');
  // A first reading within six hours of the window's edge is the window's start.
  assert.equal(readingsStart(report(at - 720 * 3600 + 3600), 720), '');
  assert.equal(readingsStart(report(null), 720), '');
  assert.equal(readingsStart(null, 720), '');
});

test('a chosen average changes the line and the ranking, the default stays three hours', () => {
  // One model, a reading every 30 minutes: 1.0 for hours 0-9, then 0.
  const history = Array.from({ length: 24 }, (_, i) => ({
    at: 100000 + i * 1800,
    scores: { a: i < 18 ? 1 : 0 },
  }));
  const last = history.at(-1).at;
  const one = smoothSeries(history, 'a', 3600);
  const three = smoothSeries(history, 'a');
  const twelve = smoothSeries(history, 'a', 12 * 3600);
  assert.equal(one.at(-1).score, 0);
  assert.ok(three.at(-1).score === 0 && three[18].score < 1);
  // All 24 readings fall inside twelve hours: 18 ones of 24.
  assert.equal(twelve.at(-1).score, 0.75);
  assert.deepEqual(smoothSeries(history, 'a', SMOOTH_SECONDS), three);
  // A model last read two hours ago is out of a 1 h ranking, in a 3 h and a 12 h one.
  const stale = {
    at: last + 7200,
    serving: [],
    models: [{ id: 'a', blend: 1 }],
    history,
  };
  assert.equal(rankModels(stale, 3600).length, 0);
  assert.equal(rankModels(stale).length, 1);
  assert.equal(rankModels(stale, 12 * 3600).length, 1);
  assert.equal(latestScore(one, last + 3601, 3600), null);
});

test('4 h and 12 h windows label every hour and every third hour', () => {
  const from = Date.UTC(2026, 9, 15, 17, 40) / 1000;
  const four = timeTicks(from, from + 4 * 3600, 4);
  assert.ok(four.length >= 2 && four.length <= 4, String(four.length));
  for (const t of four) assert.equal(new Date(t.at * 1000).getMinutes(), 0);
  const twelve = timeTicks(from, from + 12 * 3600, 12);
  assert.ok(twelve.length >= 2 && twelve.length <= 4, String(twelve.length));
  for (const t of twelve) assert.equal(new Date(t.at * 1000).getHours() % 3, 0);
});

test('time labels fall on local clock times: every sixth hour on a day, midnights on a week', () => {
  const from = Date.UTC(2026, 9, 15, 17, 40) / 1000;
  const day = timeTicks(from, from + 86400, 24);
  assert.ok(day.length >= 3 && day.length <= 4, String(day.length));
  for (const t of day) {
    const d = new Date(t.at * 1000);
    assert.equal(d.getHours() % 6, 0);
    assert.equal(d.getMinutes(), 0);
    assert.equal(t.kind, 'hour');
    assert.ok(t.x > 0.04 && t.x < 0.96);
    assert.ok(Math.abs(t.x - (t.at - from) / 86400) < 1e-12);
  }
  const week = timeTicks(from, from + 7 * 86400, 168);
  assert.ok(week.length >= 6 && week.length <= 7, String(week.length));
  for (const t of week) {
    assert.equal(new Date(t.at * 1000).getHours(), 0);
    assert.equal(t.kind, 'day');
  }
  for (const list of [day, week])
    assert.deepEqual(
      list.map((t) => t.at),
      list.map((t) => t.at).sort((a, b) => a - b),
    );
});

test('3 days label each midnight; 30 days label every fifth day as a date, counted back from now', () => {
  const from = Date.UTC(2026, 9, 15, 17, 40) / 1000;
  const three = timeTicks(from, from + 3 * 86400, 72);
  assert.ok(three.length >= 2 && three.length <= 3, String(three.length));
  for (const t of three) {
    assert.equal(new Date(t.at * 1000).getHours(), 0);
    assert.equal(t.kind, 'day');
  }
  const month = timeTicks(from, from + 30 * 86400, 720);
  assert.ok(month.length >= 5 && month.length <= 7, String(month.length));
  for (const t of month) {
    assert.equal(new Date(t.at * 1000).getHours(), 0);
    assert.equal(t.kind, 'date');
    assert.ok(t.x > 0.04 && t.x < 0.96);
  }
  // Five days apart (to the day, whichever way the clocks moved), the newest label last.
  const days = month.map((t) => Math.round((month.at(-1).at - t.at) / 86400));
  assert.ok(
    days.every((d) => d % 5 === 0),
    days.join(),
  );
});

test('the chart plan: runs end at a gap, points before the window are skipped, the last point is known', () => {
  const now = 100000;
  const from = now - 86400;
  const plan = scorePlan(
    [
      {
        id: 'a',
        points: [
          { at: from - 500, score: 0.9 },
          { at: from + 1000, score: 0.02 },
          { at: from + 2000, score: 0.04 },
          { at: from + 3000, score: null },
          { at: from + 4000, score: 0.5 },
          { at: from + 5000, score: 0.03 },
        ],
      },
      { id: 'b', points: [{ at: from + 10, score: 0.1 }] },
      { id: 'c', points: [] },
      { id: 'd', points: [{ at: from + 10, score: null }] },
    ],
    24,
    now,
  );
  assert.equal(plan.from, from);
  assert.equal(plan.to, now);
  // The scale follows the highest point in the window (0.5), not the one before it (0.9).
  assert.deepEqual(plan.ticks, yTicks(0.5));
  assert.equal(plan.yMax, plan.ticks.at(-1));
  assert.ok(plan.yMax >= 0.5);
  const [a, b, c, d] = plan.lines;
  assert.equal(a.runs.length, 2);
  assert.deepEqual(
    a.runs.map((r) => r.length),
    [2, 2],
  );
  assert.ok(Math.abs(a.runs[0][0][0] - 1000 / 86400) < 1e-12);
  assert.ok(Math.abs(a.runs[0][0][1] - 0.02 / plan.yMax) < 1e-12);
  assert.ok(Math.abs(a.runs[1][0][1] - 0.5 / plan.yMax) < 1e-12);
  assert.deepEqual(a.last, a.runs[1][1]);
  assert.equal(b.runs.length, 1);
  assert.deepEqual(b.last, b.runs[0][0]);
  assert.deepEqual([c.runs, c.last], [[], null]);
  assert.deepEqual([d.runs, d.last], [[], null]);
  for (const line of plan.lines)
    for (const run of line.runs)
      for (const [x, y] of run) assert.ok(x >= 0 && x <= 1 && y >= 0 && y <= 1);
  // Tick labels need two decimals where the steps are hundredths, three where they are thousandths.
  assert.equal(plan.digits, 2);
  assert.equal(scorePlan([], 24, now).digits, 3);
  assert.deepEqual(scorePlan([], 24, now).ticks, yTicks(0.01));
  assert.deepEqual(scorePlan([], 24, now).lines, []);
});

test('a line gapped across the window start does not join the gap to the points before it', () => {
  const now = 50000;
  const from = now - 3600;
  const plan = scorePlan(
    [
      {
        id: 'a',
        points: [
          { at: from - 100, score: 0.1 },
          { at: from + 100, score: null },
          { at: from + 200, score: 0.2 },
          { at: from + 300, score: 0.3 },
        ],
      },
    ],
    1,
    now,
  );
  assert.equal(plan.lines[0].runs.length, 1);
  assert.equal(plan.lines[0].runs[0].length, 2);
});

test('a week of labels has one per local day even where the clocks skip midnight', () => {
  const was = process.env.TZ;
  try {
    // Santiago springs forward at midnight: on one September day 00:00 does not exist.
    process.env.TZ = 'America/Santiago';
    let skipped = null;
    for (let day = 1; day <= 14 && !skipped; day++)
      if (new Date(2026, 8, day, 0, 0).getHours() !== 0) skipped = day;
    assert.ok(skipped, 'no skipped midnight found in September 2026');
    const from = new Date(2026, 8, skipped - 3, 12, 0).getTime() / 1000;
    const week = timeTicks(from, from + 7 * 86400, 168);
    assert.equal(week.length, 7);
    const days = week.map((t) => new Date(t.at * 1000).getDate());
    assert.equal(new Set(days).size, 7);
    // The day that skips midnight starts at 1 AM, its first hour.
    const jump = week.find((t) => new Date(t.at * 1000).getDate() === skipped);
    assert.equal(new Date(jump.at * 1000).getHours(), 1);
  } finally {
    if (was === undefined) delete process.env.TZ;
    else process.env.TZ = was;
  }
});

const read = (path) =>
  readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');

test('model-scores.tsx: a longer window is read only once it is picked, from the Mac’s light answer, a miss is tried again soon, and pause stops the repeat', () => {
  const page = read('components/dashboard/model-scores.tsx');
  assert.match(
    page,
    /useScores\(enabled, paused, 24, DAY_REFRESH_MS, smooth\)/,
  );
  assert.match(page, /const longer = win !== '1d';/);
  assert.match(
    page,
    /useScores\(\s*enabled && longer,\s*paused,\s*hours,\s*LONG_REFRESH_MS,\s*chartSmooth,?\s*\)/,
  );
  // The chart reads the history and the latest reading, not the whole report with its study.
  assert.match(
    page,
    /`\/api\/opportunities\?view=scores&from=\$\{from\}&to=\$\{to\}`/,
  );
  assert.match(page, /if \(!enabled \|\| !active \|\| !pageVisible\) return;/);
  assert.match(page, /retryMs: RETRY_MS,\s*repeat: !paused,/);
  assert.match(page, /const RETRY_MS = 10000;/);
});

test('model-scores.tsx: a longer window is drawn with its own average and read that far back; the day and the ranking keep the screen’s', () => {
  const page = read('components/dashboard/model-scores.tsx');
  assert.match(page, /const chartSmooth = windowSmooth\(win, smooth\);/);
  assert.match(page, /smooth=\{pay\.chartSmooth\}/);
  assert.match(page, /const read = dayPay \?\? dayRead\.report;/);
  assert.match(page, /rankModels\(read, smooth\)/);
  assert.match(
    page,
    /useScores\(enabled, paused, 24, DAY_REFRESH_MS, smooth\)/,
  );
});

test('the credit link works in the Mac app: its exact URL is on the native link allowlist', () => {
  const url = read('components/dashboard/model-scores.tsx').match(
    /const BEN_URL = '([^']+)'/,
  )?.[1];
  assert.ok(url, 'no BEN_URL');
  // The dashboard window cancels every other navigation (native/App.swift isBloomHelpLink).
  assert.ok(
    read('native/App.swift').includes(`url.absoluteString == "${url}"`),
    `${url} is not on the native allowlist`,
  );
  assert.ok(read('native/test_help_link.py').includes(`"${url}"`));
});

test('Ben Buschmann’s credit sits on Expected pay by model over time, not Which model pays best (Andrew, Oct 29)', () => {
  const page = read('components/dashboard/model-scores.tsx');
  const graph = page.slice(
    page.indexOf('export function ExpectedPayOverTime'),
    page.indexOf('export function ModelScores'),
  );
  const credit = graph.search(
    /<p className="model-scores-credit">\s*Idea from\{' '\}\s*<a href=\{BEN_URL\}/,
  );
  const heading = graph.indexOf('{PAY_CHART_TITLE}');
  assert.ok(heading > 0 && credit > heading, 'credit missing or above the heading');
  assert.ok(credit < graph.indexOf('<PayOverTimeChart'), 'credit below the chart');
  // Not on the Analysis › Models table or Load over time.
  const models = page.slice(page.indexOf('export function ModelScores'));
  assert.doesNotMatch(models, /Ben Buschmann|BEN_URL/);
  // One credit on the page.
  assert.equal(page.match(/Ben Buschmann’s Darkbloom model scores/g).length, 1);
});

test('Expected pay by model over time tags each Now reading with its source (Andrew, Oct 29)', () => {
  const page = read('components/dashboard/model-scores.tsx');
  const graph = page.slice(
    page.indexOf('export function ExpectedPayOverTime'),
    page.indexOf('export function ModelScores'),
  );
  assert.match(graph, /sources=\{pay\.expected \?\? undefined\}/);
  assert.match(
    page,
    /\{label\(r\.id\)\} \{valueText\(r\.value\)\}\s*\{sources\?\.get\(r\.id\) && \([\s\S]{0,80}<SourceTag\s+source=\{sources\.get\(r\.id\)!\}/,
  );
});

test('the readout reads the nearer point either side, and nothing across a gap', () => {
  const lines = [
    {
      id: 'a',
      points: [
        { at: 100, score: 2 },
        { at: 200, score: 4 },
        { at: 300, score: null },
        { at: 400, score: 6 },
      ],
    },
    { id: 'b', points: [{ at: 150, score: 1 }] },
  ];
  assert.deepEqual(scoresAt(lines, 140), [{ id: 'a', at: 100, score: 2 }]);
  assert.deepEqual(scoresAt(lines, 180), [{ id: 'a', at: 200, score: 4 }]);
  // Halfway reads the earlier point.
  assert.deepEqual(scoresAt(lines, 150), [
    { id: 'a', at: 100, score: 2 },
    { id: 'b', at: 150, score: 1 },
  ]);
  // Between 200 and the gap at 300, and between the gap and 400: nothing for a.
  assert.deepEqual(scoresAt(lines, 250), []);
  assert.deepEqual(scoresAt(lines, 350), []);
  assert.deepEqual(scoresAt(lines, 400), [{ id: 'a', at: 400, score: 6 }]);
  // Off either end.
  assert.deepEqual(scoresAt(lines, 50), []);
  assert.deepEqual(scoresAt(lines, 500), []);
});

test('the home and Analysis open on a 20 minute average, read every minute and from only 20 minutes before the day', () => {
  assert.equal(NOW_AVERAGE, '20m');
  assert.equal(averageWords('20m'), '20-minute average');
  assert.equal(averageWords('3h'), '3-hour average');
  const page = read('components/dashboard/model-scores.tsx');
  assert.match(page, /const DAY_REFRESH_MS = 60000;/);
  assert.match(page, /avg: ScoreAverage = NOW_AVERAGE/);
  assert.match(page, /scoreRange\(hours, Date\.now\(\) \/ 1000, lead\)/);
  const home = read('components/dashboard/what-pays-now.tsx');
  assert.match(home, /usePayNow\(enabled, paused, '1d', NOW_AVERAGE\)/);
  assert.doesNotMatch(home, /3-hour/);
  assert.doesNotMatch(page, /3-hour/);
});

test('Overview and Control show Pays now as ranked ranges; Analysis keeps the one chart and its window (Andrew, Oct 22 and 27)', () => {
  const dir = 'components/dashboard/';
  for (const file of ['demand-glance.tsx', 'what-pays-now.tsx']) {
    const src = read(dir + file);
    assert.match(src, /<PaysNowRanges pay=\{pay\}( list=\{list\})? \/>/, file);
    assert.doesNotMatch(src, /<PayOverTimeChart|<ScoresChart/, file);
  }
  // Overview's lines over time are the logged expected pay, not the curve (Andrew, Oct 28); it
  // shares the remembered window, stopping at 7 d. Control has none.
  assert.doesNotMatch(read(dir + 'what-pays-now.tsx'), /usePayWindow|ExpectedPayOverTime/);
  assert.match(read(dir + 'demand-glance.tsx'), /<ExpectedPayOverTime/);
  const tab = read(dir + 'optimizer-tab.tsx');
  assert.match(tab, /const \[payWindow, setPayWindow\] = usePayWindow\(\);/);
  // A model's page has no Over time chart: a longer window is not read for it.
  assert.match(
    tab,
    /usePayNow\(analysisShown, paused, chartModel \? '1d' : payWindow\)/,
  );
  // The picker is the app's range pill row, right under the plot and above the readout.
  const page = read(dir + 'model-scores.tsx');
  assert.match(page, /className="demand-glance-ranges pay-window"/);
  const chart = page.slice(page.indexOf('export function ScoresChart'));
  const under = chart.indexOf('{under}');
  assert.ok(chart.indexOf('</figure>') < under, 'picker above the plot');
  assert.ok(
    under < chart.indexOf('<output className="analysis-compare-readout"'),
    'picker below the readout',
  );
});

test("the chart plan: a model's figure right now sets the scale and sits at the right edge", () => {
  const now = 100000;
  const from = now - 86400;
  const lines = [
    { id: 'a', points: [{ at: from + 1000, score: 0.05 }] },
    { id: 'b', points: [{ at: from + 1000, score: 0.02 }] },
  ];
  const without = scorePlan(lines, 24, now);
  assert.deepEqual(
    without.lines.map((l) => l.live),
    [null, null],
  );
  // Now is above anything on the line: the scale grows to hold it. A model with none stays null,
  // a model with no line sets nothing, and a bad figure is none.
  const live = new Map([
    ['a', 0.09],
    ['c', 5],
  ]);
  const plan = scorePlan(lines, 24, now, live);
  assert.ok(plan.yMax >= 0.09 && plan.yMax < 5);
  assert.ok(Math.abs(plan.lines[0].live - 0.09 / plan.yMax) < 1e-12);
  assert.equal(plan.lines[1].live, null);
  assert.equal(
    scorePlan(lines, 24, now, new Map([['a', NaN]])).lines[0].live,
    null,
  );
});

test('the curve is retired from every pay figure but Best model at each load (Andrew, Oct 27)', () => {
  const page = read('components/dashboard/model-scores.tsx');
  // No figure from the curve when the expected pay is not heard: "–", never its guess.
  assert.match(page, /rankOnExpected\(priced, expected \?\? NO_EXPECTED\)/);
  assert.doesNotMatch(page, /source: expected \?/);
  // Analysis › Over time draws load only; its pay lines were the curve.
  const over = page.slice(page.indexOf('aria-label="Over time"'));
  assert.match(over, /report=\{loadChart\}/);
  assert.match(over, /unit="load"/);
  assert.doesNotMatch(over, /setMetric\('pay'\)/);
  const glance = read('components/dashboard/demand-glance.tsx');
  assert.match(
    glance,
    /estimate: expectedPay\?\.has\(model\)\s*\?\s*asPayEstimate\(expectedPay\.get\(model\)!\)\s*:\s*null,/,
  );
});

test('Network › Models Next hr reads the expected pay, or nothing; Can’t run stays (lane 5 review, Oct 27)', async () => {
  const src = read('components/dashboard/analysis-demand.tsx');
  assert.match(
    src,
    /for \(const \[id, row\] of rows\) rows\.set\(id, onExpected\(row, expected\)\);/,
  );
  assert.match(src, /cantRun: row\.cantRun \|\| row\.short === 'Can’t run',/);
  const hook = read('components/dashboard/use-expected-pay.ts');
  assert.match(hook, /retryMs: 5000,/);
  // Kept across screen changes (no "Loading…" flash), never shown for another model set, and a
  // few failed reads in a row say why instead of "Loading…".
  assert.match(hook, /return stop;/);
  assert.match(
    hook,
    /return read\.key === key \? read : \{ expected: null, error: '' \};/,
  );
  assert.match(
    hook,
    /error: \+\+failures >= FAILURES_SHOWN \? e\.message : '',/,
  );
  const home = read('components/dashboard/what-pays-now.tsx');
  assert.match(
    home,
    /\{expected\s*\? 'Fills in about 12 minutes after Darkbloom connects\.'\s*: expectedError \|\| 'Loading…'\}/,
  );
});
