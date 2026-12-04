// The pay chart's window (1 d, 3 d, 7 d or 30 d, Andrew Oct 22): one word kept in this browser's
// localStorage and shared by every screen that draws the chart; a day when nothing, or nothing
// readable, is kept.
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';
import test, { afterEach } from 'node:test';

registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});

const KEY = 'bloom.pay-over-time.window';
const store = await import('./pay-window-store.ts');
/** The store as a page just opened it: its remembered window is read again from storage. */
const open = () => {
  store.resetPayWindow();
  return store;
};

/** A localStorage holding `kept`; `blocked` makes every read and write throw (a private window). */
function storage(kept, blocked = false) {
  const items = new Map(Object.entries(kept));
  const guard =
    (fn) =>
    (...args) => {
      if (blocked) throw new Error('storage is blocked');
      return fn(...args);
    };
  globalThis.localStorage = {
    getItem: guard((key) => items.get(key) ?? null),
    setItem: guard((key, value) => void items.set(key, String(value))),
  };
  return items;
}

afterEach(() => {
  delete globalThis.localStorage;
  delete globalThis.window;
});

test('a day when nothing is kept; a kept window is read back; anything else is the day', () => {
  storage({});
  assert.equal(open().getPayWindow(), '1d');
  for (const win of ['1d', '3d', '7d', '30d']) {
    storage({ [KEY]: win });
    assert.equal(open().getPayWindow(), win);
  }
  for (const bad of ['24h', '7D', '', 'null', '__proto__']) {
    storage({ [KEY]: bad });
    assert.equal(open().getPayWindow(), '1d', bad);
  }
});

test('picking a window keeps it for the next visit and tells every screen showing the chart', () => {
  const items = storage({});
  open();
  const heard = [];
  const stop = store.subscribePayWindow(() => heard.push(store.getPayWindow()));
  store.setPayWindow('30d');
  assert.equal(store.getPayWindow(), '30d');
  assert.equal(items.get(KEY), '30d');
  // The same pick again is no change: nothing to redraw.
  store.setPayWindow('30d');
  store.setPayWindow('3d');
  assert.deepEqual(heard, ['30d', '3d']);
  stop();
  store.setPayWindow('7d');
  assert.deepEqual(heard, ['30d', '3d']);
  assert.equal(open().getPayWindow(), '7d');
});

test('blocked storage: the day, and a pick still lasts for the visit', () => {
  storage({}, true);
  open();
  assert.equal(store.getPayWindow(), '1d');
  const heard = [];
  const stop = store.subscribePayWindow(() => heard.push(store.getPayWindow()));
  assert.doesNotThrow(() => store.setPayWindow('7d'));
  assert.equal(store.getPayWindow(), '7d');
  assert.deepEqual(heard, ['7d']);
  stop();
});

test('a pick in another window of the same browser is followed; other keys are not', () => {
  const items = storage({});
  let onStorage = null;
  globalThis.window = {
    addEventListener(type, handler) {
      if (type === 'storage') onStorage = handler;
    },
  };
  open();
  const heard = [];
  const stop = store.subscribePayWindow(() => heard.push(store.getPayWindow()));
  assert.equal(store.getPayWindow(), '1d');
  items.set(KEY, '30d');
  onStorage({ key: 'bloom.something.else' });
  assert.deepEqual(heard, []);
  assert.equal(store.getPayWindow(), '1d');
  onStorage({ key: KEY });
  assert.deepEqual(heard, ['30d']);
  // Storage cleared (key null) reads again: nothing kept is the day.
  items.clear();
  onStorage({ key: null });
  assert.deepEqual(heard, ['30d', '1d']);
  stop();
});
