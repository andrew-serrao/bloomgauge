import test from 'node:test';
import assert from 'node:assert/strict';
import {
  readModelInsights,
  lastEarnedLabel,
  hiddenModels,
} from '../lib/model-insights.ts';
const timezone = 'America/Chicago',
  now = 1790130000;
const fixture = () => ({
  schemaVersion: 1,
  at: now,
  timezone,
  history: {
    from: now - 28 * 86400,
    to: now,
    settledThrough: now - 120,
    lookbackDays: 28,
  },
  horizon: { from: now, to: now + 28800, seconds: 28800 },
  scope: 'this_mac_solo_inference',
  models: [
    {
      id: 'gemma',
      observed: {
        status: 'observed',
        usdPerWarmHour: 0.16,
        confirmedInferenceUsd: 3.2,
        warmHours: 20,
        days: 4,
        creditedRequests: 300,
        adjustments: 1,
        asOf: now - 120,
        reason: 'Settled solo work',
      },
      requestSize: {
        status: 'measured',
        meanOutputTokens: 1200,
        outputSamples: 200,
        creditedRequests: 300,
        outputCoverage: 2 / 3,
        asOf: now - 120,
        reason: 'Measured output only',
      },
      demandNext8h: {
        scope: 'whole_network_model',
        status: 'historical_pattern',
        meanConcurrentRequests: 14,
        supportedSeconds: 28800,
        minimumDates: 4,
        qualifiedHistoryHours: 30,
        basis: 'weekday_hour',
        asOf: now - 3600,
        reason: 'Historical time slots',
      },
      incomeNext8h: {
        status: 'conditional',
        usdPerWarmHour: 0.15,
        supportedSeconds: 28800,
        matchedWarmHours: 18,
        matchedCreditedRequests: 280,
        days: 4,
        blocks: 16,
        minimumSlotCoverage: 0.9,
        basis: 'weekday_time',
        asOf: now - 3600,
        reason: 'Matched paid work',
      },
    },
  ],
});
const read = (v) => readModelInsights(v, timezone, ['gemma']);
test('accepts fully supported history and preserves signed adjustments and measured zero output', () => {
  const v = fixture();
  v.models[0].observed.usdPerWarmHour = -0.01;
  v.models[0].observed.confirmedInferenceUsd = -0.2;
  v.models[0].requestSize.meanOutputTokens = 0;
  assert.equal(read(v), v);
});
test('partial horizons remain unavailable instead of extrapolating available slots', () => {
  const v = fixture();
  for (const key of ['demandNext8h', 'incomeNext8h']) {
    const row = v.models[0][key];
    row.status = 'partial';
    row.supportedSeconds = 14400;
    row[key === 'demandNext8h' ? 'meanConcurrentRequests' : 'usdPerWarmHour'] =
      null;
  }
  assert.equal(read(v), v);
  v.models[0].incomeNext8h.usdPerWarmHour = 0.1;
  assert.throws(() => read(v));
});
test('rejects wrong model, scope, timezone, duplicate or missing report rows', () => {
  for (const change of [
    (v) => (v.timezone = 'UTC'),
    (v) => (v.scope = 'account_total'),
    (v) => (v.models[0].id = 'qwen'),
    (v) => v.models.push(v.models[0]),
    (v) => (v.models = []),
    (v) => (v.models[0].demandNext8h.scope = 'this_mac'),
  ]) {
    const v = fixture();
    change(v);
    assert.throws(() => read(v));
  }
});
test('missing tokens cannot be converted to a measured request size', () => {
  const v = fixture();
  v.models[0].requestSize.outputSamples = 0;
  assert.throws(() => read(v));
  v.models[0].requestSize.status = 'unknown';
  v.models[0].requestSize.meanOutputTokens = null;
  v.models[0].requestSize.outputCoverage = 0;
  assert.equal(read(v), v);
});
test('rejects impossible coverage, nonfinite money and future evidence', () => {
  for (const change of [
    (v) => (v.models[0].observed.usdPerWarmHour = NaN),
    (v) => (v.models[0].incomeNext8h.minimumSlotCoverage = 1.1),
    (v) => (v.models[0].demandNext8h.supportedSeconds = 3600),
    (v) => (v.models[0].requestSize.asOf = now + 1),
    (v) => (v.history.settledThrough = now + 10),
    (v) => (v.horizon.to += 3600),
  ]) {
    const v = fixture();
    change(v);
    assert.throws(() => read(v));
  }
});

