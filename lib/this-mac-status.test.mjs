import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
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
const { thisMacBase } = await import('./this-mac-status.ts');

const report = (extra = {}) => ({
  ready: true,
  switching: false,
  ratePerHour: 0.1,
  models: ['m'],
  recentPaidJobs: 2,
  reason: null,
  ...extra,
});

test('the same words as My Macs for the same summary', () => {
  assert.equal(thisMacBase(report()).base, 'Serving');
  assert.equal(thisMacBase(report({ recentPaidJobs: 0 })).base, 'Idle');
  assert.equal(thisMacBase(report({ switching: true })).base, 'Switching');
  assert.equal(thisMacBase(report({ ready: false })).base, 'Loading');
  assert.equal(thisMacBase(report({ ready: false, models: [] })).base, 'Stopped');
  assert.deepEqual(thisMacBase(report({ reason: 'by-you' })), {
    base: 'Stopped',
    reason: 'by-you',
    pause: null,
  });
  assert.equal(
    thisMacBase(report({ recentPaidJobs: 0, reason: 'not-routed' })).base,
    'Idle',
  );
});

test('a pause on purpose is Stopped to others and says who holds it here (Andrew, Oct 27)', () => {
  for (const by of ['battery', 'user', 'addon']) {
    assert.deepEqual(
      thisMacBase(report({ ready: false, models: [], reason: 'by-you', pause: by })),
      { base: 'Stopped', reason: 'by-you', pause: by },
    );
  }
  // Only a pause the app knows, and only while the Mac is Stopped.
  assert.equal(thisMacBase(report({ reason: 'by-you', pause: 'later' })).pause, null);
  assert.equal(thisMacBase(report({ reason: 'by-you', pause: 5 })).pause, null);
  assert.equal(thisMacBase(report({ pause: 'battery' })).pause, null);
});

test('anything unreadable is no word', () => {
  const none = { base: null, reason: null, pause: null };
  assert.deepEqual(thisMacBase(null), none);
  assert.deepEqual(thisMacBase({ ready: 'yes' }), none);
});
