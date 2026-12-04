import assert from 'node:assert/strict';
import test from 'node:test';
import fs from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './cumulative-earnings' ||
        specifier === './earnings-coverage' ||
        specifier === './model-earnings'
        ? `${specifier}.ts`
        : specifier,
      context,
    );
  },
});
const {
  hourTooltipTitle,
  overviewHourlyBars,
  overviewHourlyLabel,
  readOverviewHourlyWindow,
  withHourProjection,
} = await import('./hourly-earnings.ts');
const read = (relative) =>
  fs.readFileSync(new URL(relative, import.meta.url), 'utf8');

const hourStart = 1_790_564_400;
const at = hourStart + 1200;
const hour = (offset, categories) => ({
  at: hourStart - offset * 3600,
  usd: Object.values(categories).reduce((a, b) => a + b, 0),
  jobs: 1,
  categories,
});
const monitor = (hours) => ({
  hours,
  observedAt: at - 5,
  updatedAt: at - 5,
  coverageStartedAt: hourStart - 40 * 3600,
  coverageIntervals: [],
  gaps: 0,
});
const forecast = (status = 'ready') => ({
  hourStart,
  hourEnd: hourStart + 3600,
  earnings: { status, actual: 0.01, additional: 0.02 },
});
const history = [
  hour(20, { gemma: 0.03 }),
  hour(11, { gemma: 0.02, base_reward: 0.01 }),
  hour(1, { qwen: 0.04 }),
  hour(0, { gemma: 0.004, base_reward: 0.006 }),
];

test('the current hour carries the estimated remainder on top of its confirmed amount', () => {
  const bars = overviewHourlyBars(monitor(history), forecast(), at, 12);
  assert.deepEqual(
    bars.rows.map((r) => r.at),
    [hourStart - 11 * 3600, hourStart - 3600, hourStart],
  );
  const now = bars.rows.at(-1);
  assert.equal(now.projected, 0.02);
  assert.ok(Math.abs(now.usd - 0.01) < 1e-9);
  assert.equal(
    bars.rows.slice(0, -1).every((r) => r.projected === null),
    true,
  );
  assert.deepEqual(bars.current, {
    at: hourStart,
    confirmed: now.usd,
    remaining: 0.02,
    projected: now.usd + 0.02,
  });
  // The axis leaves room for the estimate, not only confirmed bars.
  assert.ok(Math.abs(bars.axisMaximum - 0.04) < 1e-9);
  assert.deepEqual(bars.domain, [
    hourStart - 11 * 3600 - 1800,
    hourStart + 1800,
  ]);
});

test('24 h reaches further back and stacks each hour by model, largest first', () => {
  const bars = overviewHourlyBars(monitor(history), forecast(), at, 24);
  assert.equal(bars.rows.length, 4);
  assert.deepEqual(
    bars.series.map((s) => s.model),
    ['gemma', 'qwen', 'base_reward'],
  );
  const gemma = bars.series[0].key;
  assert.equal(bars.rows[0].byModel[gemma], 0.03);
  assert.ok(Math.abs(bars.total - 0.11) < 1e-9);
});

test('no ready forecast means confirmed bars only', () => {
  for (const f of [undefined, forecast('unavailable')]) {
    const bars = overviewHourlyBars(monitor(history), f, at, 12);
    assert.equal(
      bars.rows.every((r) => r.projected === null),
      true,
    );
    assert.equal(bars.current, null);
  }
});

test('a current hour with no recorded row yet still gets its estimate bar', () => {
  const rows = withHourProjection([], forecast(), true);
  assert.equal(rows.length, 1);
  assert.equal(rows[0].at, hourStart);
  assert.equal(rows[0].usd, 0.01);
  assert.equal(rows[0].projected, 0.02);
  assert.deepEqual(withHourProjection([], forecast(), false), []);
  const empty = overviewHourlyBars(undefined, undefined, at, 12);
  assert.deepEqual(empty.rows, []);
  assert.equal(empty.current, null);
});

test('the saved window defaults to 12 h and accepts 1 h to 7 days', () => {
  assert.equal(readOverviewHourlyWindow(null), 12);
  // Old saved values (6 h … 7 days) keep working; 1 h and 3 h are new.
  for (const h of [1, 3, 6, 12, 24, 72, 168])
    assert.equal(readOverviewHourlyWindow(String(h)), h);
  for (const raw of ['48', 'abc', '', '0', '2', '1.0', ' 1', '5'])
    assert.equal(readOverviewHourlyWindow(raw), 12);
  assert.deepEqual(
    [1, 3, 6, 24, 72, 168].map((h) => overviewHourlyLabel(h)),
    ['1 h', '3 h', '6 h', '24 h', '3 days', '7 days'],
  );
  assert.deepEqual(
    [1, 3, 6, 24, 72, 168].map((h) => overviewHourlyLabel(h, true)),
    ['1h', '3h', '6h', '24h', '3d', '7d'],
  );
});

