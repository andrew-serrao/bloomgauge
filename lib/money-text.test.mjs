// Money as text, one rule on both sides (the 1.63 consistency audit): the dashboard's money
// (components/dashboard/shared.tsx, Intl.NumberFormat) and the Mac's menubar_glance.money wrote
// $6.385 as "$6.39" and "$6.38", and a negative as "-$0.034" and "$-0.034". The shared cases are
// the Intl output; native/test_menubar_glance.py runs the Mac's side against the same file.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const file = JSON.parse(
  readFileSync(new URL('../native/money_text_cases.json', import.meta.url), 'utf8'),
);
const shared = readFileSync(
  new URL('../components/dashboard/shared.tsx', import.meta.url),
  'utf8',
);

// The two formats shared.tsx builds, read from its source so a change there fails this test.
const cents = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});
const small = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
  minimumSignificantDigits: 2,
  maximumSignificantDigits: 2,
});
const money = (n) => (n === 0 || Math.abs(n) >= 0.1 ? cents.format(n) : small.format(n));

test('shared.tsx still builds the two formats the cases come from', () => {
  assert.match(shared, /const cents = new Intl\.NumberFormat\('en-US', \{[^}]*minimumFractionDigits: 2,[^}]*maximumFractionDigits: 2,/s);
  assert.match(shared, /const small = new Intl\.NumberFormat\('en-US', \{[^}]*minimumSignificantDigits: 2,[^}]*maximumSignificantDigits: 2,/s);
  assert.match(shared, /n === 0 \|\| Math\.abs\(n\) >= 0\.1/);
});

test('the shared cases are the dashboard’s money, value for value', () => {
  for (const [value, text] of file.cases) assert.equal(money(value), text, String(value));
});
