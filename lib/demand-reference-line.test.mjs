import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

// JMe via Andrew (Oct 3): on Demand trends, Load / warm provider always shows a line at 1,
// about one request per warm Mac.
test('Load / warm provider marks 1 request per warm Mac, always in view', () => {
  const demand = readFileSync(
    new URL('../components/dashboard/model-demand.tsx', import.meta.url),
    'utf8',
  );
  assert.match(
    demand,
    // Redesign pass 2: "warm" reads "serving" on Analysis.
    /metric === 'pressure'\s*\?\s*\{ y: 1, label: '1 request per Mac serving' \}\s*:\s*undefined/,
  );
  const shared = readFileSync(
    new URL('../components/dashboard/shared.tsx', import.meta.url),
    'utf8',
  );
  assert.match(shared, /<ReferenceLine[\s\S]*?ifOverflow="extendDomain"/);
});
