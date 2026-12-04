// The approved glossary's helpers (Andrew, Oct 6): ratios always as numbers, one state word.
import assert from 'node:assert/strict';
import test from 'node:test';
const { MAC_STATES, PROBLEM_STATES, macStateFromPace, stateLine, ratioText, timesUsual, vsHome } = await import('./glossary.ts');

test('eight state words, problems a subset', () => {
  assert.deepEqual([...MAC_STATES], ['Serving', 'Idle', 'Loading', 'Switching', 'Stopped', 'Offline', "Can't reach", 'Not earning']);
  for (const s of PROBLEM_STATES) assert.ok(MAC_STATES.includes(s));
  assert.equal(stateLine('Serving'), 'Serving');
  assert.equal(stateLine('Stopped', 'by you'), 'Stopped · by you');
  assert.equal(stateLine('Idle', '  '), 'Waiting for paid jobs');
});

test('ratios are numbers: one decimal, <0.1× for a sliver, — unknown', () => {
  assert.equal(ratioText(1.26), '1.3×');
  assert.equal(ratioText(2), '2.0×');
  assert.equal(ratioText(0.04), '<0.1×');
  assert.equal(ratioText(0), '0.0×');
  assert.equal(ratioText(null), '—');
  assert.equal(ratioText(Number.NaN), '—');
  assert.equal(timesUsual(0.43), '0.4× usual');
  assert.equal(timesUsual(undefined), '—');
  // A near-idle model's usual is near 0: 0.32 over 0.0224 is not a precise 14.3×.
  assert.equal(timesUsual(10), '10.0× usual');
  assert.equal(timesUsual(14.3), 'over 10× usual');
  assert.equal(vsHome(1.84), '1.8× what runs');
  assert.equal(vsHome(1.84, 'Studio'), '1.8× what Studio runs');
});

test('one Idle test everywhere: paid jobs in the last 10 min, else the Now ¢/h (beta 56)', () => {
  // Not warm: no Serving/Idle word; the caller says Loading, Stopped...
  assert.equal(macStateFromPace(false, 12, 4), null);
  // The 10-minute paid-jobs count decides when known.
  assert.equal(macStateFromPace(true, 12, 0), 'Idle');
  assert.equal(macStateFromPace(true, 0, 2), 'Serving');
  // Without it (an older Mac), a zero 30-min ¢/h is Idle; an unknown pace stays Serving.
  assert.equal(macStateFromPace(true, 0), 'Idle');
  assert.equal(macStateFromPace(true, -0.4, null), 'Idle');
  assert.equal(macStateFromPace(true, 3.1, undefined), 'Serving');
  assert.equal(macStateFromPace(true, null), 'Serving');
  assert.equal(macStateFromPace(true, null, Number.NaN), 'Serving');
});

test('the quiet state reads Waiting for paid jobs everywhere; its key stays Idle (Oct 21)', async () => {
  const { IDLE_WORD, stateWord } = await import('./glossary.ts');
  assert.equal(IDLE_WORD, 'Waiting for paid jobs');
  assert.equal(stateWord('Idle'), 'Waiting for paid jobs');
  assert.equal(stateWord('Serving'), 'Serving');
  assert.equal(stateLine('Idle', 'no base reward'), 'Waiting for paid jobs · no base reward');
});

test('a Mac held on purpose reads Paused for power (Andrew, Oct 27); it is no state word and no problem', async () => {
  const { PAUSE_AFTER, PAUSE_BYS, PAUSE_NEXT, PAUSED_WORD, pauseLine, pauseOf } = await import('./glossary.ts');
  // What Macs send each other and the website reads stays the eight words.
  assert.ok(!MAC_STATES.includes(PAUSED_WORD));
  assert.ok(!PROBLEM_STATES.includes(PAUSED_WORD));
  assert.deepEqual([...PAUSE_BYS], ['battery', 'user', 'addon']);
  assert.equal(pauseLine('battery'), 'Paused for power');
  assert.equal(pauseLine('user'), 'Paused by you');
  assert.equal(pauseLine('addon'), 'Paused by an add-on');
  for (const by of PAUSE_BYS) {
    assert.ok(pauseLine(by).startsWith(`${PAUSED_WORD} `), by);
    assert.equal(pauseLine(by), `${PAUSED_WORD} ${PAUSE_AFTER[by]}`);
    assert.match(PAUSE_NEXT[by], /^serves again when /);
  }
  assert.equal(pauseOf('battery'), 'battery');
  for (const bad of [null, undefined, '', 'phone', 'Battery', 3, {}, ['battery']]) assert.equal(pauseOf(bad), null, String(bad));
});
