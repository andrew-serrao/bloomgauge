// The one "Share anonymous usage data" switch (lib/usage-data.ts; Andrew, Oct 3: "keep it
// simpler"): on while either part is on, on turns both on, off turns both off (pay summaries
// first, and feature counts even when that part couldn't change), the phone only off; and the
// thank-you after a yes, once. No network: a stub Mac.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
// The bundler's resolution: extensionless .ts imports between lib files.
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

const {
  MAC_ONLY,
  THANKS_KEY,
  THANKS_MS,
  claimThanks,
  readUsageData,
  setUsageData,
  usageDataSwitch,
} = await import('./usage-data.ts');

const counts = (on, extra = {}) => ({
  available: true,
  on,
  counting: on,
  ask: false,
  askFor: [],
  ...extra,
});
const pay = (on, extra = {}) => ({
  schema: 2,
  available: true,
  on,
  macsLikeThis: 3,
  ...extra,
});

/** A stub Mac: the two parts' state, every request in order, and answers that can refuse. */
function mac({
  countsOn = false,
  payOn = false,
  phone = false,
  payOff = 204,
} = {}) {
  const state = { counts: countsOn, pay: payOn };
  const calls = [];
  const json = (value, status = 200) =>
    new Response(JSON.stringify(value), { status });
  const fetcher = async (url, init = {}) => {
    const method = init.method ?? 'GET';
    const body = init.body ? JSON.parse(init.body) : null;
    calls.push({ url, method, body, action: init.headers?.['X-Bloom-Action'] });
    if (url === '/api/feature-counts') {
      if (method === 'GET') return json(counts(state.counts));
      if (phone && body.on) return json({ status: 'mac_only' }, 403);
      state.counts = body.on;
      return json(counts(state.counts));
    }
    if (url === '/api/pay-sharing') {
      if (method === 'GET') return json(pay(state.pay));
      if (phone && body.enabled)
        return json({ error: 'Turn this on in BloomGauge on your Mac.' }, 403);
      if (!body.enabled && payOff !== 204)
        return json(
          {
            error: 'A change is still being sent. Wait a moment and try again.',
          },
          payOff,
        );
      state.pay = body.enabled;
      return json(pay(state.pay));
    }
    throw new Error('unexpected ' + url);
  };
  return { state, calls, fetcher };
}

const posts = (calls) =>
  calls.filter((c) => c.method === 'POST').map((c) => [c.url, c.body]);

test('on while either part is on; available while either can change', () => {
  assert.deepEqual(
    [
      usageDataSwitch(counts(false), pay(false)).on,
      usageDataSwitch(counts(true), pay(false)).on,
      usageDataSwitch(counts(false), pay(true)).on,
      usageDataSwitch(counts(true), pay(true)).on,
    ],
    [false, true, true, true],
  );
  // The setup preview or a test build: neither part, no switch.
  const none = usageDataSwitch(
    counts(true, { available: false }),
    pay(true, { available: false }),
  );
  assert.deepEqual([none.available, none.on], [false, false]);
  assert.equal(usageDataSwitch(null, pay(true)).on, true);
  assert.equal(usageDataSwitch(null, null).available, false);
});

test('its line says when pay summaries are off while it shows on (an earlier no to them)', () => {
  assert.deepEqual(
    [
      usageDataSwitch(counts(false), pay(false)).payOff,
      usageDataSwitch(counts(true), pay(false)).payOff,
      usageDataSwitch(counts(false), pay(true)).payOff,
      usageDataSwitch(counts(true), pay(true)).payOff,
      usageDataSwitch(counts(true), null).payOff,
      usageDataSwitch(counts(true), pay(false, { available: false })).payOff,
    ],
    [false, true, false, false, false, false],
  );
});