test('a 7-day window totals every clock hour it touches', () => {
  const hours = Array.from({ length: 200 }, (_, i) => hour(i, { gemma: 0.1 }));
  const week = overviewHourlyBars(
    { ...monitor(hours), coverageStartedAt: hourStart - 300 * 3600 },
    undefined,
    at,
    168,
  );
  // 168 h back from 20 min into this hour touches 169 clock hours.
  assert.equal(week.rows.length, 169);
  assert.ok(Math.abs(week.total - 16.9) < 1e-9);
});

test('a gap inside the window makes the total "at least", with the missing time', () => {
  // Quit from 18 h to 1 h ago: the money in between was never recorded (Oct 26, JMe).
  const gapped = {
    ...monitor(history),
    coverageIntervals: [{ start: at - 18 * 3600, end: at - 3600 }],
    gaps: 1,
  };
  const day = overviewHourlyBars(gapped, undefined, at, 24);
  assert.equal(day.coverage.partial, true);
  assert.equal(day.coverage.missingSeconds, 17 * 3600);
  // The total is still exactly what was recorded: only its reading changes.
  assert.ok(Math.abs(day.total - 0.11) < 1e-9);
  // A shorter window counts only the part of the gap inside it.
  const six = overviewHourlyBars(gapped, undefined, at, 6);
  assert.equal(six.coverage.missingSeconds, 5 * 3600);
  assert.equal(six.coverage.partial, true);
  // A window the gap doesn't touch is complete.
  const hour = overviewHourlyBars(gapped, undefined, at, 1);
  assert.equal(hour.coverage.missingSeconds, 0);
  assert.equal(hour.coverage.partial, false);
});

test('a gap with its lifetime amount adds it to a window that holds the whole gap', () => {
  // The same 17 h quit, but the lifetime total says $6.02 was earned in it (native/earnings_gaps.py).
  const gap = { start: at - 18 * 3600, end: at - 3600, usd: 6.02 };
  const recovered = { ...monitor(history), coverageIntervals: [gap], gaps: 1 };
  const day = overviewHourlyBars(recovered, undefined, at, 24);
  assert.equal(day.coverage.partial, false);
  assert.equal(day.coverage.missingSeconds, 0);
  assert.equal(day.coverage.recoveredUsd, 6.02);
  assert.equal(day.coverage.recoveredSeconds, 17 * 3600);
  // The bars' own total stays what was recorded: the amount has no hour to be drawn in.
  assert.ok(Math.abs(day.total - 0.11) < 1e-9);
  // A window that cuts the gap can't say how much of the amount fell inside it.
  const six = overviewHourlyBars(recovered, undefined, at, 6);
  assert.equal(six.coverage.recoveredUsd, 0);
  assert.equal(six.coverage.missingSeconds, 5 * 3600);
  assert.equal(six.coverage.partial, true);
});

test('no gap list, or a bare gap count without places, leaves the total exact', () => {
  assert.equal(
    overviewHourlyBars(monitor(history), undefined, at, 24).coverage.partial,
    false,
  );
  // A count with no intervals can't say where the gap is (and keeps the Earnings chart
  // hatched hour after hour: history.save_monitor keeps the highest count): not read here.
  const counted = { ...monitor(history), gaps: 3, coverageIntervals: [] };
  assert.equal(
    overviewHourlyBars(counted, undefined, at, 24).coverage.partial,
    false,
  );
  assert.equal(
    overviewHourlyBars(undefined, undefined, at, 24).coverage.partial,
    false,
  );
});

