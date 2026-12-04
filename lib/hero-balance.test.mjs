// The hero's balance line (Andrew, Oct 6 round 2): "Balance $12.34 · Lifetime $56.78" as one
// small line under the tokens graph, the tiles' detail behind its ⓘ; the Balance and
// Lifetime tiles off the first page but still in Edit layout.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    if (
      (specifier.startsWith('./') || specifier.startsWith('../')) &&
      parent.startsWith(root.href) &&
      !parent.includes('/node_modules/')
    ) {
      const base = fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
});

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const { balanceInfo, balanceLine, lifetimeShown } =
  await import('./hero-balance.ts');
const {
  dashboardWidgets,
  defaultDashboardLayout,
  readDashboardLayout,
  serializeDashboardLayout,
} =
  await import('./dashboard-layout.ts');

const money = (n) => (n == null ? '—' : `$${n.toFixed(2)}`);
const num = (n) => (n == null ? '—' : String(n));

test('one line: Balance, and Lifetime only when it differs and is known', () => {
  assert.equal(
    balanceLine({ balance: 12.34, lifetime: 56.78 }, money),
    'Balance $12.34 · Lifetime $56.78',
  );
  // Nothing withdrawn yet: one figure says it all.
  assert.equal(
    balanceLine({ balance: 75.78, lifetime: 75.78 }, money),
    'Balance $75.78',
  );
  assert.equal(balanceLine({ balance: 75.78, lifetime: null }, money), 'Balance $75.78');
  assert.equal(balanceLine({ balance: 75.78, lifetime: NaN }, money), 'Balance $75.78');
  // Never a wrong figure: unknown reads as a dash, never $0.
  assert.equal(balanceLine({ balance: null, lifetime: null }, money), 'Balance —');
  assert.equal(balanceLine(undefined, money), 'Balance —');
  assert.equal(
    balanceLine({ balance: null, lifetime: 56.78 }, money),
    'Balance — · Lifetime $56.78',
  );
  assert.equal(lifetimeShown({ balance: 1, lifetime: 2 }), true);
  assert.equal(lifetimeShown({ balance: 2, lifetime: 2 }), false);
  assert.equal(lifetimeShown(undefined), false);
});

test('the ⓘ carries what the two tiles said', () => {
  assert.equal(
    balanceInfo({ balance: 75.78, lifetime: 75.78, count: 388150 }, 'Just now', num),
    'Balance confirmed by Darkbloom, synced every 20 s · Just now. Lifetime is the same: nothing withdrawn yet · 388150 credits.',
  );
  assert.equal(
    balanceInfo({ balance: 12.34, lifetime: 56.78, count: 9 }, '15s ago', num),
    'Balance confirmed by Darkbloom, synced every 20 s · 15s ago. Lifetime: account total · 9 credited entries.',
  );
  assert.equal(
    balanceInfo({ balance: 12.34, lifetime: null }, 'Not received', num),
    'Balance confirmed by Darkbloom, synced every 20 s · Not received.',
  );
  assert.equal(
    balanceInfo(undefined, 'Not received', num),
    'Balance confirmed by Darkbloom, synced every 20 s · Not received.',
  );
});

test('1.62 polish: the Pulse repeats no Balance, Today or Model controls link; the glance above has them', () => {
  const hero = read('../components/dashboard/earnings-pulse.tsx');
  // No corner balance line, no "Model controls →" in the heading, no " · Today $X" suffix.
  assert.doesNotMatch(hero, /HeroBalanceLine|pulse-hero-heading-side/);
  assert.doesNotMatch(hero, /Model controls →|navigate\('now#controls'\)/);
  assert.doesNotMatch(hero, /Today \$\{money|todayTotal/);
  assert.doesNotMatch(hero, /account\?: AccountMoney/);
  const page = read('../app/page.tsx');
  const pulse = page.slice(page.indexOf('<EarningsPulse'));
  assert.doesNotMatch(pulse.slice(0, pulse.indexOf('/>')), /account=/);
  // The glance, in Simple and Full, keeps Balance, Today and its one link to Control → Now.
  const glance = read('../components/dashboard/home-glance.tsx');
  assert.match(glance, /<Total label="Balance" value=\{money\(account\?\.balance\)\} \/>/);
  assert.match(glance, /<Total label="Today" /);
  assert.match(glance, /onClick=\{\(\) => navigate\('now'\)\}/);
  // The balance's own copy stays in Edit layout's Balance tile.
  assert.match(page, /label="Balance"/);
});

test('the Balance and Lifetime tiles leave the first page but stay in Edit layout', () => {
  for (const mobile of [false, true]) {
    const d = defaultDashboardLayout(mobile);
    assert.ok(d.hidden.includes('balance'));
    assert.ok(d.hidden.includes('lifetime'));
    assert.ok(d.order.includes('balance'));
    assert.ok(d.order.includes('lifetime'));
  }
  assert.ok(dashboardWidgets.some((w) => w.id === 'balance' && w.tile));
  assert.ok(dashboardWidgets.some((w) => w.id === 'lifetime' && w.tile));
  // A layout saved before the hero carried the balance showed the tiles: they leave it too
  // (Andrew, Oct 6 round 3: "that redundant and massive bar" stayed on his saved Overview).
  const saved = JSON.stringify({
    version: 1,
    order: ['pulse', 'balance', 'lifetime', 'demand', 'daily'],
    hidden: [],
  });
  const gone = readDashboardLayout(saved, false);
  assert.ok(gone.hidden.includes('balance'));
  assert.ok(gone.hidden.includes('lifetime'));
  assert.deepEqual(gone.order.slice(0, 3), ['pulse', 'balance', 'lifetime']);
  // Someone who adds one back from Edit layout keeps it: the save says so, and reads back.
  const shown = { ...gone, hidden: gone.hidden.filter((id) => id !== 'balance') };
  const again = serializeDashboardLayout(shown);
  assert.match(again, /"moneyTiles":"kept"/);
  const kept = readDashboardLayout(again, false);
  assert.ok(!kept.hidden.includes('balance'));
  assert.ok(kept.hidden.includes('lifetime'));
  // A save with both hidden carries no such mark: a later update may still change the default.
  assert.doesNotMatch(serializeDashboardLayout(gone), /moneyTiles/);
  // The tiles themselves are still rendered when shown (the fold for Lifetime = Balance too).
  const page = read('../app/page.tsx');
  assert.match(page, /case 'balance':/);
  assert.match(page, /label="Balance"/);
  assert.match(page, /hide: 'lifetime', into: 'balance'/);
});
