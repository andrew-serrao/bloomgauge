import assert from 'node:assert/strict';
import test from 'node:test';

const { DAY_KEY, snapshotKey } = await import('./analysis-snapshot.ts');

const ALL = JSON.stringify({ preset: 'all' });
const WEEK = JSON.stringify({ preset: '7d' });

test('the day key is the 24 h preset as the tab saves a range', () => {
  assert.equal(DAY_KEY, '{"preset":"24h"}');
});

test('every other screen reads the last day, whatever range Analysis was left on', () => {
  for (const rangeKey of [ALL, WEEK, DAY_KEY])
    assert.equal(snapshotKey({ analysis: false, rangeKey }), DAY_KEY);
});

test('Analysis reads the picked range on every view', () => {
  for (const rangeKey of [ALL, WEEK, DAY_KEY])
    assert.equal(snapshotKey({ analysis: true, rangeKey }), rangeKey);
});

test('hopping between Analysis views keeps one key: one read, nothing blanks', () => {
  // The key no longer depends on the view, so the tab's poll never restarts on a hop.
  assert.equal(snapshotKey.length, 1);
  const keys = new Set(
    ['best', 'model', 'best'].map(() =>
      snapshotKey({ analysis: true, rangeKey: ALL }),
    ),
  );
  assert.deepEqual([...keys], [ALL]);
});