test('the Pulse total and Earnings detail read "≥ $X*" with the note when time is missing', () => {
  const bars = read('../components/dashboard/pulse-hourly-bars.tsx');
  assert.match(
    bars,
    /partial \? '≥ ' : ''\}\$\{money\(shownTotal\)\}\$\{partial \? '\*' : ''/,
  );
  assert.match(
    bars,
    /partialTotalNote\(\s*bars\.coverage!\.missingSeconds,\s*`the last \$\{overviewHourlyLabel\(windowHours\)\}`/,
  );
  // Only a total that is shown can be "at least": the dash and "No earnings" stay as they are.
  assert.match(
    bars,
    /!!bars\.coverage\?\.partial && !!\(short \? fine\?\.recorded : monitor\)/,
  );
  assert.match(bars, /PARTIAL_TOTAL_DETAIL/);
  const charts = read('../components/dashboard/widgets.tsx');
  assert.match(
    charts,
    /partialTotal \? '≥ ' : ''\}\$\{money\(shownUsd\)\}\$\{partialTotal \? '\*' : ''/,
  );
  assert.match(
    charts,
    /partialTotalNote\(coverage\.missingSeconds, 'this period'\)/,
  );
  // The per-hour rate keeps its own gap rule (a dash), so it carries no asterisk.
  assert.match(charts, /partialTotal && metric !== 'perHour'/);
  const css = read('../app/globals.css');
  assert.match(
    css,
    /\.pulse-hourly-partial \{[^}]*color: var\(--muted-foreground\)/,
  );
});

test('the recovered amount joins the Pulse and Earnings detail totals with its note, and never one model’s', () => {
  const bars = read('../components/dashboard/pulse-hourly-bars.tsx');
  assert.match(
    bars,
    /const shownTotal = bars\.total \+ \(recovered \? bars\.coverage!\.recoveredUsd : 0\)/,
  );
  // Only the hourly views: the 1 h and 3 h bars come from another report and recover nothing.
  assert.match(
    bars,
    /!short && !!monitor && !!bars\.coverage && hasRecovered\(bars\.coverage\)/,
  );
  assert.match(
    bars,
    /recoveredTotalNote\(\s*money\(bars\.coverage!\.recoveredUsd\),\s*bars\.coverage!\.recoveredSeconds,?\s*\)/,
  );
  assert.match(bars, /RECOVERED_TOTAL_DETAIL/);
  const charts = read('../components/dashboard/widgets.tsx');
  // A total filtered to one model can't take an amount that belongs to no model.
  assert.match(charts, /m\?\.coverageIntervals,\s*!filtered,\s*\);/);
  assert.match(
    charts,
    /const recoveredTotal = !!m && metric !== 'perHour' && hasRecovered\(coverage\)/,
  );
  assert.match(
    charts,
    /const shownUsd = total\.usd \+ \(recoveredTotal \? coverage\.recoveredUsd : 0\)/,
  );
  // The job count has no recovered part: with money added it reads "at least".
  assert.match(
    charts,
    /partialTotal \|\| recoveredTotal \? '≥ ' : ''\}\$\{num\(total\.jobs\)\} jobs/,
  );
  assert.match(charts, /RECOVERED_TOTAL_DETAIL/);
});

