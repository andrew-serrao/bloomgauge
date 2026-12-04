import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  ALL,
  axisMarks,
  barAxis,
  biggestMove,
  CHANGE_MIN,
  changeText,
  changeTone,
  demandHeadline,
  demandLines,
  demandNotes,
  demandSeries,
  factsLine,
  answerSize,
  labelChip,
  lineTotal,
  MOVE_MIN,
  niceStep,
  olderBreak,
  peakOf,
  readModelFacts,
  readFactsFile,
  factsFor,
  historyLine,
  modelsGapNote,
  rangeLine,
  readNetworkDemand,
  rowChange,
  totalChange,
  totalsWeek,
  trimEmptyStart,
} from './network-demand.ts';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
const label = (id) => id.toUpperCase();
const color = (id) => `c-${id}`;
const week = {
  last: 800,
  before: 1000,
  models: {
    a: { last: 100, before: 400, change: -0.75 },
    b: { last: 500, before: 450, change: 0.111 },
    c: { last: 100, before: 100, change: 0 },
    d: { last: 100, before: 50, change: null },
  },
};
const report = (over = {}) => ({
  range: '30d',
  measure: 'tokens',
  unit: 'day',
  models: ['a', 'b', 'c'],
  buckets: [
    { from: 0, to: 86400, values: { a: 10, b: 5 }, partial: true },
    { from: 86400, to: 172800, values: {}, partial: false },
    { from: 172800, to: 259200, values: { a: 1, b: 2, c: 3 }, partial: false },
  ],
  coverageStart: 0,
  coverageEnd: 259200,
  week,
  ...over,
});

test('a report is read as sent, and a broken one is refused', () => {
  assert.equal(readNetworkDemand(report()).buckets.length, 3);
  const plain = readNetworkDemand(report({ week: undefined }));
  assert.deepEqual([plain.week, plain.older, plain.facts], [null, null, null]);
  // a bar is an hour, a 6-hour slot (the last 7 days), a day or a week
  for (const unit of ['hour', '6h', 'day', 'week'])
    assert.equal(readNetworkDemand(report({ unit })).unit, unit);
  assert.equal(
    readNetworkDemand(report({ measure: 'requests' })).measure,
    'requests',
  );
  const older = { until: 86400, models: ['a'], all: true };
  assert.deepEqual(readNetworkDemand(report({ older })).older, older);
  for (const bad of [
    null,
    report({ unit: 'year' }),
    report({ measure: undefined }),
    report({ measure: 'dollars' }),
    report({ models: 'a' }),
    report({ buckets: [{ from: 5, to: 5, values: {} }] }),
    report({ buckets: [{ from: 0, to: 1, values: { a: -1 } }] }),
    report({ week: { last: 1, before: 'x', models: {} } }),
    report({ older: { until: 'x', models: [], all: true } }),
    report({ older: { until: 1, models: [] } }),
  ])
    assert.throws(() => readNetworkDemand(bad), /Incomplete/);
});

test('a model’s facts are kept as far as they are whole, and never break the card', () => {
  const facts = {
    models: {
      a: {
        label: 'needs_machines',
        requests: 2400,
        turnedAway: 0.036,
        reason: 'no_free_machine',
        machines: 254.6,
        busy: 0.69,
        prompt: 3108,
        completion: 815,
        completionUsual: 800,
        classWave: null,
        short: { hours: 12, of: 12 },
      },
      b: {
        label: 'surprising',
        requests: -1,
        turnedAway: 3,
        reason: 'gremlins',
        busy: null,
        short: null,
      },
      c: 'nope',
    },
  };
  const read = readNetworkDemand(report({ facts })).facts;
  assert.deepEqual(read.models.a, facts.models.a);
  assert.deepEqual(read.models.b, {
    label: null,
    requests: null,
    turnedAway: null,
    reason: null,
    machines: null,
    busy: null,
    prompt: null,
    completion: null,
    completionUsual: null,
    classWave: null,
    short: { hours: 0, of: 0 },
  });
  assert.equal(read.models.c, undefined);
  assert.equal(readNetworkDemand(report({ facts: 'x' })).facts, null);
});

