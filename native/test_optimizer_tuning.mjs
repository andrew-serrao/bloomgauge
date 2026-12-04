import test from 'node:test';
import assert from 'node:assert/strict';
import { snap, tuningRanges } from '../lib/optimizer-tuning.ts';

test('typed values snap into range and onto a step', () => {
  assert.equal(snap('minRunMinutes', 37), 30);
  assert.equal(snap('minRunMinutes', 3), 15);
  assert.equal(snap('confirmationMinutes', 90), 60);
  assert.equal(snap('maxDowntimeMinutes', 12), 10);
  assert.equal(snap('memoryHeadroomGB', 0), 1);
  assert.equal(snap('memoryHeadroomGB', 2.3), 2.5);
  assert.equal(snap('maxSwitchesPerDay', Number.NaN), 1);
});

test('the default Manager limits are on a step within range', async () => {
  const defaults = {
    minRunMinutes: 30,
    confirmationMinutes: 5,
    maxSwitchesPerDay: 12,
    maxDowntimeMinutes: 30,
    memoryHeadroomGB: 1,
  };
  for (const [key, value] of Object.entries(defaults))
    assert.equal(snap(key, value), value, key);
});

test('UI ranges match the backend validation', async () => {
  const { readFile } = await import('node:fs/promises');
  const source = await readFile(
    new URL('./demand_optimizer.py', import.meta.url),
    'utf8',
  );
  const block = source.slice(
    source.indexOf('RANGES = {'),
    source.indexOf('CHOICES = {'),
  );
  const backend = Object.fromEntries(
    [...block.matchAll(/'(\w+)': \(([\d.]+), ([\d.]+), ([\d.]+)\)/g)].map(
      ([, key, min, max, step]) => [
        key,
        { min: Number(min), max: Number(max), step: Number(step) },
      ],
    ),
  );
  assert.deepEqual(backend, tuningRanges);
});
