#!/usr/bin/env node
// Turns the hosted network view (the public file: zones, gemma_typical) into the per-class table
// that tools/pay-zone-table.mjs reads, so the shipped fallback pay zones can be rebuilt from the
// site's data when BK Strategy Lab's per-provider poll is not there (it stopped on Oct 23). Owner
// tool; never bundled.
//
//     node tools/pay-zone-from-network.mjs <network-v1.json> <out payzones.json> [--classes "M5 Pro|48,M5 Max|64"]
//     node tools/pay-zone-table.mjs <out payzones.json> "<period>" <as-of YYYY-MM-DD>
//
// Output, per class, as payzones.json has it: gemma_typical_usd_h (the file's gemma_typical) and
// models[short key] = { bins: [[label, windows, usd], ...], good_from, great_from }. A bin counts
// from 12 windows (usd null under it, as the app reads the file). good_from / great_from use the
// same rule as the tool and the card: the lowest pressure from which the mean stays at or above
// 1x / 2x the class's typical. Classes: the ones already in native/pay_zone_table.json, or --classes.
// A class without a gemma_typical, and a model without a usable bin, are left out.
//
// When the file carries `epoch` (the site's zones and typical stand on the pay since a change, see
// lib/network-view.ts PAY_EPOCH in the site repo), the table is that pay; without it, the newest 31
// days at equal weight.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { threshold } from './pay-zone-table.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const LABELS = [
  '<0.1',
  '0.1-0.25',
  '0.25-0.5',
  '0.5-0.75',
  '0.75-1',
  '1-1.5',
  '1.5-2',
  '2+',
];
export const MIN_BIN_WINDOWS = 12;
// lib/pay-zones.ts SHORT (the card's keys); a test keeps the two in step.
export const SHORT = {
  'gemma-4-26b-qat-4bit': 'gemma',
  'gpt-oss-20b': 'gpt-oss',
  'EigenLabs/Qwen3.8-27B-4bit-mtp': 'qwen3.8',
  'qwen3.5-35b-a3b': 'qwen3.5-35b',
  'Qwen3.5-9B': 'qwen3.5-9b',
  'nvidia-nemotron-3.5-lightning': 'nemotron',
  'qwen3.6-35b-a3b-vl-mtp-mxfp8': 'qwen3.6',
  'ternary-bonsai-2-27b': 'bonsai',
  'EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit': 'bonsai-9b',
  'mimo-v2.6-flash-mopd': 'mimo',
  'nvidia-nemotron-3.5-super': 'nemotron-super',
  'glm-5.3-flash': 'glm',
  'gemma-4-26b-8bit': 'gemma-8bit',
};
const finite = (v) => typeof v === 'number' && Number.isFinite(v);

export function payzones(file, classes) {
  if (
    !Array.isArray(file.classes) ||
    !Array.isArray(file.models) ||
    !file.zones
  )
    throw Error('not a network view file (classes, models, zones)');
  const out = {};
  file.classes.forEach((cls, ci) => {
    if (classes && !classes.includes(cls)) return;
    const typical = file.gemma_typical?.[ci];
    if (!(finite(typical) && typical > 0)) return;
    const models = {};
    for (const [mi, bins] of Object.entries(file.zones[ci] ?? {})) {
      if (file.zones_method?.[ci]?.[mi] === 'legacy') continue;
      const model = file.models[mi];
      if (!model || !Array.isArray(bins) || bins.length !== LABELS.length)
        continue;
      const rows = bins.map((b, i) => [
        LABELS[i],
        Array.isArray(b) && finite(b[0]) ? b[0] : 0,
        Array.isArray(b) && finite(b[1]) && b[0] >= MIN_BIN_WINDOWS
          ? b[1]
          : null,
      ]);
      if (!rows.some((r) => r[2] !== null)) continue;
      models[SHORT[model] ?? model] = {
        bins: rows,
        good_from: threshold(rows, typical, 1),
        great_from: threshold(rows, typical, 2),
      };
    }
    if (Object.keys(models).length)
      out[cls] = { gemma_typical_usd_h: typical, models };
  });
  return out;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const [inFile, outFile, ...rest] = process.argv.slice(2);
  if (!inFile || !outFile)
    throw Error(
      'usage: node tools/pay-zone-from-network.mjs <network-v1.json> <out payzones.json> [--classes "a,b"]',
    );
  const at = rest.indexOf('--classes');
  const classes =
    at >= 0
      ? rest[at + 1].split(',')
      : Object.keys(
          JSON.parse(
            fs.readFileSync(
              path.join(root, 'native/pay_zone_table.json'),
              'utf8',
            ),
          ).classes,
        );
  const file = JSON.parse(fs.readFileSync(inFile, 'utf8'));
  const data = payzones(file, classes);
  fs.writeFileSync(outFile, JSON.stringify(data, null, 1));
  console.log(
    `wrote ${outFile}: ${Object.keys(data).length} of ${classes.length} classes` +
      (file.epoch
        ? `, on the pay since ${file.epoch.at}`
        : ', no epoch in the file'),
  );
  const missing = classes.filter((c) => !data[c]);
  if (missing.length)
    console.log('left out (no typical or no usable bin):', missing.join(', '));
}
