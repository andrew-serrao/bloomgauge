// The three owner tools that put the shipped pay tables on the pay since the tiny-request flood
// stopped (tools/pay-zone-from-network.mjs, model-usd-ranges-rescale.mjs, shared-priors-rescale.mjs),
// each fed the hosted network view's file: a small hand-made one here.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { MODEL_USD_RANGES } from './model-usd-ranges.ts';
import { shortKey } from './pay-zones.ts';
import { LABELS, SHORT, payzones } from '../tools/pay-zone-from-network.mjs';
import { rescale } from '../tools/model-usd-ranges-rescale.mjs';
import {
  memoryRange,
  ratioFor,
  rescalePriors,
} from '../tools/shared-priors-rescale.mjs';
import { threshold } from '../tools/pay-zone-table.mjs';

const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const G = 'gemma-4-26b-qat-4bit';
const Q = 'qwen3.6-35b-a3b-vl-mtp-mxfp8';

/** Bins of [windows, $/h] that rise with the load: 0.01 per bin step. */
const bins = (windows = 40) => LABELS.map((_, i) => [windows, 0.01 * (i + 1)]);
const file = (extra = {}) => ({
  classes: ['M5 Pro|48', 'M5 Pro|64', 'M1 Max|64', 'M3 Ultra|512'],
  models: [G, Q, 'gpt-oss-20b'],
  zones: { 0: { 0: bins(), 1: bins(5) }, 1: { 0: bins() }, 2: { 0: bins() } },
  zones_method: {},
  gemma_typical: [0.03, 0.04, 0.002, null],
  epoch: {
    at: '2026-10-25T20:00:00Z',
    ratio: { 0: { 0: 0.5 }, 1: { 0: 0.4, 1: 0.3 }, 2: { 0: 0.01 } },
    ratio_model: { 0: 0.6, 1: 0.2 },
  },
  ...extra,
});

test('the tool’s short model names are the card’s', () => {
  for (const [model, short] of Object.entries(SHORT))
    assert.equal(shortKey(model), short, model);
});

test('pay-zone-from-network: bins, thresholds as the table tool reads them, classes without a typical left out', () => {
  const out = payzones(file(), ['M5 Pro|48', 'M5 Pro|64', 'M3 Ultra|512']);
  assert.deepEqual(Object.keys(out), ['M5 Pro|48', 'M5 Pro|64']);
  const row = out['M5 Pro|48'];
  assert.equal(row.gemma_typical_usd_h, 0.03);
  const gemma = row.models.gemma;
  assert.equal(gemma.bins.length, LABELS.length);
  assert.deepEqual(gemma.bins[0], ['<0.1', 40, 0.01]);
  assert.equal(gemma.good_from, threshold(gemma.bins, 0.03, 1));
  assert.equal(gemma.great_from, threshold(gemma.bins, 0.03, 2));
  // A bin under 12 windows has no figure, and a model with no usable bin is left out.
  assert.equal(row.models['qwen3.6'], undefined);
  assert.deepEqual(Object.keys(row.models), ['gemma']);
});

test('pay-zone-from-network: a legacy row and a non-file are refused', () => {
  const legacy = file({ zones_method: { 0: { 0: 'legacy' } } });
  assert.deepEqual(payzones(legacy, ['M5 Pro|48']), {});
  assert.throws(() => payzones({}, null), /not a network view file/);
});

const ranges = () => ({
  built: 'x',
  period: 'Oct 1–Oct 20',
  models: {
    [G]: {
      all: {
        low: 0.1,
        high: 0.3,
        mean: 0.2,
        median: 0.2,
        windows: 9,
        macs: 3,
        paid: 1,
      },
      'M5 Pro|48': {
        low: 0.1,
        high: 0.3,
        mean: 0.2,
        median: 0.2,
        windows: 9,
        macs: 3,
        paid: 1,
      },
    },
    [Q]: {
      'M5 Pro|48': {
        low: 1,
        high: 2,
        mean: 1.5,
        median: 1.5,
        windows: 9,
        macs: 3,
        paid: 1,
      },
      'M1 Max|64': {
        low: 1,
        high: 2,
        mean: 1.5,
        median: 1.5,
        windows: 9,
        macs: 3,
        paid: 1,
        bins: [
          {
            low: 1,
            high: 2,
            mean: 1.5,
            median: 1.5,
            windows: 9,
            macs: 3,
            paid: 1,
          },
          null,
        ],
      },
    },
  },
});

