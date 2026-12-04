import test from 'node:test';
import assert from 'node:assert/strict';
const { readViewMode, writeViewMode, pagesForMode, simpleHiddenScreens } =
  await import('./view-mode.ts');

test('nothing saved, or anything unknown, reads as Full', () => {
  for (const raw of [null, undefined, '', 'full', 'SIMPLE', '1'])
    assert.equal(readViewMode(raw), 'full');
  assert.equal(readViewMode('simple'), 'simple');
});
test('the saved word round-trips', () => {
  for (const mode of ['simple', 'full'])
    assert.equal(readViewMode(writeViewMode(mode)), mode);
});
const pages = [
  ['now', 'Now'],
  ['rule', 'Rules'],
];
test('Full lists every page', () => {
  assert.deepEqual(pagesForMode(pages, 'full', 'now'), pages);
});
test('Simple drops the hidden pages but keeps the one on screen', () => {
  assert.ok(simpleHiddenScreens.includes('rule'));
  assert.deepEqual(pagesForMode(pages, 'simple', 'now'), [['now', 'Now']]);
  assert.deepEqual(pagesForMode(pages, 'simple', 'rule'), pages);
});
