// One Load per model on Overview (glossary, Andrew Oct 6; UI review "Two demand readings
// disagree on Overview"): the Pulse showed "Demand 1.3× usual · 135 requests on 376 warm Macs"
// while the Model demand card showed 0.14 requests per warm Mac. Both now take a model's Load
// and its usual from lib/model-load.ts, out of the same shared history.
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
const { loadReading, usualLoad, loadHistoryNow } = await import('./model-load.ts');
const { pulseDemandView } = await import('./earnings-pulse.ts');
const { pressureText } = await import('./pay-zones.ts');
const { timesUsual } = await import('./glossary.ts');
const read = (p) => fs.readFileSync(new URL(p, import.meta.url), 'utf8');

const now = 1_790_000_000; // Sep 2026: no clock change in the week before
const DAY = 86400;
/** A day of 4-minute buckets ending at `now`, the last 10 minutes at `recent`. */
function dayChart(recent, older = { pressure: 0.5, load: 180, warm: 360 }) {
  const chart = [];
  for (let at = now - DAY + 240; at <= now; at += 240)
    chart.push({ at, ...(now - at <= 600 ? recent : older) });
  return chart;
}
/** The same hour on each of the last `days` days at `pressure`, plus other hours at 3. */
function weekChart(pressure, days = 7) {
  const chart = [];
  for (let d = days; d >= 1; d--) {
    chart.push({ at: now - d * DAY, load: 100, pressure, warm: 360 });
    chart.push({ at: now - d * DAY + 6 * 3600, load: 900, pressure: 3, warm: 300 });
  }
  return chart.sort((a, b) => a.at - b.at);
}
const history = (models, extra = {}) => ({
  models: Object.entries(models).map(([id, chart]) => ({ id, averageLoad: 0, chart })),
  bucketSeconds: 240,
  ...extra,
});

test('the Pulse’s Load and ×usual are the Model demand card’s reading, number for number', () => {
  // Andrew's Overview, Oct 6: Gemma at 0.14 per warm Mac, usually 0.28 at this hour.
  // The review's counts: 135 requests and 376 warm Macs network-wide, 0.14 per warm Mac
  // serving the model.
  const day = history({
    gemma: dayChart({ pressure: 0.14, load: 135, warm: 376 }),
    qwen: dayChart({ pressure: 1.2, load: 80, warm: 66 }),
  });
  const week = history({ gemma: weekChart(0.28), qwen: weekChart(0.4) });
  const reading = loadReading(day, week, 'gemma');
  assert.equal(reading.model, 'gemma');
  assert.equal(reading.at, loadHistoryNow(day));
  assert.ok(Math.abs(reading.load - 0.14) < 1e-9);
  assert.equal(reading.requests, 135);
  assert.equal(reading.warm, 376);
  assert.equal(reading.usual, 0.28);
  // The card's row: Load from the reading, its usual tick from the same median.
  const cardLoad = `Load ${pressureText(reading.load)}`;
  // The Pulse: the same reading through pulseDemandView.
  const pulse = pulseDemandView(reading, 4, 1, now + 30);
  assert.equal(`Load ${pressureText(pulse.load)}`, cardLoad);
  assert.equal(cardLoad, 'Load 0.14');
  assert.ok(Math.abs(pulse.ratio - reading.load / reading.usual) < 1e-12);
  assert.equal(timesUsual(pulse.ratio), '0.5× usual');
  // Never the raw counts' ratio (135 ÷ 376 = 0.36), on either card.
  assert.equal(pressureText(135 / 376), '0.36');
  assert.notEqual(pressureText(pulse.load), pressureText(135 / 376));
  // Another model reads its own row, not the serving one's.
  const qwen = loadReading(day, week, 'qwen');
  assert.ok(Math.abs(qwen.load - 1.2) < 1e-9);
  assert.equal(qwen.usual, 0.4);
  // usualLoad is the same median the reading carries.
  assert.equal(usualLoad(day, week, 'gemma'), reading.usual);
  // The history's own end time is "now" when it says so.
  const ended = history(
    { gemma: dayChart({ pressure: 0.14, load: 50, warm: 357 }) },
    { to: now + 120 },
  );
  assert.equal(loadReading(ended, week, 'gemma').at, now);
  assert.equal(loadHistoryNow(ended), now + 120);
});