test('model-usd-ranges-rescale: class, then the class’s Gemma, then model-wide, then Gemma’s; only $ moves', () => {
  const { models, left } = rescale(ranges(), file());
  assert.deepEqual(left, []);
  assert.equal(models[G]['M5 Pro|48'].median, 0.2 * 0.5); // its own
  assert.equal(models[G]['M5 Pro|48'].windows, 9);
  assert.equal(models[G].all.median, 0.2 * 0.6); // model-wide
  assert.equal(models[Q]['M5 Pro|48'].median, 1.5 * 0.5); // no ratio of its own: the class’s Gemma
  const m1 = models[Q]['M1 Max|64'];
  assert.equal(m1.low, 0.01); // the class’s Gemma ratio, 0.01
  assert.equal(m1.bins[0].high, 0.02);
  assert.equal(m1.bins[1], null);
  assert.equal(m1.macs, 3);
});

test('model-usd-ranges-rescale: the shipped poll is the scaled one, every model still has a row', () => {
  assert.match(MODEL_USD_RANGES.period, /scaled to the pay since/);
  assert.ok(Object.keys(MODEL_USD_RANGES.models).length >= 10);
});

const priors = () => ({
  models: { [G]: { level: 0.2, levelCI: [0.1, 0.3] } },
  byHardware: {
    'M5 Pro|33-64': {
      [G]: { level: 0.2, levelCI: [0.1, 0.3] },
      [Q]: { level: 0.4 },
    },
    'M1 Max|33-64': { [G]: { level: 0.1, levelCI: [0.05, 0.2] } },
    'M3 Ultra|over-128': { [G]: { level: 0.2 } },
  },
  sources: {},
});

test('shared-priors-rescale: bucket ranges and the ratio chain', () => {
  assert.deepEqual(memoryRange('33-64'), [33, 64]);
  assert.deepEqual(memoryRange('over-128'), [129, Infinity]);
  const f = file();
  // M5 Pro 33-64 GB = the 48 and 64 classes: Gemma ratios 0.5 and 0.4, median 0.45.
  assert.equal(ratioFor(f, 'M5 Pro|33-64', G), 0.45);
  // Qwen3.6 on M5 Pro 64 has its own 0.3; the 48 class falls back to its Gemma 0.5: median 0.4.
  assert.equal(ratioFor(f, 'M5 Pro|33-64', Q), 0.4);
  assert.equal(ratioFor(f, 'M1 Max|33-64', G), 0.01);
  // No M3 Ultra class has a Gemma ratio: the model-wide one.
  assert.equal(ratioFor(f, 'M3 Ultra|over-128', G), 0.6);
  assert.equal(ratioFor(f, null, Q), 0.2);
});

test('shared-priors-rescale: level and its interval scale, the rest stays, and it runs once', () => {
  const out = rescalePriors(priors(), file());
  assert.equal(out.models[G].level, 0.12);
  assert.deepEqual(out.models[G].levelCI, [0.06, 0.18]);
  assert.equal(out.byHardware['M5 Pro|33-64'][G].level, 0.09);
  assert.equal(out.byHardware['M5 Pro|33-64'][Q].levelCI, undefined);
  assert.match(out.sources.rescaled, /2026-10-25/);
  assert.throws(() => rescalePriors(out, file()), /already rescaled/);
  assert.throws(
    () => rescalePriors(priors(), { ...file(), epoch: null }),
    /no epoch/,
  );
});

test('the shipped priors carry the rescale note and every level is finite and non-negative', () => {
  const shipped = JSON.parse(
    fs.readFileSync(path.join(repo, 'native/shared-priors.json'), 'utf8'),
  );
  assert.match(shipped.sources.rescaled, /network view/);
  for (const row of [
    ...Object.values(shipped.models),
    ...Object.values(shipped.byHardware).flatMap(Object.values),
  ])
    assert.ok(Number.isFinite(row.level) && row.level >= 0);
});
