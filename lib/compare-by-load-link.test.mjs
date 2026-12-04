import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = (name) =>
  readFileSync(
    new URL(`../components/dashboard/${name}`, import.meta.url),
    'utf8',
  );

test('1.61 A4: the Model demand tile and the Earnings outlook link to Compare by load for their model', () => {
  assert.match(
    read('demand-glance.tsx'),
    /<CompareByLoadLink model=\{serving\} \/>/,
  );
  assert.match(
    read('earnings-outlook.tsx'),
    /<CompareByLoadLink model=\{selected\?\.model \?\? null\} \/>/,
  );
});

test('1.61 A4: the link asks for the table, then opens Analysis (page id history); an enrolled Mac has none', () => {
  const link = read('compare-by-load-link.tsx');
  assert.match(
    link,
    /requestAnalysisCompare\(model \?\? null\);\s*navigate\('history'\);/,
  );
  // Hidden until Autopilot's reading is in, and for a Mac whose Models tab is the notice and the
  // tile (no Analysis there).
  assert.match(
    link,
    /if \(!autopilot \|\| autopilotOwnsModels\(autopilot\)\) return null;/,
  );
});
