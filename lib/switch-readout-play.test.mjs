// What is drawn on the readout card and the one-shot motion with a change (1.61 G1).
import assert from 'node:assert/strict';
import test from 'node:test';
import { playReducer, startPlay } from './switch-readout-play.ts';

const six = (...states) => states;
const draw = (state, index, to, extra = {}) =>
  playReducer(state, {
    type: 'draw',
    index,
    id: ['check', 'restart', 'load', 'network', 'test', 'earn'][index],
    to,
    fact: '',
    animate: true,
    quiet: false,
    ...extra,
  });
const start = () =>
  startPlay(six('ok', 'active', 'pending', 'pending', 'pending', 'pending'));

test('a light turning green pops, sends up its caption and glows the timer', () => {
  const s = draw(start(), 1, 'ok', { fact: 'New session' });
  assert.equal(s.shown[1], 'ok');
  assert.deepEqual(s.fx, { 1: 'pop' });
  assert.deepEqual(
    s.bursts.map((b) => [b.index, b.text, b.tone]),
    [[1, 'New session', 'ok']],
  );
  assert.equal(s.glow, 1);
  assert.equal(s.finale, 0);
});

test('the last light turning green glows the whole card', () => {
  const s = draw(
    startPlay(six('ok', 'ok', 'ok', 'ok', 'ok', 'active')),
    5,
    'ok',
    { fact: 'Switched in 45.9 s' },
  );
  assert.equal(s.finale, 1);
  assert.equal(s.glow, 1);
});

test('a failed light shakes and says why; a held one says why without moving', () => {
  const bad = draw(start(), 2, 'bad', { fact: 'Out of memory' });
  assert.deepEqual(bad.fx, { 2: 'shake' });
  assert.deepEqual(
    bad.bursts.map((b) => [b.text, b.tone]),
    [['Out of memory', 'bad']],
  );
  const noWord = draw(start(), 2, 'bad');
  assert.equal(noWord.bursts[0].text, 'Failed');
  const held = draw(start(), 1, 'held', { fact: 'Until 6:04 PM' });
  assert.deepEqual(held.fx, {});
  assert.deepEqual(
    held.bursts.map((b) => [b.text, b.tone]),
    [['Until 6:04 PM', 'hold']],
  );
  assert.equal(draw(start(), 1, 'held').bursts[0].text, 'Held');
});

test('the first look, a new request and reduced motion draw at once and play nothing', () => {
  const s = draw(start(), 1, 'ok', { fact: 'New session', animate: false });
  assert.equal(s.shown[1], 'ok');
  assert.deepEqual(s.fx, {});
  assert.deepEqual(s.bursts, []);
  assert.equal(s.glow, 0);
});

test('a ready or checking model changes quietly', () => {
  const s = draw(start(), 1, 'ok', { fact: 'Running', quiet: true });
  assert.deepEqual(s.fx, { 1: 'pop' });
  assert.deepEqual(s.bursts, []);
  assert.equal(
    draw(startPlay(six('ok', 'ok', 'ok', 'ok', 'ok', 'active')), 5, 'ok', {
      quiet: true,
    }).finale,
    0,
  );
});

test('a change to the state a light already shows plays nothing', () => {
  const s = draw(start(), 0, 'ok', { fact: 'Cleared to go' });
  assert.deepEqual(s.fx, {});
  assert.deepEqual(s.bursts, []);
  assert.equal(s.glow, 0);
});

test('a caption has no fact, the motion ends, and each burst has its own key', () => {
  let s = draw(start(), 1, 'ok');
  assert.deepEqual(s.bursts, []);
  s = playReducer(s, { type: 'burst', index: 5, text: '+$0.0014' });
  s = playReducer(s, { type: 'burst', index: 5, text: '+$0.0003' });
  assert.deepEqual(
    s.bursts.map((b) => [b.index, b.text, b.tone]),
    [
      [5, '+$0.0014', 'ok'],
      [5, '+$0.0003', 'ok'],
    ],
  );
  assert.notEqual(s.bursts[0].key, s.bursts[1].key);
  s = playReducer(s, { type: 'burstEnd', key: s.bursts[0].key });
  assert.deepEqual(
    s.bursts.map((b) => b.text),
    ['+$0.0003'],
  );
  s = playReducer(s, { type: 'fxEnd', index: 1 });
  assert.deepEqual(s.fx, {});
});

test('motion that never got to play is forgotten, and what is drawn stays', () => {
  let s = draw(start(), 1, 'ok', { fact: 'New session' });
  s = draw(s, 2, 'bad', { fact: 'Not loaded' });
  assert.equal(s.bursts.length, 2);
  assert.equal(Object.keys(s.fx).length, 2);
  const settled = playReducer(s, { type: 'settle' });
  assert.deepEqual(settled.bursts, []);
  assert.deepEqual(settled.fx, {});
  assert.deepEqual(settled.shown, s.shown);
  assert.equal(settled.glow, s.glow);
});

test('the state is never changed in place', () => {
  const before = start();
  const copy = JSON.parse(JSON.stringify(before));
  draw(before, 1, 'ok', { fact: 'x' });
  assert.deepEqual(before, copy);
});