test('a model row reads its last 24 hours as Darkbloom published them', () => {
  const f = readNetworkDemand(
    report({
      facts: {
        models: {
          a: {
            label: 'needs_machines',
            turnedAway: 0.036,
            reason: 'no_free_machine',
            machines: 254.6,
            busy: 0.69,
            prompt: 3108,
            completion: 815,
            short: { hours: 12, of: 12 },
          },
          b: { label: 'crowded', turnedAway: 0, machines: 9.31, busy: 0.004 },
          c: { label: 'balanced' },
          d: {},
        },
      },
    }),
  ).facts.models;
  assert.equal(
    factsLine(f.a),
    'Last 24 hours: Needs machines in 12 of the last 12 hours · 3.6% turned away (no free machine) · 255 machines, 69% busy · 3,108 in / 815 out tokens a request',
  );
  assert.equal(
    factsLine(f.b),
    'Last 24 hours: Crowded · 9.3 machines, 0.4% busy',
  );
  assert.equal(factsLine(f.d), '');
  // 1.64: the usual answer size, when the day's is far from it (a day of short calls).
  const short = { ...f.a, completion: 13, completionUsual: 113 };
  assert.equal(
    factsLine(short).split(' · ').at(-1),
    '3,108 in / 13 out tokens a request (usual 113 out)',
  );
  assert.equal(
    factsLine({ ...f.a, completionUsual: 700 }).split(' · ').at(-1),
    '3,108 in / 815 out tokens a request',
  );
  assert.equal(
    factsLine({ ...short, completionUsual: null }).split(' · ').at(-1),
    '3,108 in / 13 out tokens a request',
  );
  assert.ok(!factsLine(short, { tokens: false }).includes('usual'));
  // A small-request wave on Macs like this one: a bar under the line, not more words in it.
  const wave = readModelFacts({
    ...f.a,
    classWave: { completion: 13.4, usual: 112.8 },
  });
  assert.equal(factsLine(wave), factsLine(f.a));
  assert.deepEqual(answerSize(wave), { share: 13.4 / 112.8, now: '13', usual: '113' });
  assert.equal(answerSize(f.a), null);
  assert.equal(answerSize(undefined), null);
  assert.equal(
    answerSize({ ...wave, classWave: { completion: 200, usual: 100 } }).share,
    1,
  );
  for (const odd of [{ completion: 'x', usual: 1 }, { completion: 1 }, 'x', null])
    assert.equal(readModelFacts({ ...f.a, classWave: odd }).classWave, null);
  // The Manager's per-model checks (1.64): Darkbloom named, without tokens.
  assert.equal(
    factsLine(f.a, { lead: 'Darkbloom, last 24 h', tokens: false }),
    'Darkbloom, last 24 h: Needs machines in 12 of the last 12 hours · 3.6% turned away (no free machine) · 255 machines, 69% busy',
  );
  // One model alone, as the Manager and Why not earning? read it; Darkbloom's own reason words
  // stay off the screen.
  assert.deepEqual(readModelFacts({ ...f.a, extra: 1 }), f.a);
  assert.equal(readModelFacts('nope'), null);
  assert.equal(readModelFacts(null), null);
  assert.equal(
    factsLine(readModelFacts({ turnedAway: 0.05, reason: 'coordinator' })),
    'Last 24 hours: 5% turned away (Darkbloom side)',
  );
  assert.deepEqual(labelChip(f.a), { text: 'Needs machines', tone: 'short' });
  assert.deepEqual(labelChip(f.b), { text: 'Crowded', tone: 'crowded' });
  assert.equal(labelChip(f.c), null);
  assert.equal(labelChip(undefined), null);
});

test('a dashed line marks where the older file ends, on the rows whose counts differ', () => {
  const buckets = report().buckets;
  const older = { until: 86400 + 21600, models: ['a', 'c'], all: true };
  // a quarter of the way into the second bar
  assert.equal(olderBreak(older, ALL, [], buckets), 1.25);
  assert.equal(olderBreak(older, 'a', [], buckets), 1.25);
  assert.equal(olderBreak(older, 'b', [], buckets), null);
  assert.equal(olderBreak(older, 'other', ['b', 'c'], buckets), 1.25);
  assert.equal(olderBreak(older, 'other', ['b'], buckets), null);
  assert.equal(olderBreak({ ...older, all: false }, ALL, [], buckets), null);
  // no older hours shown, or none at all
  assert.equal(olderBreak({ ...older, until: 0 }, ALL, [], buckets), null);
  assert.equal(olderBreak({ ...older, until: 86400 }, ALL, [], buckets), 1);
  assert.equal(olderBreak(null, ALL, [], buckets), null);
});

