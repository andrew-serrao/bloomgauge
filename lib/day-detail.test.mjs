import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import {
  causeLabel,
  causeSentence,
  clockRange,
  dayCompare,
  dayDetailAvailable,
  dayWhy,
  duration,
  eventLabel,
  partOfDay,
  rateCompare,
  readyBySelection,
  timelineBar,
  timelineTicks,
  validDayDetail,
} from './day-detail.ts';

const read = (relative) =>
  fs.readFileSync(new URL(`../${relative}`, import.meta.url), 'utf8');
const TZ = 'America/Chicago';
// Tue Sep 29 2026, 00:00 in Chicago (UTC-5).
const START = Date.UTC(2026, 8, 29, 5) / 1000;
const at = (h, m = 0) => START + h * 3600 + m * 60;
const money = (n) => (n == null ? '—' : `$${n.toFixed(2)}`);
const name = (m) =>
  ({
    'gemma-4-26b-qat-4bit': 'Gemma 4 26B',
    'EigenLabs/Qwen3.8-27B-4bit-mtp': 'Qwen3.8 27B',
    'gpt-oss-20b': 'GPT-OSS 20B',
  })[m] ?? m;
const words = { money, name, locale: 'en-US' };
// Intl puts thin and narrow no-break spaces around ranges and before AM/PM.
const plain = (s) => s.replace(/[\u2009\u202f]/g, ' ');
const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp';

function fixture(overrides = {}) {
  return {
    at: at(30),
    identified: true,
    date: '2026-09-29',
    timezone: TZ,
    start: START,
    end: START + 86400,
    to: START + 86400,
    through: START + 86400,
    today: false,
    status: 'complete',
    covered: true,
    uncoveredHours: 0,
    usd: 1.32,
    inferenceUsd: 1.08,
    baseUsd: 0.24,
    basePeriods: 131,
    otherMacs: false,
    jobs: 5555,
    models: [
      {
        model: GEMMA,
        usd: 1.03,
        jobs: 5539,
        tokens: 574487,
        readyHours: 14.5,
        usdPerReadyHour: 0.071,
        typicalReadyHours: 400,
        typicalUsdPerReadyHour: 0.11,
      },
      {
        model: QWEN,
        usd: 0.05,
        jobs: 16,
        tokens: null,
        readyHours: 0.6,
        usdPerReadyHour: 0.088,
        typicalReadyHours: 1,
        typicalUsdPerReadyHour: null,
      },
    ],
    hours: { ready: 15.6, dark: 0.3, asleep: 8.1 },
    segments: [
      {
        start: at(0),
        end: at(0, 28),
        state: 'ready',
        model: GEMMA,
        jobs: 3,
        usd: 0.01,
      },
      {
        start: at(0, 28),
        end: at(6, 39),
        state: 'asleep',
        jobs: 0,
        usd: 0,
        cause: 'asleep',
        sleep: 'battery',
        battery: true,
      },
      {
        start: at(6, 39),
        end: at(6, 57),
        state: 'dark',
        jobs: 0,
        usd: 0,
        cause: 'woke',
        endedBy: { kind: 'switched', at: at(6, 56), model: GEMMA },
      },
      {
        start: at(6, 57),
        end: at(20, 47),
        state: 'ready',
        model: GEMMA,
        jobs: 5500,
        usd: 1.0,
      },
      {
        start: at(20, 47),
        end: at(21, 24),
        state: 'ready',
        model: QWEN,
        jobs: 16,
        usd: 0.05,
      },
      {
        start: at(21, 24),
        end: at(24),
        state: 'ready',
        model: GEMMA,
        jobs: 36,
        usd: 0.02,
      },
    ],
    quiet: [{ start: at(16, 16), end: at(17, 19), model: GEMMA }],
    excursions: [],
    events: [
      {
        at: at(6, 55),
        kind: 'switching',
        model: GEMMA,
        detail: 'Restarting from gpt-oss-20b for a qualified automatic switch.',
      },
      {
        at: at(6, 56),
        kind: 'switched',
        model: GEMMA,
        detail: 'gemma is warm and ready.',
      },
    ],
    eventsTruncated: false,
    ...overrides,
  };
}

