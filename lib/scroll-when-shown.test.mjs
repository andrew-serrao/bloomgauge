import test from 'node:test';
import assert from 'node:assert/strict';
import { scrollWhenShown } from './scroll-when-shown.ts';

function harness() {
  const queue = [];
  return {
    queue,
    schedule: (look, ms) => {
      queue.push(ms, look);
    },
    run() {
      const delays = [];
      while (queue.length) {
        delays.push(queue.shift());
        queue.shift()();
      }
      return delays;
    },
  };
}
const card = (laidOut) => {
  const scrolled = [];
  return {
    scrolled,
    shown: laidOut,
    getClientRects() {
      return this.shown ? [{}] : [];
    },
    scrollIntoView(options) {
      scrolled.push(options);
    },
  };
};

test('scrolls once the card renders and is laid out', () => {
  const h = harness();
  const element = card(false);
  let looks = 0;
  scrollWhenShown(
    () => {
      looks += 1;
      if (looks === 3) element.shown = true; // the closed section opened
      return looks === 1 ? null : element; // the screen mounted
    },
    { block: 'start' },
    { schedule: h.schedule, delayMs: 50 },
  );
  assert.deepEqual(h.run(), [0, 50, 50]);
  assert.deepEqual(element.scrolled, [{ block: 'start' }]);
});

test('gives up after the last look without scrolling', () => {
  const h = harness();
  const element = card(false);
  scrollWhenShown(() => element, undefined, {
    schedule: h.schedule,
    tries: 4,
  });
  assert.equal(h.run().length, 4);
  assert.deepEqual(element.scrolled, []);
});

test('defaults to an instant scroll to the top of the card', () => {
  const h = harness();
  const element = card(true);
  scrollWhenShown(() => element, undefined, { schedule: h.schedule });
  h.run();
  assert.deepEqual(element.scrolled, [{ block: 'start', behavior: 'instant' }]);
});

test('stops looking once cancelled (the person scrolled), even if the card renders later', () => {
  const h = harness();
  const element = card(false);
  let stop = false;
  scrollWhenShown(() => element, undefined, {
    tries: 10,
    delayMs: 150,
    schedule: h.schedule,
    cancelled: () => stop,
  });
  // Two looks without the card, then the person scrolls, then the card appears.
  h.queue.shift();
  h.queue.shift()();
  h.queue.shift();
  h.queue.shift()();
  stop = true;
  element.shown = true;
  h.run();
  assert.deepEqual(element.scrolled, []);
});
