#!/usr/bin/env node
// Re-bases lib/model-usd-ranges.ts (the Oct 1-Oct 20 poll, which counted the tiny-request flood)
// onto the pay since the flood stopped, using the ratios the hosted network view publishes in
// `epoch` (site repo lib/network-view.ts PAY_EPOCH). The poll's per-Mac window figures cannot be
// rebuilt from the site's aggregates, so every $/h figure (low, high, mean, median, per bin) is
// multiplied by the ratio of post-change pay to before-change pay for that class and model, and
// nothing else (windows, Macs and paid share stay as polled). Owner tool; never bundled.
//
//     node tools/model-usd-ranges-rescale.mjs <network-v1.json> <out model-usd-ranges.json> "<period>" [unscaled lib/model-usd-ranges.ts]
//     node tools/model-usd-ranges.mjs <out model-usd-ranges.json> "<period>"
//
// Ratio per row, the site's order (class before model, since pay moved by chip far more than by
// model): the class's own for that model (epoch.ratio), else the class's Gemma ratio (the best
// measured one), else the model-wide one (epoch.ratio_model), else Gemma's model-wide. The 'all'
// and 'all-thin' rows start at the model-wide ratio. The less measured the ratio, the rougher the
// figure: these are display-only and the period label says they are scaled.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { LABELS } from './pay-zone-from-network.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const USD = ['low', 'high', 'mean', 'median'];

const scale = (row, k) =>
  row &&
  Object.fromEntries(
    Object.entries(row).map(([key, v]) => [key, USD.includes(key) ? v * k : v]),
  );

export function rescale(ranges, file) {
  const e = file.epoch;
  if (!e?.ratio_model) throw Error('the network file carries no epoch');
  const cls = Object.fromEntries(file.classes.map((c, i) => [c, i]));
  const mod = Object.fromEntries(file.models.map((m, i) => [m, i]));
  const gemma = mod['gemma-4-26b-qat-4bit'];
  const models = {};
  const left = [];
  for (const [model, rows] of Object.entries(ranges.models)) {
    for (const [name, row] of Object.entries(rows)) {
      const byClass =
        name === 'all' || name === 'all-thin'
          ? {}
          : (e.ratio?.[cls[name]] ?? {});
      const k = [
        byClass[mod[model]],
        byClass[gemma],
        e.ratio_model[mod[model]],
        e.ratio_model[gemma],
      ].find(Number.isFinite);
      if (!Number.isFinite(k)) {
        left.push(`${model} ${name}`);
        continue;
      }
      const out = scale(row, k);
      if (row.bins) out.bins = row.bins.map((b) => scale(b, k));
      (models[model] ??= {})[name] = out;
    }
  }
  return { models, left };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [inFile, outFile, period, unscaled] = process.argv.slice(2);
  if (!inFile || !outFile || !period)
    throw Error(
      'usage: node tools/model-usd-ranges-rescale.mjs <network-v1.json> <out json> "<period>" [unscaled poll .ts]',
    );
  const from = unscaled ?? path.join(root, 'lib/model-usd-ranges.ts');
  // Node strips the types of the generated .ts file itself.
  const { MODEL_USD_RANGES: ranges } = await import(pathToFileURL(from).href);
  if (/scaled/i.test(ranges.period))
    throw Error(
      `${from} is already scaled (${ranges.period}); pass the unscaled poll as the 4th argument`,
    );
  const { models, left } = rescale(
    ranges,
    JSON.parse(fs.readFileSync(inFile, 'utf8')),
  );
  // The input shape of tools/model-usd-ranges.mjs: bin labels at the top, `bins` per row.
  fs.writeFileSync(
    outFile,
    JSON.stringify(
      {
        built: ranges.built,
        min_macs: 3,
        min_bin_windows: 12,
        bins: LABELS,
        models,
      },
      null,
      1,
    ),
  );
  console.log(
    `wrote ${outFile} (${period}): ${Object.keys(models).length} models; left out, no ratio at all: ${left.join(', ') || 'none'}`,
  );
}