test('a Mac that declined pay summaries: on (usage data), and its part stays off until off and on', async () => {
  const m = mac({ countsOn: true, payOn: false });
  let value = await readUsageData(AbortSignal.timeout(1000), m.fetcher);
  assert.equal(value.on, true);
  assert.equal(value.pay.on, false); // nothing turned it on
  assert.equal(value.payOff, true); // and the switch's line says so
  ({ value } = await setUsageData(false, value, m.fetcher));
  assert.deepEqual(m.state, { counts: false, pay: false });
  ({ value } = await setUsageData(true, value, m.fetcher));
  assert.deepEqual(m.state, { counts: true, pay: true });
  assert.equal(value.on, true);
  assert.equal(value.payOff, false);
});

test('on turns both on (usage data first); off turns both off (pay summaries first)', async () => {
  const m = mac();
  const start = await readUsageData(AbortSignal.timeout(1000), m.fetcher);
  let { value, error } = await setUsageData(true, start, m.fetcher);
  assert.equal(error, '');
  assert.deepEqual(
    [value.on, value.counts.on, value.pay.on],
    [true, true, true],
  );
  ({ value, error } = await setUsageData(false, value, m.fetcher));
  assert.equal(error, '');
  assert.deepEqual(
    [value.on, value.counts.on, value.pay.on],
    [false, false, false],
  );
  assert.deepEqual(posts(m.calls), [
    ['/api/feature-counts', { action: 'set', on: true }],
    ['/api/pay-sharing', { enabled: true }],
    ['/api/pay-sharing', { enabled: false }],
    ['/api/feature-counts', { action: 'set', on: false }],
  ]);
  assert.deepEqual(
    m.calls.filter((c) => c.method === 'POST').map((c) => c.action),
    ['feature-counts', 'pay-sharing', 'pay-sharing', 'feature-counts'],
  );
});

test('off never stops halfway: pay summaries the Mac couldn’t change still turn feature counts off', async () => {
  // The Mac turns pay summaries off at once even offline (it deletes the website's copy when
  // the website answers); a refusal (a send still in progress) is said, and usage data still
  // goes off.
  const m = mac({ countsOn: true, payOn: true, payOff: 409 });
  const start = await readUsageData(AbortSignal.timeout(1000), m.fetcher);
  const { value, error } = await setUsageData(false, start, m.fetcher);
  assert.equal(
    error,
    'A change is still being sent. Wait a moment and try again.',
  );
  assert.deepEqual(m.state, { counts: false, pay: true });
  assert.deepEqual(posts(m.calls), [
    ['/api/pay-sharing', { enabled: false }],
    ['/api/feature-counts', { action: 'set', on: false }],
  ]);
  assert.equal(value.counts.on, false);
  assert.equal(value.on, true); // the pay part still says on: the switch shows it
});

test('the phone: off works, on is refused before anything changes', async () => {
  const m = mac({ countsOn: true, payOn: true, phone: true });
  let value = await readUsageData(AbortSignal.timeout(1000), m.fetcher);
  ({ value } = await setUsageData(false, value, m.fetcher));
  assert.deepEqual(m.state, { counts: false, pay: false });
  const refused = await setUsageData(true, value, m.fetcher);
  assert.equal(refused.error, MAC_ONLY);
  assert.equal(MAC_ONLY, 'Turn this on in BloomGauge on your Mac.');
  assert.deepEqual(m.state, { counts: false, pay: false });
  assert.equal(refused.value.on, false);
});

test('a part this copy doesn’t have is left alone', async () => {
  const m = mac();
  const start = usageDataSwitch(
    counts(false),
    pay(false, { available: false }),
  );
  const { value } = await setUsageData(true, start, m.fetcher);
  assert.deepEqual(posts(m.calls), [
    ['/api/feature-counts', { action: 'set', on: true }],
  ]);
  assert.equal(value.on, true);
});

test('the thank-you: once in this browser, for a few seconds', () => {
  const saved = new Map();
  const store = {
    getItem: (key) => saved.get(key) ?? null,
    setItem: (key, value) => saved.set(key, value),
  };
  assert.equal(THANKS_MS, 4000);
  assert.equal(claimThanks(store), true);
  assert.equal(saved.get(THANKS_KEY), '1');
  assert.equal(claimThanks(store), false); // never again
  assert.equal(claimThanks(new Map()), false); // not even in this page load
});