test('a valid payload passes; malformed ones are rejected', () => {
  assert.equal(validDayDetail(fixture()), true);
  for (const bad of [
    null,
    {},
    fixture({ usd: Number.NaN }),
    fixture({ date: '2026-9-29' }),
    fixture({ status: 'partial' }),
    fixture({ hours: { ready: 1, dark: 0 } }),
    fixture({
      segments: [{ start: at(1), end: at(0), state: 'ready', jobs: 0, usd: 0 }],
    }),
    fixture({
      segments: [{ start: at(0), end: at(1), state: 'busy', jobs: 0, usd: 0 }],
    }),
    fixture({
      segments: [
        { start: START - 7200, end: at(1), state: 'dark', jobs: 0, usd: 0 },
      ],
    }),
    fixture({ models: [{ model: GEMMA, usd: 1 }] }),
    fixture({ events: [{ at: 1, kind: 'switched', model: null }] }),
    fixture({ identified: 'yes' }),
  ])
    assert.equal(validDayDetail(bad), false, JSON.stringify(bad)?.slice(0, 80));
});

test('the why line names the model, the dark stretch and its cause, and a detour', () => {
  assert.equal(
    plain(dayWhy(fixture(), words)),
    'Mostly Gemma 4 26B; 6 h 29 min dark overnight (Mac asleep: battery ran out); Qwen3.8 27B 8:47 – 9:24 PM earned $0.05; ready but no paid work for 1 h 3 min.',
  );
});

test('spike moves are named with their earnings; mixed causes name the biggest', () => {
  const detail = fixture({
    excursions: [
      {
        model: QWEN,
        from: GEMMA,
        start: at(19, 45),
        end: at(20, 50),
        usd: 0.06,
        jobs: 12,
        gainUsd: 0.01,
        trial: false,
        endReason: null,
      },
    ],
    quiet: [],
    segments: [
      {
        start: at(0),
        end: at(2),
        state: 'dark',
        jobs: 0,
        usd: 0,
        cause: 'idle-unload',
      },
      {
        start: at(2),
        end: at(3),
        state: 'dark',
        jobs: 0,
        usd: 0,
        cause: 'network',
        at: at(2),
      },
      {
        start: at(3),
        end: at(3, 40),
        state: 'dark',
        jobs: 0,
        usd: 0,
        cause: 'switch',
        target: QWEN,
        at: at(3),
      },
      {
        start: at(3, 40),
        end: at(24),
        state: 'ready',
        model: GEMMA,
        jobs: 10,
        usd: 1,
      },
    ],
  });
  assert.equal(
    plain(dayWhy(detail, words)),
    'Mostly Gemma 4 26B; 2 h dark overnight (no work for an hour, model unloaded), 3 h 40 min in all; Qwen3.8 27B spike 7:45 – 8:50 PM earned $0.06.',
  );
});

test('no ready time, today, split models and missing records read plainly', () => {
  assert.equal(
    dayWhy(
      fixture({
        today: true,
        quiet: [],
        segments: [
          {
            start: at(0),
            end: at(2),
            state: 'asleep',
            jobs: 0,
            usd: 0,
            cause: 'asleep',
          },
        ],
      }),
      words,
    ),
    'No model ready yet today; 2 h dark overnight (Mac asleep or off).',
  );
  assert.equal(
    dayWhy(
      fixture({
        quiet: [],
        covered: false,
        uncoveredHours: 3,
        segments: [
          {
            start: at(0),
            end: at(12),
            state: 'ready',
            model: GEMMA,
            jobs: 1,
            usd: 0.5,
          },
          {
            start: at(12),
            end: at(24),
            state: 'ready',
            model: 'gpt-oss-20b',
            jobs: 1,
            usd: 0.5,
          },
        ],
      }),
      words,
    ),
    'Gemma 4 26B and GPT-OSS 20B; earnings record missing for 3 h.',
  );
  assert.match(dayWhy(fixture({ identified: false }), words), /doesn’t know/);
});

