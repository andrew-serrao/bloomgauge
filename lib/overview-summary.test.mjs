import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { todayTotal } from './overview-summary.ts';

test('today sums confirmed hours since local midnight', () => {
  const now = new Date(2026, 8, 25, 15, 30).getTime() / 1000;
  const midnight = new Date(2026, 8, 25).getTime() / 1000;
  assert.equal(
    todayTotal(
      [
        { at: midnight - 3600, usd: 5 },
        { at: midnight, usd: 0.5 },
        { at: midnight + 3600, usd: 0.25 },
      ],
      now,
    ),
    0.75,
  );
  assert.equal(todayTotal(undefined, now), null);
});

test('while the setup card shows, the hero says “Not serving yet”, not an alarm', () => {
  // The hero's Serving reading (the summary line left Overview in beta 55).
  assert.match(
    readFileSync(new URL('../app/page.tsx', import.meta.url), 'utf8'),
    /settingUp=\{!!darkbloomSetup\?\.show\}/,
  );
  assert.match(
    readFileSync(
      new URL('../components/dashboard/earnings-pulse.tsx', import.meta.url),
      'utf8',
    ),
    /settingUp\s*\?\s*'Not serving yet'/,
  );
});
