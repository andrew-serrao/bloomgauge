// Renders the day detail (components/dashboard/day-detail.tsx) on the server with
// React, the way the dialog shows it, from a payload shaped like /api/earnings/day.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';

const root = new URL('../', import.meta.url);
const project = fileURLToPath(root);
// The bundler's resolution: '@/…' from the project root, extensionless .ts/.tsx.
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    const local =
      specifier.startsWith('@/') ||
      ((specifier.startsWith('./') || specifier.startsWith('../')) &&
        parent.startsWith(root.href) &&
        !parent.includes('/node_modules/'));
    if (local) {
      const base = specifier.startsWith('@/')
        ? fileURLToPath(new URL(specifier.slice(2), root))
        : fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts', base + '.tsx'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
  load(url, context, next) {
    // A component's own stylesheet (the bundler's job): nothing to run here.
    if (url.startsWith(root.href) && url.endsWith('.css'))
      return { format: 'module', source: '', shortCircuit: true };
    if (
      url.startsWith(root.href) &&
      !url.includes('/node_modules/') &&
      /\.tsx?$/.test(url)
    ) {
      const file = fileURLToPath(url);
      const source = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
        fileName: file,
        compilerOptions: {
          module: ts.ModuleKind.ESNext,
          target: ts.ScriptTarget.ES2022,
          jsx: ts.JsxEmit.ReactJSX,
          verbatimModuleSyntax: false,
        },
      }).outputText;
      return { format: 'module', source, shortCircuit: true };
    }
    return next(url, context);
  },
});

const React = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const { DayDetailView } = await import(
  pathToFileURL(project + 'components/dashboard/day-detail.tsx').href
);