test('the top models are named, the rest are one Other row, and an empty day is a gap, not zero', () => {
  const data = report({ models: ['a', 'b', 'c', 'd', 'e'] });
  const { series, rows, top, rest } = demandSeries(
    data,
    label,
    color,
    'grey',
    2,
  );
  assert.deepEqual(
    series.map((s) => s.id),
    ['a', 'b', 'other'],
  );
  assert.deepEqual(
    series.map((s) => s.color),
    ['c-a', 'c-b', 'grey'],
  );
  assert.equal(series[2].label, 'Other models');
  assert.deepEqual(
    [top, rest],
    [
      ['a', 'b'],
      ['c', 'd', 'e'],
    ],
  );
  assert.deepEqual(
    rows.map((r) => r.values),
    [
      [10, 5, 0],
      [null, null, null],
      [1, 2, 3],
    ],
  );
  // six or fewer models: no Other row
  assert.deepEqual(
    demandSeries(report(), label, color, 'grey').series.map((s) => s.id),
    ['a', 'b', 'c'],
  );
});

test('the rows are all models, then each model, and a bar nothing was recorded in has no reading', () => {
  const data = report({ models: ['a', 'b', 'c', 'd', 'e'] });
  const { series, rows } = demandSeries(data, label, color, 'grey', 2);
  const all = { id: ALL, label: 'All models', color: 'neutral' };
  const lines = demandLines(series, rows, all);
  assert.deepEqual(
    lines.map((l) => [l.id, l.label, l.color]),
    [
      ['all', 'All models', 'neutral'],
      ['a', 'A', 'c-a'],
      ['b', 'B', 'c-b'],
      ['other', 'Other models', 'grey'],
    ],
  );
  assert.deepEqual(lines[0].values, [15, null, 6]);
  assert.deepEqual(lines[1].values, [10, null, 1]);
  assert.deepEqual(lines[3].values, [0, null, 3]);
  // the whole period sums the bars with a reading; a picked bar is its own number, or no reading
  assert.deepEqual(
    lines.map((l) => lineTotal(l.values, null)),
    [21, 11, 7, 3],
  );
  assert.deepEqual(
    lines.map((l) => lineTotal(l.values, 2)),
    [6, 1, 2, 3],
  );
  assert.equal(lineTotal(lines[0].values, 1), null);
  // the rows add up to the first
  assert.equal(
    lines.slice(1).reduce((n, l) => n + lineTotal(l.values, null), 0),
    lineTotal(lines[0].values, null),
  );
});

test('days before anything was saved are cut from a row, other gaps and hourly readings stay', () => {
  const none = (from) => ({
    from,
    to: from + 86400,
    values: {},
    partial: true,
  });
  const data = report({
    buckets: [none(-172800), none(-86400), ...report().buckets],
  });
  const trimmed = trimEmptyStart(data);
  assert.deepEqual(
    trimmed.buckets.map((b) => b.from),
    [0, 86400, 172800],
  );
  assert.equal(trimEmptyStart(report()).buckets.length, 3);
  assert.equal(trimEmptyStart({ ...data, unit: 'hour' }).buckets.length, 5);
  assert.equal(trimEmptyStart({ ...data, unit: '6h' }).buckets.length, 3);
  const empty = report({ buckets: [none(0), none(86400)] });
  assert.equal(trimEmptyStart(empty), empty);
});

test('each row has a round scale just over its tallest bar', () => {
  assert.equal(peakOf([null, 3, 0]), 3);
  assert.equal(peakOf([null, 0.2]), 1);
  assert.equal(peakOf([]), 1);
  assert.deepEqual(
    [4, 5, 5.1, 12, 30, 460000].map(niceStep),
    [1, 1, 2, 2.5, 10, 100000],
  );
  assert.deepEqual(barAxis(317000), {
    top: 400000,
    ticks: [0, 100000, 200000, 300000, 400000],
  });
  assert.deepEqual(barAxis(12), {
    top: 12.5,
    ticks: [0, 2.5, 5, 7.5, 10, 12.5],
  });
  assert.deepEqual(barAxis(0), { top: 2, ticks: [0, 1, 2] });
  for (const peak of [1, 7, 19, 460, 99999, 1234567]) {
    const { top, ticks } = barAxis(peak);
    assert.ok(top >= peak * 1.04 && ticks.length <= 6 && ticks.at(-1) === top);
  }
});

