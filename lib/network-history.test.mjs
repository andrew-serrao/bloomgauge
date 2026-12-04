import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './macs-like-yours' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const {
  DAY_MIN_BUCKETS,
  demandProfile,
  hourText,
  NETWORK_HISTORY_LABEL,
  PROFILE_MIN_DAYS,
  readDemandChart,
  thinHistory,
} = await import('./network-history.ts');

// UTC clock for the test: hour of day and date from the timestamp.
const hourOf = (at) => new Date(at * 1000).getUTCHours();
const dayOf = (at) => {
  const d = new Date(at * 1000);
  d.setUTCHours(0, 0, 0, 0);
  return { key: d.toISOString().slice(0, 10), at: d.getTime() / 1000 };
};
const DAY = 86400;
const now = Date.UTC(2026, 9, 3, 15, 30) / 1000;
const step = 3600;
// Hourly buckets for `days` days: pressure 1.0 at 21:00 UTC, else 0.2.
const chart = (days, over = () => ({})) => {
  const out = [];
  const start = Math.floor(now / 3600) * 3600 - days * DAY;
  for (let at = start; at < now - step; at += step) {
    const hot = new Date(at * 1000).getUTCHours() === 21;
    out.push({
      at,
      active: hot ? 100 : 20,
      queued: 0,
      warm: 100,
      pressure: hot ? 1 : 0.2,
      ...over(at),
    });
  }
  return out;
};

test('by hour of day: the median over the dates, from 3 dates; the busiest hour', () => {
  const p = demandProfile(chart(14), step, now, hourOf, dayOf);
  assert.equal(p.hours.length, 24);
  assert.equal(p.hours[21].pressure, 1);
  assert.equal(p.hours[21].active, 100);
  assert.equal(p.hours[3].pressure, 0.2);
  assert.ok(p.hours[3].days >= 13);
  assert.equal(p.busiest, 21);
  // Two dates are not enough for a typical hour.
  const short = demandProfile(chart(2), step, now, hourOf, dayOf);
  assert.ok(short.hours.every((h) => h.days < PROFILE_MIN_DAYS));
  assert.ok(short.hours.every((h) => h.pressure == null));
  assert.equal(short.busiest, null);
});

test('by day: each date’s mean from enough buckets; gaps and warm-less buckets are not zeros', () => {
  // No warm Macs (no pressure) on one whole day, and most of another missing.
  const gappy = chart(5, (at) =>
    dayOf(at).key === '2026-10-01'
      ? { pressure: null }
      : dayOf(at).key === '2026-09-30' && hourOf(at) > 3
        ? { pressure: null }
        : {},
  );
  const p = demandProfile(gappy, step, now, hourOf, dayOf);
  const day = Object.fromEntries(p.days.map((d) => [d.day, d]));
  assert.equal(day['2026-10-01'], undefined);
  assert.ok(day['2026-09-30'].buckets < DAY_MIN_BUCKETS);
  assert.equal(day['2026-09-30'].pressure, null);
  const full = day['2026-10-02'];
  assert.equal(full.buckets, 24);
  assert.ok(Math.abs(full.pressure - (23 * 0.2 + 1) / 24) < 1e-12);
  // Days come in date order.
  assert.deepEqual(
    p.days.map((d) => d.day),
    [...p.days.map((d) => d.day)].sort(),
  );
});

test('only the last 14 days count, and nothing after now', () => {
  const old = chart(30);
  const p = demandProfile(old, step, now, hourOf, dayOf);
  assert.ok(p.days.length <= 15);
  assert.ok(p.days[0].at >= now - 15 * DAY);
});

test('the endpoint’s chart is read defensively', () => {
  const body = {
    bucketSeconds: 3360,
    models: [
      {
        id: 'a',
        chart: [
          { at: 10, active: 1, queued: 0, pressure: 0.5, warm: 2, share: 3 },
          { at: 'x' },
          null,
          { at: 20, active: null, queued: null, pressure: null, warm: null },
        ],
      },
    ],
  };
  assert.deepEqual(readDemandChart(body, 'a'), {
    bucketSeconds: 3360,
    chart: [
      { at: 10, active: 1, queued: 0, pressure: 0.5, warm: 2 },
      { at: 20, active: null, queued: null, pressure: null, warm: null },
    ],
  });
  assert.deepEqual(readDemandChart(body, 'b'), {
    chart: [],
    bucketSeconds: 3360,
  });
  assert.deepEqual(readDemandChart(null, 'a'), { chart: [], bucketSeconds: 0 });
  assert.equal(hourText(0), '12 AM');
  assert.equal(hourText(13), '1 PM');
  assert.equal(NETWORK_HISTORY_LABEL, 'Network history, not this Mac’s');
});

test('Demand & earnings shows network history under less than a day of paired warm time', () => {
  const r = (hours, repeatable = true, model = 'm') => ({
    model,
    repeatable,
    summary: { hours },
  });
  assert.equal(thinHistory(r(3.9)), true);
  assert.equal(thinHistory(r(42)), false);
  assert.equal(thinHistory(r(42, false)), true);
  assert.equal(thinHistory(r(null)), true);
  assert.equal(thinHistory(r(3, true, null)), false);
});