test('causes and events in plain words, with times', () => {
  const seg = (extra) => ({
    start: at(1),
    end: at(2),
    state: 'dark',
    jobs: 0,
    usd: 0,
    ...extra,
  });
  assert.equal(
    causeLabel(seg({ cause: 'asleep', battery: true }), name),
    'Mac asleep on battery',
  );
  assert.equal(
    causeLabel(seg({ cause: 'asleep', sleep: 'lid' }), name),
    'Mac asleep: lid closed',
  );
  assert.equal(
    causeLabel(seg({ cause: 'spike', target: QWEN }), name),
    'spike move to Qwen3.8 27B',
  );
  assert.equal(
    causeLabel(seg({ cause: 'restore' }), name),
    'restoring the model',
  );
  assert.equal(causeLabel(seg({}), name), 'no recorded cause');
  assert.equal(
    plain(
      causeSentence(
        seg({
          cause: 'switch',
          target: QWEN,
          at: at(19, 31),
          endedBy: { kind: 'switched', at: at(19, 44), model: QWEN },
        }),
        TZ,
        words,
      ),
    ),
    'BloomGauge switched to Qwen3.8 27B at 7:31 PM; loading a model takes a few minutes. Back at 7:44 PM (Qwen3.8 27B ready).',
  );
  assert.equal(
    causeSentence(seg({ cause: 'asleep', wakes: 3, battery: true }), TZ, words),
    'The Mac was asleep or off after running on battery. It woke briefly 3 times without loading a model.',
  );
  assert.equal(
    causeSentence(
      seg({
        cause: 'unknown',
        held: 'BloomGauge already restarted Darkbloom 3 times in the last hour.',
      }),
      TZ,
      words,
    ),
    'Not ready, and nothing BloomGauge recorded explains it. BloomGauge held back a restart: BloomGauge already restarted Darkbloom 3 times in the last hour.',
  );
  assert.equal(
    plain(causeSentence(seg({ cause: 'network', at: at(19, 12) }), TZ, words)),
    'Darkbloom’s network had a problem from 7:12 PM; nothing to fix on this Mac.',
  );
  assert.equal(
    eventLabel(
      {
        kind: 'switching',
        model: GEMMA,
        detail: 'Restoring gemma (provider stopped).',
      },
      name,
    ),
    'Restoring Gemma 4 26B',
  );
  assert.equal(
    eventLabel(
      {
        kind: 'switching',
        model: GEMMA,
        detail: 'Restarting gemma on the same model because work stopped.',
      },
      name,
    ),
    'Restarting Gemma 4 26B',
  );
  assert.equal(
    eventLabel({ kind: 'switched', model: QWEN, detail: '' }, name),
    'Qwen3.8 27B ready',
  );
  assert.equal(
    eventLabel({ kind: 'recovered', model: null, detail: '' }, name),
    'Darkbloom started again',
  );
  assert.equal(
    eventLabel({ kind: 'mystery', model: null, detail: '' }, name),
    'mystery',
  );
});

test('compared with the tile’s typical day (its 50th percentile) and the model’s usual rate', () => {
  const tiers = { steady: 1, green: 2, purple: 3, gold: 4, days: 30 };
  assert.equal(
    dayCompare(1.32, 'complete', tiers, money),
    '34% below this Mac’s typical day ($2.00).',
  );
  assert.equal(
    dayCompare(3, 'complete', tiers, money),
    '50% above this Mac’s typical day ($2.00).',
  );
  assert.equal(
    dayCompare(2.01, 'complete', tiers, money),
    'About the same as this Mac’s typical day ($2.00).',
  );
  assert.equal(
    dayCompare(0.5, 'today', tiers, money),
    '$0.50 so far; a typical full day here is $2.00.',
  );
  assert.match(dayCompare(0.5, 'unknown', tiers, money), /wasn’t recorded/);
  assert.match(dayCompare(1, 'complete', null, money), /after 7 complete days/);
  const [gemma, qwen] = fixture().models;
  assert.equal(rateCompare(gemma, money), 'below its usual $0.11/h');
  assert.equal(rateCompare(qwen, money), 'no usual rate yet');
  assert.equal(rateCompare({ ...gemma, usdPerReadyHour: null }, money), null);
});