// B27 (Pieh0, Sep 30): when a model last earned here, and hiding retired models nobody has.
test('lastPaidAt: absent (older backend), null or a past time; never future or negative', () => {
  for (const value of [undefined, null, now - 86400, now]) {
    const v = fixture();
    if (value !== undefined) v.models[0].observed.lastPaidAt = value;
    assert.equal(read(v), v);
  }
  for (const value of [now + 1, -5, NaN, '2026-09-12']) {
    const v = fixture();
    v.models[0].observed.lastPaidAt = value;
    assert.throws(() => read(v));
  }
});
test('the last-earned words: today, yesterday, else a short date in the viewer timezone', () => {
  const at = Date.UTC(2026, 8, 30, 15) / 1000; // Sep 30 10:00 in Chicago
  assert.equal(lastEarnedLabel(at - 3600, at, timezone), 'last today');
  assert.equal(lastEarnedLabel(at - 86400, at, timezone), 'last yesterday');
  assert.equal(lastEarnedLabel(at - 18 * 86400, at, timezone), 'last Sep 12');
  // 02:00 UTC Sep 13 is still Sep 12 in Chicago.
  assert.equal(
    lastEarnedLabel(Date.UTC(2026, 8, 13, 2) / 1000, at, timezone),
    'last Sep 12',
  );
  for (const none of [null, undefined, 0, NaN])
    assert.equal(lastEarnedLabel(none, at, timezone), '');
});
test('hides only retired models that are not downloaded and have not earned in 14 days', () => {
  const ids = [
    'old',
    'old-recent',
    'old-here',
    'current',
    'unclear',
    'old-stale',
    'gone',
  ];
  const v = {
    ...fixture(),
    models: ids.map((id) => ({ ...fixture().models[0], id })),
  };
  const insights = readModelInsights(
    (() => {
      const set = (id, last) => {
        const row = v.models.find((m) => m.id === id);
        row.observed = { ...row.observed, lastPaidAt: last };
      };
      set('old', null); // never earned here
      set('old-recent', now - 13 * 86400); // earned 13 days ago: keep
      set('old-here', null);
      set('current', null);
      set('unclear', null);
      set('old-stale', now - 15 * 86400); // last earned 15 days ago: hide
      return v;
    })(),
    timezone,
    ids,
  );
  const models = [
    { id: 'old', downloaded: false, retired: true },
    { id: 'old-recent', downloaded: false, retired: true },
    { id: 'old-here', downloaded: true, retired: true }, // on this Mac: keep
    { id: 'current', downloaded: true, retired: false },
    { id: 'unclear' }, // older backend: no facts, keep
    { id: 'old-stale', downloaded: false, retired: true },
    { id: 'gone', downloaded: false, retired: true }, // lastPaidAt absent: keep
  ];
  assert.deepEqual([...hiddenModels(models, insights, [])].sort(), [
    'old',
    'old-stale',
  ]);
  // The serving, home/pinned and chosen models always stay.
  assert.deepEqual(
    [...hiddenModels(models, insights, ['old', undefined, 'old-stale'])],
    [],
  );
  // No statistics yet (or they failed): unsure, so nothing is hidden.
  assert.equal(hiddenModels(models, null, []).size, 0);
  // A current catalog model that isn't downloaded is never hidden (Pieh0's Gemma 4 26B is
  // still active in Darkbloom's catalog).
  assert.equal(
    hiddenModels(
      [{ id: 'old', downloaded: false, retired: false }],
      insights,
      [],
    ).size,
    0,
  );
});
test('picker rows stack in block flow, so an earnings line stays inside its own row', async () => {
  // In WebKit (the app's web view), a grid of picker rows inside the scrolling list sized
  // every row at its 56 px minimum; a row's "Earned here" line then spilled onto the row
  // below and read as that model's earnings (Pieh0, Sep 30).
  const { readFileSync } = await import('node:fs');
  const css = readFileSync(
    new URL('../app/globals.css', import.meta.url),
    'utf8',
  );
  const rules = [
    ...css.matchAll(
      /(?:^|\n)\s*(?:fieldset)?\.manual-picker-rows \{([^}]*)\}/g,
    ),
  ];
  assert.ok(rules.length >= 2);
  for (const [, body] of rules)
    assert.doesNotMatch(body, /display:\s*(grid|flex)/);
  assert.match(css, /\.manual-picker-rows \{\s+display: block;/);
  assert.match(
    css,
    /\.manual-picker-row \+ \.manual-picker-row \{\s+margin-top: 8px;/,
  );
});
