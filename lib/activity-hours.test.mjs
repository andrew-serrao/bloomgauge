// Help › Activity log › Hours (lib/activity-hours.ts): the reader, the bar of an hour, the 24
// lines with gaps, the totals and the opened hour's readings.
import assert from 'node:assert/strict';
import test from 'node:test';
import {
  barOf,
  hourLines,
  hoursTotals,
  machineFacts,
  readActivityHours,
} from './activity-hours.ts';

const NOW = 1_790_000_000 + 1800; // half past the hour
const LAST = Math.floor(NOW / 3600) * 3600 - 3600;
const model = (over = {}) => ({
  hour: LAST,
  model: 'gemma-4-26b-qat-4bit',
  ready_min: 50,
  loaded_min: 50,
  serving_min: 10,
  requests: 10,
  paid_jobs: 10,
  paid_micro: 14500,
  ...over,
});
const row = (over = {}) => ({
  hour: LAST,
  awake_min: 60,
  ready_min: 55,
  serving_min: 10,
  loading_min: 3,
  cpu_avg: 24.5,
  gpu_max: 50,
  mem_gb_max: 30.5,
  power_w_avg: 30,
  battery_min: 6,
  ttft_p50_ms: 104,
  base_micro: 4000,
  paid_micro: 14500,
  models: [
    model(),
    model({
      model: 'qwen3.6-35b',
      ready_min: 5,
      loaded_min: 8,
      serving_min: 0,
      requests: 0,
      paid_micro: 0,
    }),
  ],
  ...over,
});
const answer = (rows = [row()]) => ({
  available: true,
  keepDays: 30,
  hours: rows,
});

test('the reader fills what the Mac left out with null and refuses what is wrong', () => {
  const ok = readActivityHours(answer());
  assert.equal(ok.hours[0].gpu_avg, null);
  assert.equal(ok.hours[0].models[0].prompt_p90, null);
  assert.equal(ok.hours[0].models.length, 2);
  assert.deepEqual(readActivityHours({ available: false }), {
    keepDays: 0,
    hours: [],
  });
  assert.equal(readActivityHours(null), null);
  assert.equal(readActivityHours({ available: true, keepDays: 30 }), null);
  assert.equal(readActivityHours(answer([row({ ready_min: 'a lot' })])), null);
  assert.equal(readActivityHours(answer([row({ ready_min: -1 })])), null);
  assert.equal(readActivityHours(answer([row({ cpu_avg: 'hot' })])), null);
  assert.equal(
    readActivityHours(answer([row({ models: [{ hour: 1 }] })])),
    null,
  );
});

test('an hour’s bar adds up to 60 and never overlaps', () => {
  assert.deepEqual(barOf({ serving_min: 10, ready_min: 55, loading_min: 3 }), {
    serving: 10,
    idle: 45,
    loading: 3,
    none: 2,
  });
  assert.deepEqual(barOf({ serving_min: 0, ready_min: 0, loading_min: 0 }), {
    serving: 0,
    idle: 0,
    loading: 0,
    none: 60,
  });
  // readings that disagree (serving more than ready, loading past the end) stay inside the hour
  const odd = barOf({ serving_min: 70, ready_min: 20, loading_min: 30 });
  assert.equal(odd.serving + odd.idle + odd.loading + odd.none, 60);
  assert.ok(Object.values(odd).every((n) => n >= 0));
});

test('24 lines, oldest first, a line for an hour nothing was recorded in', () => {
  const lines = hourLines(readActivityHours(answer()), NOW, 24);
  assert.equal(lines.length, 24);
  assert.equal(lines[23].hour, LAST);
  assert.equal(lines[0].hour, LAST - 23 * 3600);
  assert.equal(lines[23].known, true);
  assert.equal(lines[22].known, false);
  assert.equal(lines[22].usdText, '—');
  assert.match(lines[22].summary, /nothing recorded/);
  assert.equal(lines[23].model, 'Gemma 4 26B +1');
  assert.equal(lines[23].requests, 10);
  assert.equal(lines[23].usdText, '$0.015');
  assert.match(
    lines[23].summary,
    /10 min serving, 45 min ready, 3 min loaded, not ready, 10 requests/,
  );
});

test('pay that is not known is a dash, not $0', () => {
  const lines = hourLines(
    readActivityHours(answer([row({ paid_micro: null })])),
    NOW,
    1,
  );
  assert.equal(lines[0].usd, null);
  assert.equal(lines[0].usdText, '—');
  assert.equal(hoursTotals(lines).unpaid, 1);
  assert.equal(hoursTotals(lines).usd, 0);
});

test('no data at all still gives the empty lines', () => {
  const lines = hourLines(null, NOW, 3);
  assert.equal(lines.length, 3);
  assert.ok(lines.every((l) => !l.known));
  assert.deepEqual(hoursTotals(lines), {
    readyMin: 0,
    servingMin: 0,
    requests: 0,
    usd: 0,
    unpaid: 0,
  });
});

test('totals add the known hours', () => {
  const rows = [row({ hour: LAST - 3600 }), row()];
  rows[0].models = rows[0].models.map((m) => ({ ...m, hour: LAST - 3600 }));
  const totals = hoursTotals(
    hourLines(readActivityHours(answer(rows)), NOW, 4),
  );
  assert.deepEqual(totals, {
    readyMin: 110,
    servingMin: 20,
    requests: 20,
    usd: 0.029,
    unpaid: 0,
  });
});

test('an opened hour lists only the readings the Mac took', () => {
  const facts = Object.fromEntries(
    machineFacts(readActivityHours(answer()).hours[0]).map((f) => [
      f.label,
      f.value,
    ]),
  );
  assert.equal(facts['CPU, average'], '25%'); // 24.5 rounds half up
  assert.equal(facts['Memory in use, peak'], '30.5 GB');
  assert.equal(facts['Power, average'], '30 W');
  assert.equal(facts['On battery'], '6 min');
  assert.equal(facts['First token, typical'], '104 ms');
  assert.equal(facts['Base reward'], '$0.0040');
  assert.equal(facts['GPU temperature, peak'], undefined);
  assert.equal(facts['Darkbloom wrote to disk'], undefined);
});