// Fri Oct 16 2026, 00:00 UTC, and the local hour as UTC clocks it
const FRIDAY = Date.UTC(2026, 9, 16) / 1000;
const utcHour = (at) => new Date(at * 1000).getUTCHours();
const starts = (n, step) =>
  Array.from({ length: n }, (_, i) => FRIDAY + i * step);
const marks = (unit, n, step, band) =>
  axisMarks(unit, starts(n, step), band, utcHour);
const where = (list) => list.map((m) => [m.index, m.align, m.text]);

test('an enlarged row labels its hours, days, weeks and dates without letting two touch', () => {
  // 24 hours: 12 AM, 6 AM, 12 PM and 6 PM; the first sits at the left edge
  assert.deepEqual(where(marks('hour', 24, 3600, 20)), [
    [0, 'start', 'hour'],
    [6, 'middle', 'hour'],
    [12, 'middle', 'hour'],
    [18, 'middle', 'hour'],
  ]);
  // 7 days of 6-hour slots: a name under each day, with its date when there is room
  const wide = marks('6h', 28, 6 * 3600, 24);
  assert.deepEqual(
    wide.map((m) => [m.index, m.at, m.text]),
    [0, 4, 8, 12, 16, 20, 24].map((i) => [i, i + 2, 'weekday-date']),
  );
  assert.ok(marks('6h', 28, 6 * 3600, 10.7).every((m) => m.text === 'weekday'));
  // the day that has only just begun: named when its bars can carry it, else left out
  assert.equal(marks('6h', 25, 6 * 3600, 10.7).length, 6);
  const today = marks('6h', 25, 6 * 3600, 24);
  assert.equal(today.length, 7);
  assert.deepEqual(where(today.slice(-1)), [[24, 'end', 'weekday-date']]);
  // days: a date every week from the first, the last bar's at the right edge, nearer ones dropped
  assert.deepEqual(where(marks('day', 26, 86400, 10.7)), [
    [0, 'start', 'date'],
    [7, 'middle', 'date'],
    [14, 'middle', 'date'],
    [25, 'end', 'date'],
  ]);
  // a few days are each named
  assert.deepEqual(
    where(marks('day', 3, 86400, 90)),
    [0, 1, 2].map((i) => [i, 'middle', 'weekday-date']),
  );
  assert.ok(marks('day', 3, 86400, 20).every((m) => m.text === 'weekday'));
  // a long history is labelled further apart, weeks every few bars
  assert.deepEqual(
    marks('day', 120, 86400, 2.4).map((m) => m.index),
    [0, 28, 56, 84, 119],
  );
  assert.deepEqual(
    marks('week', 20, 7 * 86400, 14).map((m) => m.index),
    [0, 4, 8, 12, 19],
  );
  // the first label and the last are always there, with the others spaced between them
  assert.deepEqual(
    marks('week', 21, 7 * 86400, 13.4).map((m) => m.index),
    [0, 5, 10, 15, 20],
  );
  assert.deepEqual(axisMarks('day', [], 10, utcHour), []);
});

test('the answer is the week against the week before, steady within 3%', () => {
  assert.deepEqual(demandHeadline(week), {
    text: 'Down 20% on the week before',
    tone: 'down',
  });
  assert.deepEqual(demandHeadline({ ...week, last: 1100 }), {
    text: 'Up 10% on the week before',
    tone: 'up',
  });
  assert.deepEqual(demandHeadline({ ...week, last: 1020 }), {
    text: 'Steady on the week before',
    tone: 'flat',
  });
  assert.equal(demandHeadline(null), null);
  assert.equal(demandHeadline({ ...week, before: 0 }), null);
});

test('the biggest move is the model whose requests changed most, in requests', () => {
  const big = {
    ...week,
    models: {
      ...week.models,
      a: { last: 100000, before: 400000, change: -0.75 },
      b: { last: 500, before: 450, change: 0.111 },
      z: { last: 3, before: 1, change: 2 },
    },
  };
  assert.equal(biggestMove(big, label), 'Biggest move: A −75%');
  assert.equal(biggestMove(week, label), null); // nothing over the minimum
  assert.equal(biggestMove(null, label), null);
  // in tokens the minimum is a thousand times larger
  assert.equal(biggestMove(big, label, MOVE_MIN.tokens), null);
  assert.equal(MOVE_MIN.requests, 20000);
});