test('the hourly bars sit beside the Pulse gauges and in Earnings detail; End of day beside the total', () => {
  const pulse = read('../components/dashboard/earnings-pulse.tsx');
  // One graph: the 2-minute bars and pace views live in Charts (Andrew, Sep 28).
  assert.doesNotMatch(pulse, /PulseTrend/);
  // 1.62.1: the Dollars per hour bars are back on the home Pulse (JMe, Oct 21: the 1.62 polish
  // removal read as a lost earnings plot); today's outlook sits beside the total.
  assert.match(
    pulse,
    /<div className="pulse-layout with-hourly">[\s\S]*<PulseHourlyBars[\s\S]*today=\{\s*<PulseDayOutlook[\s\S]*?\/>\s*\}\s*\/>\s*<\/div>/,
  );
  assert.doesNotMatch(pulse, /is-single|pulse-day-outlook-row/);
  const outlook = read('../components/dashboard/pulse-day-outlook.tsx');
  assert.match(outlook, /dayOutlook\(/);
  assert.match(outlook, /earningsTone\(outlook\.total, 24, tiers\)/);
  assert.match(outlook, /data-dashboard-widget="daily"/);
  assert.doesNotMatch(outlook, /#[0-9a-fA-F]{3,8}\b/);
  const page = read('../app/page.tsx');
  assert.match(page, /<EarningsPulse[^>]*?monitor=\{data\?\.monitor\}/);
  // Earnings detail keeps its hourly chart.
  assert.match(
    page,
    /<AppScreen name="charts">[\s\S]*?<EarningsPanel\s+m=\{data\?\.monitor\}/,
  );
  const charts = read('../components/dashboard/widgets.tsx');
  assert.match(charts, /withHourProjection\(\s*hours,\s*earningsForecast,/);
  const bars = read('../components/dashboard/pulse-hourly-bars.tsx');
  assert.match(bars, /localStorage\.getItem\(overviewHourlyKey\)/);
  assert.match(bars, /dataKey="projected"/);
  // Theme tokens only, so the light theme restyles it.
  assert.doesNotMatch(bars, /#[0-9a-fA-F]{3,8}\b/);
  const css = read('../app/globals.css');
  const block = css.slice(css.indexOf('.pulse-hourly {'));
  assert.match(block, /@container pulse-card/);
  assert.doesNotMatch(
    block.slice(0, block.indexOf('@media (max-width: 680px)') + 200),
    /#[0-9a-fA-F]{3,8}\b/,
  );
});

// The hover title of an hourly dollar bar carries the hour's total after the time.
const fmt = (n) => `$${n.toFixed(2)}`;
const TIME = '10/3/2026, 8:00 PM';

test('a finished hour says its total after the time as Actual', () => {
  const row = { at: hourStart - 3600, usd: 0.37, projected: null };
  assert.equal(
    hourTooltipTitle(TIME, row, at, fmt),
    '10/3/2026, 8:00 PM ($0.37 Actual)',
  );
  // A bar stacks signed amounts: the total is the hour's net.
  assert.equal(
    hourTooltipTitle(TIME, { ...row, usd: -0.05 }, at, (n) => String(n)),
    '10/3/2026, 8:00 PM (-0.05 Actual)',
  );
});

test('a finished hour with a coverage gap has no total: a part-hour is not Actual', () => {
  const row = { at: hourStart - 3600, usd: 0.05, projected: null, rateComplete: false };
  assert.equal(hourTooltipTitle(TIME, row, at, fmt), TIME);
});

test('an hour with nothing earned is $0.00 Actual, not blank', () => {
  const row = { at: hourStart - 3600, usd: 0, projected: null };
  assert.equal(
    hourTooltipTitle(TIME, row, at, fmt),
    '10/3/2026, 8:00 PM ($0.00 Actual)',
  );
});

test('the current hour says Est. with the hour-end figure the chart already draws', () => {
  const bars = overviewHourlyBars(monitor(history), forecast(), at, 12);
  const row = bars.rows.at(-1);
  assert.equal(row.at, hourStart);
  // The legend's "hour end ≈" and this title are one number: confirmed so far + the estimated rest.
  assert.ok(Math.abs(bars.current.projected - 0.03) < 1e-9);
  assert.equal(
    hourTooltipTitle(TIME, row, at, fmt),
    `${TIME} (${fmt(bars.current.projected)} Est.)`,
  );
  assert.equal(hourTooltipTitle(TIME, row, at, fmt), `${TIME} ($0.03 Est.)`);
  // The finished hours beside it say Actual.
  assert.equal(
    hourTooltipTitle(TIME, bars.rows[1], at, fmt),
    `${TIME} ($0.04 Actual)`,
  );
  // A current hour whose estimate is only the dashed bar on a new row still reads Est.
  const bare = withHourProjection([], forecast(), true)[0];
  assert.equal(hourTooltipTitle(TIME, bare, at, fmt), `${TIME} ($0.03 Est.)`);
});

test('the current hour with no estimate yet shows no total rather than a partial one called Actual', () => {
  const bars = overviewHourlyBars(
    monitor(history),
    forecast('unavailable'),
    at,
    12,
  );
  const row = bars.rows.find((r) => r.at === hourStart);
  assert.equal(row.projected, null);
  assert.equal(hourTooltipTitle(TIME, row, at, fmt), TIME);
  // The same row once the hour has ended is a finished hour.
  assert.equal(
    hourTooltipTitle(TIME, row, hourStart + 3600, fmt),
    `${TIME} ($0.01 Actual)`,
  );
});

test('missing data leaves the time alone', () => {
  for (const row of [
    undefined,
    null,
    {},
    { at: hourStart - 3600 },
    { at: hourStart - 3600, usd: null, projected: null },
    { at: hourStart - 3600, usd: Number.NaN },
    { at: hourStart - 3600, usd: '0.37' },
    { at: hourStart, usd: null, projected: 0.02 },
    { at: hourStart, usd: Number.POSITIVE_INFINITY, projected: 0.02 },
  ])
    assert.equal(
      hourTooltipTitle(TIME, row, at, fmt),
      TIME,
      JSON.stringify(row),
    );
  // A projection that isn't a number is no estimate: the hour is still running.
  assert.equal(
    hourTooltipTitle(
      TIME,
      { at: hourStart, usd: 0.01, projected: Number.NaN },
      at,
      fmt,
    ),
    TIME,
  );
});

test('both hourly dollar charts put the total in the hover title with the app money format', () => {
  const charts = read('../components/dashboard/widgets.tsx');
  assert.match(
    charts,
    /hourTooltipTitle\(\s*time,\s*payload\?\.\[0\]\?\.payload,\s*at,\s*money,?\s*\)/,
  );
  assert.match(charts, /metric === 'usd'/);
  const bars = read('../components/dashboard/pulse-hourly-bars.tsx');
  assert.match(
    bars,
    /hourTooltipTitle\(\s*time,\s*payload\?\.\[0\]\?\.payload,\s*now,\s*money,?\s*\)/,
  );
  // The 5-minute bars keep their own title: their total is not an hour's.
  assert.match(bars, /if \(short && row\) return shortBarLabel\(row\)/);
});
