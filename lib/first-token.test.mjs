// Overview's first-token row (Andrew, Oct 20, for 1.63).
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';

registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { current, ms, scaleMax, segments, validFirstToken } =
  await import('./first-token.ts');
const read = (file) => readFileSync(new URL(file, import.meta.url), 'utf8');
const NOW = 1_790_000_000;

test('the response is checked before it is drawn', () => {
  const ok = {
    model: 'm',
    from: NOW - 10800,
    to: NOW,
    mac: [[NOW, 240]],
    net: [],
  };
  assert.equal(validFirstToken(ok), true);
  assert.equal(validFirstToken({ ...ok, model: null }), true);
  assert.equal(validFirstToken({ ...ok, mac: [[NOW, 0]] }), false);
  assert.equal(validFirstToken({ ...ok, net: [[NOW]] }), false);
  assert.equal(validFirstToken({ ...ok, to: 'x' }), false);
  assert.equal(validFirstToken(null), false);
});

test('the number is the newest sample, and nothing when it is old', () => {
  assert.equal(
    current(
      [
        [NOW - 700, 100],
        [NOW - 30, 128],
      ],
      NOW,
    ),
    128,
  );
  assert.equal(current([[NOW - 700, 100]], NOW), null);
  assert.equal(current([], NOW), null);
});

test('times read in ms under a second and seconds above', () => {
  assert.equal(ms(127.6), '128 ms');
  assert.equal(ms(999), '999 ms');
  assert.equal(ms(1240), '1.2 s');
});

test('lines split at a gap and sit on one scale', () => {
  const series = [
    [NOW - 3600, 100],
    [NOW - 3540, 100],
    [NOW - 600, 200],
    [NOW - 540, 200],
  ];
  const lines = segments(series, NOW - 10800, NOW, 200, 120, 30);
  assert.equal(lines.length, 2);
  assert.ok(lines[1].endsWith(',3.0'));
  assert.deepEqual(segments([[NOW, 100]], NOW - 10800, NOW, 200, 120, 30), []);
  assert.equal(scaleMax([[NOW, 40]], []), 50);
  assert.ok(Math.abs(scaleMax([[NOW, 400]], [[NOW, 100]]) - 460) < 1e-6);
});

test('the card keeps the Mac model and Darkbloom-owned wording, and is not on Overview', () => {
  const tsx = read('../components/dashboard/first-token.tsx');
  assert.match(tsx, /\/api\/first-token\?model=/);
  assert.match(tsx, /sign in to Darkbloom/);
  // Andrew, Oct 22: the row is taken out of Overview for 1.63 ("meh"); the card, its reading and
  // the saved history stay in the code.
  assert.doesNotMatch(read('../components/dashboard/live-load.tsx'), /<FirstToken/);
});