test('a row shows its week change, Other from the sum of its models', () => {
  assert.equal(rowChange(week, 'a', []), -0.75);
  assert.equal(rowChange(week, 'd', []), null);
  assert.equal(rowChange(null, 'a', []), null);
  const w = {
    ...week,
    models: {
      x: { last: 600, before: 500, change: 0.2 },
      y: { last: 300, before: 500, change: -0.4 },
    },
  };
  assert.equal(rowChange(w, 'other', ['x', 'y']), 900 / 1000 - 1);
  assert.equal(rowChange(w, 'other', ['x', 'y'], CHANGE_MIN.tokens), null);
  assert.equal(rowChange({ ...week, models: {} }, 'other', ['x']), null);
  assert.equal(changeText(-0.604), '−60%');
  assert.equal(changeText(0.62), '+62%');
  // a change that rounds to nothing is 0%, never −0%
  assert.equal(changeText(-0.003), '0%');
  assert.equal(changeText(0.004), '0%');
  // the first row is every model together
  assert.ok(Math.abs(rowChange(week, ALL, []) + 0.2) < 1e-9);
  assert.equal(rowChange({ ...week, before: 0 }, ALL, []), null);
});

test('the week change reads steady within 3%, else up or down', () => {
  assert.ok(Math.abs(totalChange(week) + 0.2) < 1e-9);
  assert.equal(totalChange(null), null);
  assert.equal(totalChange({ ...week, before: 0 }), null);
  assert.deepEqual([null, 0, 0.029, -0.029, 0.03, -0.03, 1].map(changeTone), [
    'flat',
    'flat',
    'flat',
    'flat',
    'up',
    'down',
    'up',
  ]);
});

