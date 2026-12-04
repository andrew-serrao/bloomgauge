import test from 'node:test';
import assert from 'node:assert/strict';
import {
  actualText,
  latestIndex,
  readNetworkVolume,
  usualText,
  volumeHeadline,
} from './network-volume.ts';

const H = 3600;
const lines = (v) => ({ requests: v, prompt: v, completion: v, pay: v });
const body = (indexes, extra = {}) => ({
  live: true,
  bucketSeconds: 4 * H,
  span: 7 * 24 * H,
  buckets: indexes.map((idx, i) => ({
    from: i * 4 * H,
    to: (i + 1) * 4 * H,
    open: i === indexes.length - 1,
    values: lines(idx === null ? null : idx * 10),
    index: typeof idx === 'object' && idx !== null ? idx : lines(idx),
  })),
  usual: {
    requests: { value: 10, from: 'before' },
    prompt: { value: 10, from: 'before' },
    completion: { value: 10, from: 'before' },
    pay: { value: 10, from: 'before' },
  },
  usualPeriod: { before: [0, 1], shown: [1, 2] },
  markers: [
    { at: 5, kind: 'event', label: 'Spam fix' },
    { at: 6, kind: 'odd', label: 'x' },
  ],
  coverageStart: 0,
  at: 100,
  ...extra,
});

test('readNetworkVolume rejects a wrong answer and keeps nulls', () => {
  assert.throws(() => readNetworkVolume({ live: true }));
  const v = readNetworkVolume(body([100, null, 50]));
  assert.equal(v.buckets.length, 3);
  assert.equal(v.buckets[1].index.completion, null);
  assert.equal(v.buckets[2].open, true);
  assert.equal(v.usual.pay.from, 'before');
  assert.deepEqual(v.markers, [{ at: 5, kind: 'event', label: 'Spam fix' }]);
});

test('latestIndex takes the last bucket with a reading, per line', () => {
  const v = readNetworkVolume(
    body([lines(90), { requests: 80, prompt: 70, completion: 60, pay: null }]),
  );
  const last = latestIndex(v);
  assert.equal(last.completion.value, 60);
  assert.equal(last.pay.value, 90);
});

test('the headline leads with pay per Mac over the last quarter of closed buckets', () => {
  const idx = [...Array(9).fill(100), 50, 50, 50, null];
  const v = readNetworkVolume(body(idx));
  const h = volumeHeadline(v);
  assert.equal(h.tone, 'down');
  assert.equal(
    h.text,
    'Over the last 12 hours, pay per Mac is at 50%, output tokens at 50% and requests at 50% of the week before.',
  );
});

test('no headline while every bucket is still open', () => {
  assert.equal(volumeHeadline(readNetworkVolume(body([100]))), null);
});

test('without pay on the same usual period, output tokens lead', () => {
  const v = readNetworkVolume(body(Array(5).fill(130)));
  v.usual.pay.from = 'shown';
  const h = volumeHeadline(v);
  assert.equal(h.tone, 'up');
  assert.match(
    h.text,
    /^Over the last 4 hours, output tokens are at 130% and requests at 130% of the week before\.$/,
  );
});

test('plain words for the usual level and actual figures', () => {
  assert.equal(usualText(7 * 24 * H, 'before'), 'the week before');
  assert.equal(usualText(24 * H, 'before'), 'the day before');
  assert.equal(usualText(3 * 24 * H, 'shown'), 'the 3 days shown on average');
  assert.equal(actualText('pay', 0.0167), '1.67¢ per Mac-hour');
  assert.equal(actualText('requests', 210000), '210k an hour');
  assert.equal(actualText('prompt', null), 'no reading');
});
