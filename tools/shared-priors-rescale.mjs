#!/usr/bin/env node
// Re-bases native/shared-priors.json (the starting $/h curves built from Darkbloom's Oct 1-Oct 20
// poll, which counted the tiny-request flood) onto the pay since the flood stopped, with the
// ratios the hosted network view publishes in `epoch` (site repo lib/network-view.ts PAY_EPOCH).
// native/build_priors.py needs the history database and the poll, so it cannot be rerun from the
// site's aggregates: this multiplies `level` and `levelCI` (the curve is level x shape, so the
// whole curve scales) and nothing else. Owner tool; never bundled. Run once on an unscaled file.
//
//     node tools/shared-priors-rescale.mjs <network-v1.json> [native/shared-priors.json]
//
// Ratio for a hardware bucket ("M5 Pro|33-64") and model: the median over that chip's classes in
// the bucket's memory range of the class's own ratio for the model, else its Gemma ratio; else
// the median Gemma ratio over the chip's classes; else the model-wide ratio, else Gemma's. The
// per-model rows (all hardware) use the model-wide ratio, else Gemma's. Approximate on purpose:
// the curves are a last-resort starting point, never a $ gate.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const GEMMA = 'gemma-4-26b-qat-4bit';

const median = (xs) => {
  const s = xs.filter(Number.isFinite).sort((a, b) => a - b);
  if (!s.length) return undefined;
  const mid = s.length >> 1;
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
};

/** "33-64" -> [33, 64]; "over-128" -> [129, Infinity]. */
export function memoryRange(bucket) {
  if (bucket.startsWith('over-'))
    return [Number(bucket.slice(5)) + 1, Infinity];
  const [lo, hi] = bucket.split('-').map(Number);
  return [lo, hi];
}

export function ratioFor(file, hardware, model) {
  const e = file.epoch;
  const mod = Object.fromEntries(file.models.map((m, i) => [m, i]));
  const g = mod[GEMMA];
  const modelWide = [e.ratio_model[mod[model]], e.ratio_model[g]].find(
    Number.isFinite,
  );
  if (!hardware) return modelWide;
  const [chip, bucket] = hardware.split('|');
  const [lo, hi] = memoryRange(bucket);
  const classes = file.classes
    .map((c, i) => ({ chip: c.split('|')[0], gb: Number(c.split('|')[1]), i }))
    .filter((c) => c.chip === chip && Number.isFinite(c.gb));
  const read = (cs, pick) => median(cs.map((c) => pick(e.ratio?.[c.i] ?? {})));
  return (
    read(
      classes.filter((c) => c.gb >= lo && c.gb <= hi),
      (r) => [r[mod[model]], r[g]].find(Number.isFinite),
    ) ??
    read(classes, (r) => r[g]) ??
    modelWide
  );
}

const scale = (row, k) => ({
  ...row,
  level: Number((row.level * k).toPrecision(5)),
  ...(Array.isArray(row.levelCI)
    ? { levelCI: row.levelCI.map((v) => Number((v * k).toPrecision(5))) }
    : {}),
});

export function rescalePriors(priors, file) {
  if (!file.epoch?.ratio_model)
    throw Error('the network file carries no epoch');
  if (priors.sources?.rescaled)
    throw Error(`already rescaled: ${priors.sources.rescaled}`);
  const out = structuredClone(priors);
  for (const [model, row] of Object.entries(priors.models)) {
    out.models[model] = scale(row, ratioFor(file, null, model));
  }
  for (const [hw, models] of Object.entries(priors.byHardware)) {
    for (const [model, row] of Object.entries(models))
      out.byHardware[hw][model] = scale(row, ratioFor(file, hw, model));
  }
  out.sources.rescaled = `levels multiplied by the post-change to pre-change pay ratios of the hosted network view (pay since ${file.epoch.at}); tools/shared-priors-rescale.mjs`;
  return out;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [inFile, target = path.join(root, 'native/shared-priors.json')] =
    process.argv.slice(2);
  if (!inFile)
    throw Error(
      'usage: node tools/shared-priors-rescale.mjs <network-v1.json> [shared-priors.json]',
    );
  const out = rescalePriors(
    JSON.parse(fs.readFileSync(target, 'utf8')),
    JSON.parse(fs.readFileSync(inFile, 'utf8')),
  );
  fs.writeFileSync(target, JSON.stringify(out, null, 1) + '\n');
  console.log(`rescaled ${target}`);
}