const TZ = 'America/Chicago';
const START = Date.UTC(2026, 8, 26, 5) / 1000;
const at = (h, m = 0) => START + h * 3600 + m * 60;
const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const day = {
  date: '2026-09-26',
  at: START,
  end: START + 86400,
  from: START,
  to: START + 86400,
  usd: 0.79,
  inferenceUsd: 0.51,
  baseUsd: 0.28,
  covered: true,
  status: 'complete',
};
const detail = {
  at: START + 3 * 86400,
  identified: true,
  date: '2026-09-26',
  timezone: TZ,
  start: START,
  end: START + 86400,
  to: START + 86400,
  through: START + 86400,
  today: false,
  status: 'complete',
  covered: true,
  uncoveredHours: 0,
  usd: 0.79,
  inferenceUsd: 0.51,
  baseUsd: 0.28,
  basePeriods: 154,
  otherMacs: false,
  jobs: 4818,
  models: [
    {
      model: GEMMA,
      usd: 0.41,
      jobs: 4439,
      tokens: 396444,
      readyHours: 9.74,
      usdPerReadyHour: 0.0424,
      typicalReadyHours: 500,
      typicalUsdPerReadyHour: 0.1237,
    },
    {
      model: QWEN,
      usd: 0.044,
      jobs: 60,
      tokens: null,
      readyHours: 0.54,
      usdPerReadyHour: 0.0816,
      typicalReadyHours: 2,
      typicalUsdPerReadyHour: null,
    },
  ],
  hours: { ready: 13, dark: 8, asleep: 3 },
  segments: [
    {
      start: at(0),
      end: at(2, 7),
      state: 'ready',
      model: GEMMA,
      jobs: 130,
      usd: 0.03,
    },
    {
      start: at(2, 7),
      end: at(9, 59),
      state: 'dark',
      jobs: 2,
      usd: 0.0001,
      cause: 'idle-unload',
      endedBy: { kind: 'recovered', at: at(9, 58), model: GEMMA },
    },
    {
      start: at(9, 59),
      end: at(20, 33),
      state: 'ready',
      model: GEMMA,
      jobs: 4300,
      usd: 0.38,
    },
    {
      start: at(20, 33),
      end: at(20, 59),
      state: 'ready',
      model: QWEN,
      jobs: 54,
      usd: 0.042,
    },
    {
      start: at(20, 59),
      end: at(24),
      state: 'asleep',
      jobs: 0,
      usd: 0,
      cause: 'asleep',
      sleep: 'lid',
      battery: false,
      wakes: 8,
    },
  ],
  quiet: [],
  excursions: [
    {
      model: QWEN,
      from: GEMMA,
      start: at(20, 33),
      end: at(20, 59),
      usd: 0.042,
      jobs: 54,
      gainUsd: 0.01,
      trial: false,
      endReason: null,
    },
  ],
  events: [
    {
      at: at(9, 58),
      kind: 'recovered',
      model: GEMMA,
      detail: 'Darkbloom’s background service was started again.',
    },
  ],
  eventsTruncated: false,
};
const tiers = { steady: 0.9, green: 1.8, purple: 2.4, gold: 3, days: 30 };
const render = (props) =>
  renderToStaticMarkup(
    React.createElement(DayDetailView, {
      day,
      detail,
      tiers,
      now: new Date(2026, 8, 29, 12),
      ...props,
    }),
  )
    .replace(/[  ]/g, ' ')
    .replace(/&#x27;/g, "'");
const textOf = (html) =>
  html
    .replace(/<[^>]+>/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/\s+/g, ' ');

test('the day detail renders its total, why line, timeline, models and activity', () => {
  const html = render();
  const text = textOf(html);
  assert.match(html, /class="day-detail" data-tone="quiet"/);
  assert.match(
    html,
    /class="day-detail-total earnings-tone" data-tone="quiet">\$0\.79</,
  );
  assert.match(text, /Quiet day/);
  assert.match(text, /\$0\.51 from 4,818 paid jobs \+ \$0\.28 base rewards/);
  assert.match(text, /56% below this Mac’s typical day \(\$1\.80\)/);
  assert.match(
    text,
    /Mostly Gemma 4 26B; 7 h 52 min dark in the morning \(no work for an hour, model unloaded\), 10 h 53 min in all; Qwen 3\.8 27B MTP spike 8:33 – 8:59 PM earned \$0\.042\./,
  );
  // One bar piece and one row per stretch, placed on the whole day.
  assert.equal((html.match(/class="day-timeline-piece /g) ?? []).length, 5);
  assert.match(
    html,
    /class="day-timeline-piece dark" style="left:8\.819\d*%;width:32\.77\d*%"/,
  );
  assert.match(
    text,
    /2:07 – 9:59 AM Dark · 7 h 52 min No paid work for about an hour, so Darkbloom unloaded the model\. Back at 9:58 AM \(Gemma 4 26B restored\)\./,
  );
  assert.match(
    text,
    /8:59 PM – 12:00 AM Asleep · 3 h 1 min The lid was closed, so the Mac slept\. It woke briefly 8 times without loading a model\. By model/,
  );
  assert.match(text, /Back at 9:58 AM \(Gemma 4 26B restored\)\. 9:59 AM/); // no cents on a dark row
  assert.match(
    text,
    /Gemma 4 26B \$0\.41 Paid jobs 4,439 Tokens 396\.4K Ready 9 h 44 min While ready \$0\.042\/h below its usual \$0\.12\/h/,
  );
  assert.match(text, /While ready \$0\.082\/h no usual rate yet/);
  assert.match(text, /Base rewards \$0\.28 Paid for 12 h 50 min of ready time/);
  assert.match(
    text,
    /Spike moves Qwen 3\.8 27B MTP · 8:33 – 8:59 PM Earned \$0\.042 from 54 paid jobs · \+\$0\.010 against staying on Gemma 4 26B/,
  );
  assert.match(text, /What BloomGauge did \(1\) 9:58 AM Gemma 4 26B restored/);
  assert.match(text, /Times in America\/Chicago\./);
  assert.match(
    textOf(
      render({
        detail: {
          ...detail,
          status: 'unknown',
          covered: false,
          uncoveredHours: 2,
        },
      }),
    ),
    /Incomplete record .* Part of this day wasn’t recorded; a typical day here is \$1\.80\..* Credits weren’t recorded for 2 h of this day, so its total may be low\./,
  );
  assert.doesNotMatch(text, /undefined|NaN|null/);
});

test('day 1 reads as a part day, not as an incomplete record', () => {
  const part = {
    ...detail,
    status: 'unknown',
    covered: false,
    uncoveredHours: 9,
  };
  const text = textOf(render({ detail: part, partDay: true }));
  assert.match(text, /Part day/);
  assert.doesNotMatch(text, /Incomplete record/);
  // The same record on any other day keeps its plain words.
  assert.match(textOf(render({ detail: part })), /Incomplete record/);
});

test('loading, errors, old days and a filtered calendar', () => {
  assert.match(textOf(render({ detail: null })), /Loading this day’s details…/);
  assert.match(
    render({ detail: null, error: 'Could not load.' }),
    /role="alert">Could not load\.</,
  );
  const old = textOf(render({ detail: null, now: new Date(2026, 10, 20, 12) }));
  assert.match(old, /Details are kept for the last 30 days/);
  assert.match(old, /\$0\.79/);
  // The calendar's model filter: the tile's number isn't all earnings, so wait for the detail.
  const filtered = textOf(render({ detail: null, filtered: true }));
  assert.match(filtered, /—/);
  assert.doesNotMatch(filtered, /base rewards/);
  assert.match(
    textOf(render({ filtered: true })),
    /all models, whatever the calendar’s filter/,
  );
  // An unknown account: no timeline, a plain reason.
  const anonymous = textOf(
    render({
      detail: { ...detail, identified: false, models: [], segments: [] },
    }),
  );
  assert.match(anonymous, /doesn’t know this Mac’s Darkbloom account yet/);
  assert.doesNotMatch(anonymous, /Timeline/);
});

test('today says how far the day has been read', () => {
  const today = {
    ...detail,
    today: true,
    status: 'today',
    to: at(15),
    through: at(14, 59),
    segments: detail.segments
      .slice(0, 3)
      .map((s) => (s.end > at(14, 59) ? { ...s, end: at(14, 59) } : s)),
    excursions: [],
  };
  const text = textOf(
    render({ day: { ...day, status: 'today' }, detail: today }),
  );
  assert.match(text, /\$0\.79 so far; a typical full day here is \$1\.80\./);
  assert.match(text, /Through 2:59 PM; the rest of today isn’t here yet\./);
});