test('timeline pieces, ticks and ready time by selection', () => {
  const d = fixture();
  const bar = timelineBar(d);
  assert.equal(bar[0].left, 0);
  assert.ok(Math.abs(bar.reduce((n, p) => n + p.width, 0) - 100) < 1e-9);
  assert.deepEqual(
    timelineTicks(d, 'en-US').map((t) => [t.label, Math.round(t.left)]),
    [
      ['12 AM', 0],
      ['6 AM', 25],
      ['12 PM', 50],
      ['6 PM', 75],
      ['12 AM', 100],
    ],
  );
  // A 25-hour day (clocks go back): the ticks follow local time.
  const fall = Date.UTC(2026, 10, 1, 5) / 1000;
  const long = fixture({
    date: '2026-11-01',
    start: fall,
    end: fall + 25 * 3600,
    to: fall + 25 * 3600,
    through: fall + 25 * 3600,
    segments: [],
    quiet: [],
    events: [],
  });
  assert.deepEqual(
    timelineTicks(long, 'en-US').map((t) => (t.at - fall) / 3600),
    [0, 7, 13, 19, 25],
  );
  assert.deepEqual(
    readyBySelection(d).map((r) => [r.model, Math.round(r.hours * 10) / 10]),
    [
      [GEMMA, 16.9],
      [QWEN, 0.6],
    ],
  );
  assert.equal(partOfDay(at(1), at(3), TZ), 'overnight');
  assert.equal(partOfDay(at(19), at(21), TZ), 'in the evening');
  assert.equal(
    plain(clockRange(at(7, 45), at(8, 50), TZ, 'en-US')),
    '7:45 – 8:50 AM',
  );
  assert.equal(duration(0.5), '30 min');
  assert.equal(duration(2.14), '2 h 8 min');
  assert.equal(duration(12.4), '12 h 24 min');
});

test('the detail covers the last 30 days only', () => {
  const now = new Date(2026, 8, 29, 20);
  assert.equal(dayDetailAvailable('2026-09-29', now), true);
  assert.equal(dayDetailAvailable('2026-08-30', now), true);
  assert.equal(dayDetailAvailable('2026-08-29', now), false);
  assert.equal(dayDetailAvailable('2026-09-30', now), false);
});

test('each day in the tile opens the detail by click or keyboard, and the API route exists', () => {
  const tile = read('components/dashboard/daily-earnings.tsx');
  assert.match(
    tile,
    /<DayDetailDialog[\s\S]*?onClose=\{\(\) => setExplained\(null\)\}/,
  );
  // Cells are real buttons (Enter and Space work) that open the dialog.
  assert.match(
    tile,
    /<button\s+type="button"\s+key=\{day\.date\}[\s\S]*?aria-haspopup="dialog"\s+onClick=\{\(\) => \{\s+setSelected\(day\.date\);\s+setExplained\(day\.date\);/,
  );
  const detail = read('components/dashboard/day-detail.tsx');
  assert.match(
    detail,
    /'\/api\/earnings\/day\?' \+ new URLSearchParams\(\{ date, timezone \}\)/,
  );
  assert.match(
    read('native/collector.py'),
    /if path == '\/api\/earnings\/day':/,
  );
  const css = read('app/globals.css');
  assert.match(
    css,
    /\.day-detail-dialog\[data-slot='dialog-content'\] \{\s+width: min\(640px, calc\(100vw - 32px\)\);/,
  );
  assert.match(css, /@media \(max-width: 680px\) \{\s+\.day-detail-dialog/);
});