test('the Manager’s Load now (nowPressure) is the card’s Load when the Mac sends it', () => {
  // The 1.63 consistency audit: the card's bucket mean and the switch rules' 5-minute median
  // could differ by a third. A Mac that sends nowPressure has them read one number.
  const day = history({ gemma: dayChart({ pressure: 0.14, load: 135, warm: 376 }) });
  day.models[0].nowPressure = 0.2;
  const week = history({ gemma: weekChart(0.28) });
  const reading = loadReading(day, week, 'gemma');
  assert.equal(reading.load, 0.2);
  assert.equal(reading.requests, 135); // the counts still come from the newest buckets
  // null: no fresh reading, so the older mean stands rather than a blank card.
  day.models[0].nowPressure = null;
  assert.ok(Math.abs(loadReading(day, week, 'gemma').load - 0.14) < 1e-9);
  delete day.models[0].nowPressure; // an older collector
  assert.ok(Math.abs(loadReading(day, week, 'gemma').load - 0.14) < 1e-9);
});

test('no reading in the last 10 minutes, or too few usual days: neither shows a number', () => {
  const week = history({ gemma: weekChart(0.28) });
  assert.equal(loadReading(null, week, 'gemma'), null);
  assert.equal(loadReading(history({}), week, 'gemma'), null);
  assert.equal(loadReading(history({ gemma: [] }), week, 'gemma'), null);
  assert.equal(loadReading(history({ gemma: dayChart({}) }), week, null), null);
  // Only null pressures recently: no Load.
  const blank = history({
    gemma: [{ at: now - 60, load: 3, pressure: null, warm: 0 }],
  });
  assert.equal(loadReading(blank, week, 'gemma'), null);
  // Two days of history at this hour: no usual, so the Pulse shows Load without ×usual.
  const day = history({ gemma: dayChart({ pressure: 0.14, load: 50, warm: 357 }) });
  const early = loadReading(day, history({ gemma: weekChart(0.28, 2) }), 'gemma');
  assert.equal(early.usual, null);
  const pulse = pulseDemandView(early, 4, 1, now);
  assert.equal(pulse.ratio, null);
  assert.ok(Math.abs(pulse.load - 0.14) < 1e-9);
  assert.equal(usualLoad(null, week, 'gemma'), null);
});

