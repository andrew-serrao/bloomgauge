import test from 'node:test';
import assert from 'node:assert/strict';
import {
  LIVE_SECONDS,
  averageWatts,
  darkbloomGpu,
  downsample,
  liveGpu,
  livePower,
  powerScaleMax,
  powerSourceLabel,
  seriesSummary,
  sparkPath,
} from './power-widgets.ts';

const NOW = 1_790_956_355;
// The snapshot's hardware block as the collector sends it (trimmed).
const hardware = {
  at: NOW - 1,
  systemWatts: 32.7,
  powerSource: 'AC Power',
  gpuPercent: 84.2,
  processes: [
    { pid: 81669, name: 'darkbloom', cpu: 12, gpu: 71.5, memoryGB: 20 },
    { pid: 81675, name: 'darkbloom', cpu: 1, gpu: 6, memoryGB: 1 },
    { pid: 480, name: 'WindowServer', cpu: 16, gpu: 4, memoryGB: 0.1 },
    { pid: 1, name: 'launchd', cpu: 0.4, gpu: null, memoryGB: 0.02 },
  ],
};

test('power now comes from the fresh snapshot reading', () => {
  assert.deepEqual(
    livePower({ hardware, snapshotAt: NOW, connected: true, now: NOW }),
    { watts: 32.7, source: 'AC Power', live: true },
  );
  assert.equal(powerSourceLabel('AC Power'), 'on AC');
  assert.equal(powerSourceLabel('Battery Power'), 'on battery');
  assert.equal(powerSourceLabel(null), null);
});

test('a stale, disconnected or implausible snapshot falls back to a fresh energy reading, else nothing', () => {
  const latest = { at: NOW - 3, watts: 41, powerSource: 'Battery Power' };
  const stale = { ...hardware, at: NOW - LIVE_SECONDS - 1 };
  for (const input of [
    { hardware: stale, snapshotAt: NOW, connected: true },
    { hardware, snapshotAt: NOW, connected: false },
    {
      hardware: { ...hardware, systemWatts: 0 },
      snapshotAt: NOW,
      connected: true,
    },
    {
      hardware: { ...hardware, systemWatts: 5000 },
      snapshotAt: NOW,
      connected: true,
    },
    { hardware: null, snapshotAt: NOW, connected: true },
  ]) {
    assert.deepEqual(livePower({ ...input, latest, now: NOW }), {
      watts: 41,
      source: 'Battery Power',
      live: true,
    });
    // Never an old value shown as live.
    assert.deepEqual(
      livePower({ ...input, latest: { ...latest, at: NOW - 60 }, now: NOW }),
      { watts: null, source: null, live: false },
    );
    assert.deepEqual(livePower({ ...input, latest: null, now: NOW }), {
      watts: null,
      source: null,
      live: false,
    });
  }
});

test("Darkbloom's GPU share adds its processes' GPU time, capped at 100", () => {
  assert.equal(darkbloomGpu(hardware.processes), 77.5);
  assert.equal(
    darkbloomGpu([
      { pid: 2, name: 'Darkbloom', gpu: 90 },
      { pid: 3, name: 'darkbloom', gpu: 40 },
    ]),
    100,
  );
  // No Darkbloom process, or none with a GPU counter: unknown, not zero.
  assert.equal(
    darkbloomGpu([{ pid: 480, name: 'WindowServer', gpu: 4 }]),
    null,
  );
  assert.equal(darkbloomGpu([{ pid: 9, name: 'darkbloom', gpu: null }]), null);
  assert.equal(darkbloomGpu(undefined), null);
  // An idle Darkbloom with a counter is a real 0.
  assert.equal(darkbloomGpu([{ pid: 9, name: 'darkbloom', gpu: 0 }]), 0);
});

test('GPU now: whole-GPU utilisation and the Darkbloom share, nothing when disconnected or stale', () => {
  assert.deepEqual(liveGpu(hardware, true), { percent: 84.2, darkbloom: 77.5 });
  assert.deepEqual(liveGpu(hardware, false), {
    percent: null,
    darkbloom: null,
  });
  // The collector nulls gpuPercent when its hardware reading is stale.
  assert.deepEqual(liveGpu({ ...hardware, gpuPercent: null }, true), {
    percent: null,
    darkbloom: null,
  });
  assert.deepEqual(liveGpu({ gpuPercent: 140 }, true), {
    percent: 100,
    darkbloom: null,
  });
});

test('sparklines keep gaps in the record as gaps and fix their scale', () => {
  assert.equal(sparkPath([], { width: 100, height: 28, max: 10 }), '');
  assert.equal(
    sparkPath([0, 10], { width: 100, height: 28, max: 10 }),
    'M0 28L100 0',
  );
  // A gap splits the line; a lone reading still shows as a short dash.
  assert.equal(
    sparkPath([5, 5, null, 10, null], { width: 100, height: 20, max: 10 }),
    'M0 10L25 10M74 0L76 0',
  );
  // Values outside the scale are clamped to the box.
  assert.equal(
    sparkPath([-5, 50], { width: 10, height: 10, max: 10 }),
    'M0 10L10 0',
  );
});

test('summaries ignore gaps; average watts come from measured energy', () => {
  assert.deepEqual(seriesSummary([null, 30, 50, undefined, 40]), {
    average: 40,
    low: 30,
    peak: 50,
  });
  assert.deepEqual(seriesSummary([null]), {
    average: null,
    low: null,
    peak: null,
  });
  // 0.05 kWh over 30 minutes = 100 W.
  assert.equal(averageWatts({ kwh: 0.05, seconds: 1800 }), 100);
  assert.equal(averageWatts({ kwh: 0, seconds: 0 }), null);
  assert.equal(averageWatts(null), null);
  assert.equal(powerScaleMax([null]), 10);
  assert.equal(powerScaleMax([20, 102.4]), 120);
});

test('long histories are averaged down for the sparkline, keeping gaps', () => {
  assert.deepEqual(downsample([1, null, 3], 60), [1, null, 3]);
  const hour = Array.from({ length: 600 }, (_, i) =>
    i < 300 ? 10 : i < 310 ? null : 50,
  );
  const line = downsample(hour, 60);
  assert.equal(line.length, 60);
  assert.equal(line[0], 10);
  assert.equal(line[30], null);
  assert.equal(line[59], 50);
  assert.equal(
    downsample([null, null, null, null], 2).every((v) => v === null),
    true,
  );
});
