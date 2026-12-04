// Models screens use the approved glossary's words (Andrew, Oct 6: work/onboarding-2026-09-30/
// TRIM-UI.md "GLOSSARY"): Load for requests per warm Mac, ×usual and vs home as numbers, the one
// state word per Mac, no "pace", tokens per hour. Reads the component text; comments are ignored.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const read = (path) =>
  fs
    .readFileSync(new URL(`../${path}`, import.meta.url), 'utf8')
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/(^|[^:])\/\/.*$/gm, '$1');
const MODELS = [
  'autopilot-card',
  'demand-alerts',
  'demand-auto',
  'demand-baselines',
  'earnings-outlook',
  'manager-status',
  'manual-model',
  'model-demand',
  'model-history',
  'model-research',
  'optimizer-control',
  'optimizer-intro',
  'optimizer-live',
  'optimizer-plan',
  'optimizer-tab',
  'switch-rules',
  'switch-rules-curves',
  'switch-rules-row',
  'switch-rules-week',
].map((name) => [name, read(`components/dashboard/${name}.tsx`)]);

test('Models screens: no "pace", no old state words, no load / warm', () => {
  for (const [name, text] of MODELS) {
    assert.doesNotMatch(text, /\bpace\b/i, name);
    assert.doesNotMatch(text, /Warm and ready|Running · ready|Ready · idle/, name);
    assert.doesNotMatch(text, /load ?\/ ?warm|per warm provider/i, name);
    // Model demand sits on Analysis › Network since 1.63: its capacity is the network's,
    // which reads "network tokens/s" (one-name-labels.test.mjs).
    if (name !== 'model-demand')
      assert.doesNotMatch(text, /\btok(ens)? ?\/ ?s\b|output tok \/ s/i, name);
    else assert.doesNotMatch(text, /(?<!network )\btok(ens)? ?\/ ?s\b/i, name);
    assert.doesNotMatch(text, /per (ready|tracked) hour|\/ warm h\b/i, name);
    // Ratios come from lib/glossary.ts (vsHome, timesUsual), never hand-built.
    assert.doesNotMatch(text, /\)\}?× (home|usual)\b/, name);
  }
});

test('Switch rules: Load and ×usual on the chip (never a pay-zone word), ×usual under the bar', () => {
  const row = read('components/dashboard/switch-rules-row.tsx');
  // Andrew, Oct 6: Fair / Good / Great are pay zones only; on Rules load is "0.5× usual".
  assert.match(row, /Load \{pressureText\(model\.pressureNow\)\}/);
  assert.match(row, /timesUsual\(model\.pressureNow \/ model\.usual\)/);
  assert.doesNotMatch(row, /zoneWord|'Great'|'Good'|'Fair'|below Fair/);
  assert.doesNotMatch(row, /now \{pressureText/);
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(page, /timesUsual\(homeModel\.pressureNow \/ homeModel\.usual\)/);
  assert.doesNotMatch(page, /\$\{homeZone\} zone/);
});

test('the Manager card and Model controls use the glossary state words', () => {
  const manual = read('components/dashboard/manual-model.tsx');
  for (const word of ["'Serving'", "'Loading'", "'Switching'", "'Stopped'", "'Not earning'"])
    assert.ok(manual.includes(word), word);
  assert.doesNotMatch(manual, /'In progress'|'Warming up'|'Not ready yet'/);
  const lib = read('lib/optimizer-manager.ts');
  assert.doesNotMatch(lib, /label: '(Warm and ready|Warming up|Not ready)'/);
});