// Redesign pass 2 (spec §4): the Pulse's load line is now on the home's What pays now.
test('both cards read the helper, from the one shared history', () => {
  const pulse = read('../components/dashboard/what-pays-now.tsx');
  const card = read('../components/dashboard/demand-glance.tsx');
  const history = read('../components/dashboard/demand-history.ts');
  // What pays now: the shared history's 24 h and 7 d copies through modelLoadNow = loadReading.
  assert.match(history, /export const modelLoadNow = loadReading;/);
  assert.match(
    pulse,
    /modelLoadNow\(loadDay\.data, loadWeek\.data, loadModel, hourly\)/,
  );
  assert.match(
    pulse,
    /useDemandHistory\(\s*loadModel \? '24h' : null,\s*60000,/,
  );
  assert.match(pulse, /loadModel \? '7d' : null,\s*30 \* 60000,/);
  // The card: the same copies, every row's Load and usual from the helper.
  assert.match(card, /useDemandHistory\('24h', 60000, paused\)/);
  assert.match(card, /useDemandHistory\('7d', 30 \* 60000, paused\)/);
  assert.match(card, /loadReading\(day\.data, week\.data, m\.id, hourly\)/);
  assert.match(card, /pressure: reading\?\.load \?\? null,/);
  assert.match(
    card,
    /usual: reading\s+\? reading\.usual\s+: usualLoad\(day\.data, week\.data, model, hourly\),/,
  );
  // No second reading of its own.
  assert.doesNotMatch(card, /\blatest\(|usualAtHour\(/);
  assert.doesNotMatch(pulse, /\blatest\(|usualAtHour\(|pulse\?\.demand\b/);
});

// Andrew, Oct 6 22:1x: Qwen 3.6's spike had fallen to <0.1 on the graph, but the card still read
// "Load 0.39 … in its good zone for 4 min": "now" was the mean of the last 10 minutes.
test('Load now follows a fading spike within 3 minutes; the 10-minute mean only names the trend', async () => {
  const { NOW_SECONDS, MEAN_SECONDS, loadTrend } = await import('./model-load.ts');
  const { latest, stableZone } = await import('./pay-zones.ts');
  assert.equal(NOW_SECONDS, 180);
  assert.equal(MEAN_SECONDS, 600);
  // Other callers (switch rules) keep latest()'s own 10-minute default.
  assert.match(read('./pay-zones.ts'), /export function latest\([\s\S]*?seconds = 600,\s*\)/);
  // A spike at 1.5 fades to 0.1 over 8 minutes; 30-second samples.
  const fadeStart = now - 3 * 60 - 8 * 60;
  const drop = fadeStart + 8 * 60; // 0.1 from here on
  const value = (t) =>
    t < fadeStart ? 1.5 : t >= drop ? 0.1 : 1.5 - (1.4 * (t - fadeStart)) / 480;
  const samples = (end) => {
    const out = [];
    for (let t = end - 2 * 3600; t <= end; t += 30)
      out.push({ at: t, pressure: value(t), load: value(t) * 100, warm: 100 });
    return out;
  };
  const at3 = drop + 180;
  // Fine history (30 s apart, two or more points in 3 minutes): the mean of those minutes.
  const fine = history({ qwen: samples(at3) }, { to: at3 });
  const r = loadReading(fine, null, 'qwen');
  assert.ok(r.load <= 0.2, `fine: ${r.load}`);
  assert.ok(latest(fine.models[0].chart).pressure > 0.2, 'the old 10-minute mean lagged');
  assert.equal(r.trend, 'falling');
  // The day history Model demand reads: 4-minute buckets (native/model_demand.py), the newest
  // still filling. Whatever the buckets' alignment, the reading is down within 3 minutes.
  for (let offset = 0; offset < 240; offset += 30) {
    const buckets = new Map();
    for (const s of samples(at3)) {
      const start = Math.floor((s.at - offset) / 240) * 240 + offset;
      const b = buckets.get(start) ?? [];
      b.push(s);
      buckets.set(start, b);
    }
    const chart = [...buckets]
      .sort((a, b) => a[0] - b[0])
      .map(([start, list]) => {
        const mean = (k) => list.reduce((x, p) => x + p[k], 0) / list.length;
        return { at: start, pressure: mean('pressure'), load: mean('load'), warm: mean('warm') };
      });
    const day = history({ qwen: chart }, { to: at3 });
    const reading = loadReading(day, null, 'qwen');
    assert.ok(reading.load <= 0.2, `offset ${offset}: ${reading.load}`);
  }
  // The card's zone walk ends on the reading now, so a faded spike can't claim
  // "good for 4 min" from the 10-minute mean (the screenshot's case, 4-minute buckets).
  const zones = { kind: 'zones', fair: 0.1, good: 0.3, great: 1, top: null, source: 'own', cell: null };
  const chart = [
    ...Array.from({ length: 20 }, (_, i) => ({ at: now - (25 - i) * 240, pressure: 0.05, load: 5, warm: 100 })),
    { at: now - 5 * 240, pressure: 1.5, load: 150, warm: 100 },
    { at: now - 4 * 240, pressure: 1.5, load: 150, warm: 100 },
    { at: now - 3 * 240, pressure: 1.5, load: 150, warm: 100 },
    { at: now - 2 * 240, pressure: 1.0, load: 100, warm: 100 },
    { at: now - 240, pressure: 0.5, load: 50, warm: 100 },
    { at: now, pressure: 0.08, load: 8, warm: 100 },
  ];
  const walk = (load) => stableZone([...chart, { at: now, pressure: load }], zones, 240);
  const old = latest(chart).pressure; // 0.53: the 10-minute mean
  assert.deepEqual(walk(old), { zone: 'good', minutes: 4 }); // what the card used to say
  const card = loadReading(history({ qwen: chart }), null, 'qwen');
  assert.equal(card.load, 0.08);
  assert.equal(walk(card.load).zone, 'quiet');
  assert.equal(card.trend, 'falling');
  // One word, only for a real swing: under half or over twice the mean, and not near zero.
  assert.equal(loadTrend(0.08, 0.53), 'falling');
  assert.equal(loadTrend(1.5, 0.57), 'rising');
  assert.equal(loadTrend(0.3, 0.4), null);
  assert.equal(loadTrend(0.02, 0.06), null);
  assert.equal(loadTrend(Number.NaN, 0.4), null);
  // The card's row says it after the Load: "Load 0.08 falling".
  assert.match(read('../components/dashboard/demand-glance.tsx'), /trend: reading\?\.trend \?\? null,/);
});

// User enablement, Oct 16: "× usual" at minute 1, not day 2. A Mac's own history has the usual at
// this hour only after a day or two; the network's hourly series (the hosted file's last 168
// hours, the same demand) has it at once. Both cards read it through the same helper, so the
// Pulse and the Model demand card still show one baseline.
const { readHourlyLoads } = await import('./usual-range.ts');
const { hasOwnWeek, networkUsual, OWN_USUAL_SECONDS, usualLoadFrom } =
  await import('./model-load.ts');
const { pulseLoadTitle } = await import('./earnings-pulse.ts');

const FIXTURE = JSON.parse(
  fs.readFileSync(
    new URL('../native/network_view_m5pro_fixture.json', import.meta.url),
    'utf8',
  ),
);
function inZone(zone, fn) {
  const before = process.env.TZ;
  process.env.TZ = zone;
  try {
    return fn();
  } finally {
    if (before === undefined) delete process.env.TZ;
    else process.env.TZ = before;
  }
}
const median = (values) => {
  const v = [...values].sort((a, b) => a - b);
  return v.length % 2
    ? v[v.length >> 1]
    : (v[v.length / 2 - 1] + v[v.length / 2]) / 2;
};
const slotOf = (t) => Math.floor(t / 3600) * 3600;
/** The network's series for `now`: 168 hours and the one in progress; `value(at)` per slot. */
function hourlyFor(model, value, at = now) {
  const start = slotOf(at) - 168 * 3600;
  return {
    start,
    models: {
      [model]: Array.from({ length: 169 }, (_, i) => value(start + i * 3600)),
    },
  };
}
/** 0.5 in the slot `now` is in, on each of the last days; 3 in every other hour. */
const sameSlot = (at) => ((slotOf(now) - at) % DAY === 0 ? 0.5 : 3);

test('the network’s usual is the median of the same hour on the last 7 days, in any time zone', () => {
  const loads = readHourlyLoads(FIXTURE.view);
  const view = FIXTURE.view;
  const slot = slotOf(view.at);
  for (const model of view.models) {
    const series = model.pressure;
    // The same slot on each of the last days, taken by hand from the real file.
    const values = [];
    for (let k = 1; k <= 7; k++) {
      const i = (slot - k * DAY - view.start) / 3600;
      if (i >= 0 && series[i] != null) values.push(series[i]);
    }
    const expected = values.length >= 3 ? median(values) : null;
    for (const zone of [
      'UTC',
      'America/New_York',
      'Asia/Kolkata',
      'Asia/Kathmandu',
      'Australia/Lord_Howe',
    ])
      assert.equal(
        inZone(zone, () => networkUsual(loads, model.id, view.at)),
        expected,
        `${model.id} ${zone}`,
      );
    assert.ok(expected != null, model.id);
  }
  // Any minute of the hour reads the same hour, even in a half-hour time zone.
  inZone('Asia/Kolkata', () => {
    const gemma = 'gemma-4-26b-qat-4bit';
    const first = networkUsual(loads, gemma, slot);
    for (const minute of [0, 1, 29, 30, 31, 59])
      assert.equal(
        networkUsual(loads, gemma, slot + minute * 60 + 30),
        first,
        `:${minute}`,
      );
  });
  // The hour in progress is never part of its own usual; fewer than 3 hours, an unknown
  // model, no series or a bad clock give none.
  const loadsNow = hourlyFor('m', (at) => (at === slotOf(now) ? 99 : 0.5));
  assert.equal(networkUsual(loadsNow, 'm', now), 0.5);
  const two = {
    start: slotOf(now) - 2 * DAY,
    models: { m: Array.from({ length: 49 }, () => 1) },
  };
  assert.equal(networkUsual(two, 'm', now), null);
  assert.equal(networkUsual(loadsNow, 'other', now), null);
  assert.equal(networkUsual(null, 'm', now), null);
  assert.equal(networkUsual(loadsNow, 'm', Number.NaN), null);
});

test('the network’s usual reads the same clock hour across a clock change', () => {
  // New York, Nov 1 2026 at 2 AM: 5 PM is 21:00 UTC before it and 22:00 UTC after it. Each hour's
  // value is its New York hour of day, so only the 5 PM hours can make the usual 17.
  const at = Date.parse('2026-11-03T22:10:00Z') / 1000;
  inZone('America/New_York', () => {
    const hourOf = (t) =>
      Number(
        new Intl.DateTimeFormat('en-US', {
          timeZone: 'America/New_York',
          hour: 'numeric',
          hourCycle: 'h23',
        }).format(t * 1000),
      );
    const start = slotOf(at) - 168 * 3600;
    const loads = {
      start,
      models: {
        m: Array.from({ length: 169 }, (_, i) => hourOf(start + i * 3600)),
      },
    };
    assert.equal(hourOf(at), 17);
    assert.equal(networkUsual(loads, 'm', at), 17);
  });
});

test('before a week of its own readings the usual comes from the network, from then on from the Mac', () => {
  const day = history({
    gemma: dayChart({ pressure: 0.14, load: 50, warm: 357 }),
  });
  const hourly = hourlyFor('gemma', sameSlot);
  const shortWeek = (days) =>
    history(
      { gemma: weekChart(0.28, days) },
      { coverageStart: now - days * DAY },
    );
  // Minute 1: no days of its own, and the network's week answers.
  const first = usualLoadFrom(day, null, 'gemma', hourly);
  assert.deepEqual(first, { value: 0.5, from: 'network' });
  const reading = loadReading(day, null, 'gemma', hourly);
  assert.equal(reading.usual, 0.5);
  assert.equal(reading.usualFrom, 'network');
  // Day 2 (two same-hour days: its own has too few readings): still the network's week.
  assert.equal(loadReading(day, shortWeek(2), 'gemma').usual, null);
  assert.equal(loadReading(day, shortWeek(2), 'gemma', hourly).usual, 0.5);
  // Day 5, own readings present: the network's week is the better week, so it comes first.
  assert.deepEqual(usualLoadFrom(day, shortWeek(5), 'gemma', hourly), {
    value: 0.5,
    from: 'network',
  });
  // Without the network's series, as before: its own readings, or none.
  assert.deepEqual(usualLoadFrom(day, shortWeek(5), 'gemma'), {
    value: 0.28,
    from: 'own',
  });
  assert.equal(usualLoadFrom(day, shortWeek(2), 'gemma'), null);
  assert.equal(usualLoad(day, shortWeek(2), 'gemma'), null);
  // A week of its own: nothing changes for it; the network's series is not consulted.
  const grown = history(
    { gemma: weekChart(0.28) },
    { coverageStart: now - 8 * DAY },
  );
  assert.deepEqual(usualLoadFrom(day, grown, 'gemma', hourly), {
    value: 0.28,
    from: 'own',
  });
  assert.equal(loadReading(day, grown, 'gemma', hourly).usualFrom, 'own');
  assert.equal(
    usualLoad(day, grown, 'gemma', hourly),
    usualLoad(day, grown, 'gemma'),
  );
  // ...unless its own week has no usual at this hour (a Mac that was off then): the network fills in.
  const gap = history(
    { gemma: weekChart(0.28, 2) },
    { coverageStart: now - 8 * DAY },
  );
  assert.deepEqual(usualLoadFrom(day, gap, 'gemma', hourly), {
    value: 0.5,
    from: 'network',
  });
  // The network has too few hours for this model (a new one) or none: the Mac's own stands in.
  const thin = {
    start: hourly.start,
    models: { gemma: hourly.models.gemma.map((v, i) => (i < 150 ? null : v)) },
  };
  assert.deepEqual(usualLoadFrom(day, shortWeek(5), 'gemma', thin), {
    value: 0.28,
    from: 'own',
  });
  assert.equal(usualLoadFrom(day, shortWeek(2), 'gemma', thin), null);
  assert.deepEqual(
    usualLoadFrom(day, shortWeek(5), 'gemma', { start: 0, models: {} }),
    {
      value: 0.28,
      from: 'own',
    },
  );
  assert.equal(usualLoadFrom(null, shortWeek(5), 'gemma', hourly), null);
  // The Pulse's line at minute 1: "Load 0.14 · 0.3× usual" instead of "Load 0.14".
  const pulse = pulseDemandView(reading, 4, 1, now);
  assert.equal(timesUsual(pulse.ratio), '0.3× usual');
  assert.ok(Math.abs(pulse.fraction - 0.28 / 4) < 1e-12);
});

test('a week of its own readings starts an hour short of seven days, and only a known start counts', () => {
  const day = history({ gemma: dayChart({}) });
  const week = (coverageStart) => history({}, { coverageStart });
  assert.equal(OWN_USUAL_SECONDS, 7 * DAY - 3600);
  assert.equal(hasOwnWeek(day, week(now - OWN_USUAL_SECONDS)), true);
  assert.equal(hasOwnWeek(day, week(now - OWN_USUAL_SECONDS + 1)), false);
  assert.equal(hasOwnWeek(day, week(now - 60 * DAY)), true);
  for (const bad of [undefined, null, Number.NaN])
    assert.equal(hasOwnWeek(day, week(bad)), false);
  assert.equal(hasOwnWeek(day, null), false);
  assert.equal(hasOwnWeek(null, week(now - 60 * DAY)), false);
});

test('the load line and the card read the network’s week through the same helper, and name it on hover', () => {
  const pulse = read('../components/dashboard/what-pays-now.tsx');
  const card = read('../components/dashboard/demand-glance.tsx');
  const hook = read('../components/dashboard/use-hourly-loads.ts');
  // The Pulse reads the same series the card does (the hook shares the one request) and takes
  // its Load and usual from the same helper, with it.
  assert.match(pulse, /const hourly = useHourlyLoads\(paused, loadOn\);/);
  assert.match(
    pulse,
    /modelLoadNow\(loadDay\.data, loadWeek\.data, loadModel, hourly\)/,
  );
  // The hover: Load's own words, without the old Pulse arc's sentence (the line has no arc).
  assert.match(pulse, /title=\{loadTitle\(loadNow\?\.usualFrom\)\}/);
  assert.match(
    pulse,
    /const loadTitle = \(from\?: 'own' \| 'network' \| null\) =>\s+pulseLoadTitle\(from\)\.replace\(\/ Outer arc: \[\^\.\]\*\\\.\$\/, ''\);/,
  );
  assert.equal(
    pulseLoadTitle('own').replace(/ Outer arc: [^.]*\.$/, ''),
    'Requests per warm Mac for this model now (the last few minutes), as on Model demand, against its usual at this hour over the last 7 days.',
  );
  // The card always has it (its usual range), and now reads its usual from it too.
  assert.match(card, /const hourly = useHourlyLoads\(paused\);/);
  // The hook reads nothing unless asked, and asks again soon while a new install has no file.
  assert.match(hook, /enabled = true,/);
  assert.match(
    hook,
    /if \(!enabled \|\| !active \|\| !visible \|\| \(paused && have\)\) return;/,
  );
  assert.match(
    hook,
    /forgetShared\('\/api\/network\/view'\);\s+if \(!have && \+\+waiting <= WAITING_RETRIES\) delay = RETRY_MS;/,
  );
  assert.match(hook, /const WAITING_RETRIES = 10;/);
  // The hover says which, in words that stay true: the number is the model's demand either way.
  const own = pulseLoadTitle('own');
  const network = pulseLoadTitle('network');
  assert.equal(pulseLoadTitle(null), own);
  assert.equal(pulseLoadTitle(undefined), own);
  assert.match(
    own,
    /against its usual at this hour over the last 7 days\. Outer arc: 0 to 4× usual\.$/,
  );
  assert.match(
    network,
    /over the last 7 days, from the network’s hourly counters until this Mac has a week of its own readings\. Outer arc: 0 to 4× usual\.$/,
  );
});