test('the card sits first on Network, polls the saved report and says what the numbers are', () => {
  const card = read('../components/dashboard/network-demand.tsx');
  assert.match(
    card,
    /\/api\/network\/supply-demand\?range=\$\{range\}&measure=\$\{measure\}/,
  );
  // requests first: users want to see request volume (Andrew Oct 23); tokens are one tap away
  assert.match(card, /useState<DemandMeasure>\('requests'\)/);
  // one row of bars per model, each on its own scale (Andrew Oct 22), not one stacked chart
  assert.match(card, /<NetworkDemandBars/);
  assert.doesNotMatch(card, /ContributionChart/);
  assert.match(card, /Each row is on its own scale/);
  assert.match(card, /rangeLine\(/);
  assert.match(card, /modelsGapNote\(/);
  assert.match(card, /\{notes\.count\}/);
  assert.match(card, /\{notes\.first\}/);
  assert.match(card, /about\s+machines,\s+not\s+pay/);
  // the 1.63 footnote was wrong for the new file (decision 1)
  assert.doesNotMatch(card, /one in ten/);
  assert.doesNotMatch(card, /Tokens are not published by model/);
  // a period and a measure are dropdowns in this kit, never the segmented control
  assert.match(
    card,
    /<Choice[\s\S]*DEMAND_MEASURES[\s\S]*<Choice[\s\S]*DEMAND_RANGES/,
  );
  assert.doesNotMatch(card, /Segmented/);
  const tab = read('../components/dashboard/network-tab.tsx');
  assert.ok(tab.indexOf('<NetworkDemandPanel') < tab.indexOf('<ModelsNow'));
});

test('MiMo has its own colour, not Nemotron’s', () => {
  const src = read('./model-earnings.ts');
  assert.match(src, /'mimo-v2\.6-flash-mopd': colors\[7\]/);
  assert.match(src, /'nvidia-nemotron-3\.5-lightning': colors\[5\]/);
});

test('the facts file reads each model whole, under the file’s id and a Mac’s', () => {
  const day = {
    label: 'needs_machines',
    requests: 1000,
    turnedAway: 0.04,
    reason: 'no_free_machine',
    machines: 3.2,
    busy: 0.7,
    prompt: 450,
    completion: 55,
    completionUsual: 60,
    classWave: null,
    short: { hours: 8, of: 12 },
  };
  const read = readFactsFile({
    fetchedAt: 1,
    models: {
      'gpt-oss-20b': day,
      'gemma-4-26b-qat-4bit': { ...day, label: 'crowded' },
      bad: 'nope',
      odd: { label: 'weird', turnedAway: 7, short: null },
    },
  });
  assert.deepEqual(Object.keys(read).sort(), [
    'gemma-4-26b-qat-4bit',
    'gpt-oss-20b',
    'odd',
  ]);
  assert.deepEqual(read['gpt-oss-20b'], day);
  assert.equal(read.odd.label, null);
  assert.equal(read.odd.turnedAway, null);
  assert.deepEqual(read.odd.short, { hours: 0, of: 0 });
  // an older backend, an empty reading or a bad answer: no labels, no failure
  for (const bad of [null, 'x', {}, { models: 3 }, { models: {} }])
    assert.deepEqual(readFactsFile(bad), {});
});

test('the readouts that name a model put Darkbloom’s label beside it, from one hook', () => {
  const hook = read('../components/dashboard/model-facts.tsx');
  assert.match(hook, /fetch\('\/api\/network\/model-facts'/);
  assert.match(hook, /onError: \(\) => \{\}/); // a label is an extra: a miss shows none
  for (const file of ['analysis-demand', 'model-standing']) {
    const src = read(`../components/dashboard/${file}.tsx`);
    assert.match(src, /useModelFacts\(/, file);
    assert.match(src, /<FactsChip facts=\{factsFor\(facts, /, file);
  }
});

test('a Mac’s model id finds the facts by case, owner prefix and build words, never by guessing', () => {
  const f = (label) => ({ label });
  const facts = {
    'gemma-4-26b': f('a'),
    'gemma-4-26b-8bit': f('b'),
    'gpt-oss-20b': f('c'),
    'Qwen3.5-9B': f('d'),
    'EigenLabs/Qwen3.8-27B-4bit-mtp': f('e'),
  };
  const at = (id) => factsFor(facts, id)?.label;
  assert.equal(at('gpt-oss-20b'), 'c');
  assert.equal(at('gpt-oss-20b-mxfp4'), 'c');
  assert.equal(at('openai/gpt-oss-20b'), 'c');
  assert.equal(at('qwen3.5-9b'), 'd');
  assert.equal(at('Qwen3.5-9B-4bit'), 'd');
  assert.equal(at('gemma-4-26b-qat-4bit'), 'a');
  assert.equal(at('gemma-4-26b-8bit'), 'b');
  assert.equal(at('Qwen/Qwen3.8-27B'), 'e');
  assert.equal(at('gemma-4-26b-4bit'), undefined);
  assert.equal(at('mystery-7b'), undefined);
});

const day = (at) => `d${at}`;
const totals = (over = {}) => ({
  values: [null, 700, 900],
  start: 86400,
  week: { last: 900, before: 600 },
  ...over,
});

test('the whole network is read bar by bar, and a bad answer drops only the totals', () => {
  const ok = readNetworkDemand(
    report({ totals: totals(), modelsStart: 172800 }),
  );
  assert.deepEqual(ok.totals, totals());
  assert.equal(ok.modelsStart, 172800);
  assert.deepEqual(readNetworkDemand(report()).totals, null);
  assert.equal(readNetworkDemand(report()).modelsStart, null);
  for (const bad of [
    totals({ values: [1, 2] }), // not one per bar
    totals({ values: [1, 'x', 3] }),
    totals({ values: [1, -2, 3] }),
    totals({ start: 'no' }),
    'x',
  ])
    assert.equal(readNetworkDemand(report({ totals: bad })).totals, null);
  // an odd week is left out, the totals stay
  assert.equal(
    readNetworkDemand(
      report({ totals: totals({ week: { last: 1, before: 0 } }) }),
    ).totals.week,
    null,
  );
});

test('the first row is the whole network where this Mac saved it, else the models added up', () => {
  const data = readNetworkDemand(report({ totals: totals() }));
  const { series, rows } = demandSeries(data, label, color, 'grey');
  const all = { id: ALL, label: 'Whole network', color: 'x' };
  // a model-less bar still shows the network, a bar without totals falls back to the rows
  assert.deepEqual(
    demandLines(series, rows, all, data.totals.values)[0].values,
    [15, 700, 900],
  );
  assert.deepEqual(demandLines(series, rows, all)[0].values, [15, null, 6]);
  // totals alone (no model rows) are enough to start a history, and trimming keeps them in step
  const early = readNetworkDemand(
    report({
      buckets: [
        { from: 0, to: 86400, values: {}, partial: true },
        { from: 86400, to: 172800, values: {}, partial: false },
        { from: 172800, to: 259200, values: { a: 1 }, partial: false },
      ],
      totals: totals({ values: [null, 700, 900] }),
    }),
  );
  const cut = trimEmptyStart(early);
  assert.equal(cut.buckets[0].from, 86400);
  assert.deepEqual(cut.totals.values, [700, 900]);
  assert.equal(
    trimEmptyStart(
      readNetworkDemand(report({ unit: 'hour', totals: totals() })),
    ).buckets.length,
    3,
  );
});

test("the answer and the first row's week come from the whole network when it is saved", () => {
  assert.equal(totalsWeek(null), null);
  assert.equal(totalsWeek(totals({ week: null })), null);
  const w = totalsWeek(totals());
  assert.deepEqual(w, { last: 900, before: 600, models: {} });
  assert.equal(demandHeadline(w).text, 'Up 50% on the week before');
  // the first row reads the week it is given; a model keeps the models' week
  assert.equal(rowChange(week, ALL, [], 500, w), 0.5);
  assert.equal(rowChange(null, ALL, [], 500, w), 0.5);
  assert.ok(Math.abs(rowChange(week, ALL, []) + 0.2) < 1e-9);
  assert.equal(rowChange(week, 'a', [], 500, w), -0.75);
  assert.equal(rowChange(week, ALL, [], 500, null), null);
});

test('how far back each part reaches is said in plain words', () => {
  assert.equal(
    historyLine({ totals: totals(), modelsStart: 172800 }, day),
    'History: whole network since d86400 · by model since d172800',
  );
  assert.equal(
    historyLine({ totals: null, modelsStart: 172800 }, day),
    'History: by model since d172800',
  );
  assert.equal(historyLine({ totals: null, modelsStart: null }, day), '');
  const notes = demandNotes({ totals: totals(), coverageStart: 86400 }, day);
  assert.match(notes.count, /1-token call is still a whole request/);
  assert.match(
    notes.first,
    /whole network.*private ones included.*since d86400/,
  );
  assert.match(notes.first, /add up to less/);
  assert.match(notes.keep, /Darkbloom keeps 30 days.*saved since d86400/);
  assert.match(notes.gaps, /never a zero/);
  assert.match(
    demandNotes({ totals: null, coverageStart: null }, day).first,
    /have not been saved on this Mac yet/,
  );
  for (const text of Object.values(notes)) assert.doesNotMatch(text, /—/);
});

test('the range says what the bars are and how many days they cover, and why model rows start late', () => {
  const d = (at) => `d${Math.floor(at / 86400)}`;
  const bars = [
    { from: 0, to: 86400 },
    { from: 86400, to: 172800 },
    { from: 172800, to: 259200 },
  ];
  assert.equal(
    rangeLine('requests', 'day', bars, d),
    'Requests per day, d0 to d2 (3 days)',
  );
  assert.equal(
    rangeLine('tokens', 'week', [{ from: 0, to: 604800 }], d),
    'Tokens per week, d0 to d6 (7 days)',
  );
  assert.equal(
    rangeLine('tokens', 'hour', bars, d),
    'Tokens per hour, last 24 hours',
  );
  assert.equal(rangeLine('tokens', 'day', [], d), 'Tokens per day');
  const data = { totals: totals(), modelsStart: 172800, measure: 'tokens' };
  assert.match(
    modelsGapNote(data, 0, d),
    /model rows start d2.*tokens by model.*Requests/,
  );
  assert.match(
    modelsGapNote({ ...data, measure: 'requests' }, 0, d),
    /did not list requests by model.*first row is the whole network/,
  );
  // nothing to explain when they start together, without totals, or without bars
  assert.equal(modelsGapNote(data, 172800, d), '');
  assert.equal(modelsGapNote({ ...data, totals: null }, 0, d), '');
  assert.equal(modelsGapNote(data, undefined, d), '');
});
