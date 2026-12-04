import test from 'node:test';
import assert from 'node:assert/strict';

const { tinyWave, tinyWaveChip, tinyWaveTip, WAVE_MIN_JOBS, WAVE_MIN_SHARE } = await import(
  './tiny-jobs.ts'
);

const hour = (extra) => ({
  ratePerHour: 0.01,
  microUsd: 2200,
  jobs: 226,
  tiny: 189,
  tinyMicroUsd: 189,
  seconds: 3600,
  end: 1,
  ...extra,
});

test('thresholds match native/tiny_jobs.py', () => {
  assert.equal(WAVE_MIN_JOBS, 20);
  assert.equal(WAVE_MIN_SHARE, 0.3);
});

test('the Oct 23 03Z hour is a wave, split into normal and tiny', () => {
  const h = tinyWave(hour());
  assert.equal(h.jobs, 226);
  assert.equal(h.tiny, 189);
  assert.equal(h.normal, 37);
  assert.equal(h.tinyUsd, 0.000189);
  assert.ok(Math.abs(h.normalUsd - 0.002011) < 1e-9);
  assert.equal(tinyWaveChip(h), '84% near-zero pay');
  assert.equal(
    tinyWaveTip(h, (v) => `$${v.toFixed(4)}`),
    '84% of this Mac’s jobs in the last hour paid $0.000002 or less (about 1 token each). 37 normal jobs paid $0.0020, 189 near-zero jobs paid $0.0002. Network demand counts every request, so busy can still mean low pay. Providers have no setting to refuse them.',
  );
});

test('a normal hour, too few jobs, or too small a share say nothing', () => {
  assert.equal(tinyWave(hour({ jobs: 661, tiny: 1, tinyMicroUsd: 1 })), null);
  assert.equal(tinyWave(hour({ jobs: 19, tiny: 19, tinyMicroUsd: 19 })), null);
  assert.equal(tinyWave(hour({ jobs: 20, tiny: 5, tinyMicroUsd: 5 })), null);
  assert.notEqual(tinyWave(hour({ jobs: 20, tiny: 6, tinyMicroUsd: 6 })), null);
});

test('an older collector, or nonsense counts, say nothing', () => {
  assert.equal(tinyWave(null), null);
  assert.equal(tinyWave(undefined), null);
  assert.equal(tinyWave(hour({ tiny: undefined, tinyMicroUsd: undefined })), null);
  assert.equal(tinyWave(hour({ jobs: undefined })), null);
  assert.equal(tinyWave(hour({ tiny: 300 })), null); // more tiny than jobs
  assert.equal(tinyWave(hour({ jobs: NaN })), null);
});

test('normal pay never goes negative when the total is short of the tiny pay', () => {
  assert.equal(tinyWave(hour({ microUsd: 100, tinyMicroUsd: 189 })).normalUsd, 0);
});
