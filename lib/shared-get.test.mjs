import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      specifier === './refresh-signal' ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { forgetShared, sharedGet } = await import('./shared-get.ts');
const { requestRefresh, resetRefreshSignal } =
  await import('./refresh-signal.ts');

test('pollers within the window share one request; a write forces the next read', async () => {
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return new Response(JSON.stringify({ n: calls }));
  };
  assert.deepEqual(await sharedGet('/x', 20000), { n: 1 });
  assert.deepEqual(await sharedGet('/x', 20000), { n: 1 });
  forgetShared('/x');
  assert.deepEqual(await sharedGet('/x', 20000), { n: 2 });
  assert.equal(calls, 2);
});

test('one caller aborting does not cancel the shared request; failures are not cached', async () => {
  let calls = 0,
    release;
  globalThis.fetch = () => {
    calls++;
    return new Promise((r) => {
      release = () => r(new Response('{"ok":true}'));
    });
  };
  const aborted = new AbortController();
  const first = sharedGet('/y', 20000, aborted.signal),
    second = sharedGet('/y', 20000);
  aborted.abort();
  await assert.rejects(first);
  release();
  assert.deepEqual(await second, { ok: true });
  globalThis.fetch = async () => {
    calls++;
    throw new TypeError('offline');
  };
  await assert.rejects(sharedGet('/z', 20000));
  globalThis.fetch = async () => {
    calls++;
    return new Response('{"back":1}');
  };
  assert.deepEqual(await sharedGet('/z', 20000), { back: 1 });
  assert.equal(calls, 3);
});

test('a refresh request makes earlier shared responses stale, then cards share the new one', async () => {
  resetRefreshSignal();
  let calls = 0;
  globalThis.fetch = async () => {
    calls++;
    return new Response(JSON.stringify({ n: calls }));
  };
  assert.deepEqual(await sharedGet('/refreshed', 60000), { n: 1 });
  assert.deepEqual(await sharedGet('/refreshed', 60000), { n: 1 });
  // Nothing is polling in this test, so the refresh resolves at once.
  assert.deepEqual(await requestRefresh(), { total: 0, ok: 0, failed: 0 });
  assert.deepEqual(await sharedGet('/refreshed', 60000), { n: 2 });
  assert.deepEqual(await sharedGet('/refreshed', 60000), { n: 2 });
  assert.equal(calls, 2);
  resetRefreshSignal();
});

test('a slow read can be given longer than the default 10 s', async (t) => {
  const timeouts = [];
  const original = AbortSignal.timeout;
  t.after(() => {
    AbortSignal.timeout = original;
  });
  AbortSignal.timeout = (ms) => {
    timeouts.push(ms);
    return new AbortController().signal;
  };
  globalThis.fetch = async () => new Response('{}');
  await sharedGet('/default-timeout', 1000);
  await sharedGet('/zones-timeout', 1000, undefined, (r) => r.json(), 25000);
  assert.deepEqual(timeouts, [10000, 25000]);
});
