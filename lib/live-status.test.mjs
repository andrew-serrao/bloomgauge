import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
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
const { liveStatus } = await import('./live-status.ts');

const NOW = 10000;
const run = (since = NOW - 480, extra = {}) => ({
  basis: 'exact',
  since,
  draining: false,
  remaining: null,
  mayBeStuck: false,
  stuckFor: null,
  gpuPercent: null,
  ...extra,
});
const st = (input) => liveStatus({ now: NOW, ...input });
const live = { live: true, waits: false, to: 'Gemma 4 26B' };
const waits = { live: false, waits: true, to: 'Gemma 4 26B' };

test('the quiet states', () => {
  assert.deepEqual(
    [st({ base: 'Serving' }), st({ base: 'Idle' }), st({ base: null })].map(
      (s) => [s.key, s.label, s.tone, s.live],
    ),
    [
      ['serving', 'Serving', 'green', false],
      ['waiting', 'Waiting for paid jobs', 'grey', false],
      ['checking', 'Checking', 'grey', false],
    ],
  );
});

test('stopped, offline and unreachable, with the reason', () => {
  assert.equal(
    st({ base: 'Stopped', reason: 'by-you' }).label,
    'Stopped by you',
  );
  assert.equal(
    st({ base: 'Stopped', reason: 'by-bloomgauge' }).label,
    'Stopped by BloomGauge',
  );
  assert.equal(
    st({ base: 'Stopped', reason: 'update' }).label,
    'Stopped for an update',
  );
  assert.equal(st({ base: 'Offline' }).key, 'offline');
  assert.equal(st({ base: "Can't reach" }).key, 'unreachable');
  assert.match(
    st({ base: 'Stopped', reason: 'by-you' }).explain,
    /you stopped it/,
  );
});

test('a pause on purpose reads Paused for power, not Stopped by you (Andrew, Oct 27)', () => {
  for (const [pause, label, explain] of [
    ['battery', 'Paused for power', /on battery/],
    ['user', 'Paused by you', /you paused/i],
    ['addon', 'Paused by an add-on', /add-on/],
  ]) {
    const s = st({ base: 'Stopped', reason: 'by-you', pause });
    assert.deepEqual(
      [s.key, s.word, s.sub, s.label, s.short, s.tone, s.live],
      ['stopped', 'Paused', label.slice('Paused '.length), label, label, 'grey', false],
      pause,
    );
    assert.match(s.explain, explain, pause);
  }
  // Without the key (an older BloomGauge, or your own Stop) nothing changes.
  assert.equal(st({ base: 'Stopped', reason: 'by-you', pause: null }).label, 'Stopped by you');
  // A pause names only a Mac that is Stopped.
  assert.equal(st({ base: 'Serving', pause: 'battery' }).label, 'Serving');
  // A request still finishing wins, as it does for a stop.
  assert.equal(st({ base: 'Stopped', pause: 'battery', working: run() }).key, 'working');
});

test('Working is a request running now, and it is not Serving', () => {
  const w = st({ base: 'Serving', working: run() });
  assert.equal(w.key, 'working');
  assert.equal(w.label, 'Working on a request · 8 min');
  assert.equal(w.short, 'Working · 8 min');
  assert.equal(w.live, true);
  assert.equal(
    st({ base: 'Idle', working: run(NOW - 20) }).label,
    'Working on a request',
  );
  assert.equal(st({ base: 'Serving' }).key, 'serving');
  // A request outranks "Waiting for paid jobs" and "Not earning".
  assert.equal(
    st({ base: 'Not earning', reason: 'not-routed', working: run() }).key,
    'working',
  );
});

test('twelve minutes: a long request, still Working, in gold (Oct 24)', () => {
  const s = st({ base: 'Idle', working: run(NOW - 800, { mayBeStuck: true }) });
  assert.deepEqual(
    [s.key, s.word, s.tone, s.live, s.label, s.short],
    [
      'long',
      'Working',
      'gold',
      true,
      'Working on a long request · 13 min',
      'Working · 13 min',
    ],
  );
  assert.match(s.explain, /This request has run 13 min\./);
  assert.match(s.explain, /cannot tell a very long answer from a loop/);
  assert.match(s.explain, /Force restart/);
  // It never claims to be stuck, and never promises an automatic restart BloomGauge may not do.
  assert.doesNotMatch(s.explain, /stuck|hung/i);
  assert.doesNotMatch(s.explain, /by itself/);
});

test('a long request says what the graphics chip reads, and nothing when it was not read', () => {
  const long = (extra) =>
    st({
      base: 'Idle',
      working: run(NOW - 800, { mayBeStuck: true, ...extra }),
    }).explain;
  assert.match(
    long({ gpuPercent: 96.4 }),
    /graphics chip is busy \(96%\), so it is still computing/,
  );
  assert.match(long({ gpuPercent: 3 }), /graphics chip is quiet right now \(3%\)/);
  assert.doesNotMatch(long({}), /graphics chip/);
  assert.doesNotMatch(long({ gpuPercent: 96 }), /\s{2}|\.\./);
  assert.doesNotMatch(long({}), /\s{2}|\.\./);
  // BloomGauge's own restart is said only when the Mac has one waiting for this request.
  assert.match(
    long({ autoForceAt: NOW + 400 }),
    /restarts Darkbloom by itself at 20 minutes/,
  );
  // The minutes are the Mac's own, per model (Qwen 3.8 27B: 26), read from autoForceAt less since.
  assert.match(
    long({ autoForceAt: NOW - 800 + 26 * 60 }),
    /restarts Darkbloom by itself at 26 minutes if the request is still running/,
  );
});

test('Looks stuck is only a request the Mac saw hang: past 12 minutes, nothing finished, chip quiet (Oct 25)', () => {
  const s = st({
    base: 'Idle',
    working: run(NOW - 800, { mayBeStuck: true, stuckFor: 700, gpuPercent: 2 }),
  });
  assert.deepEqual(
    [s.key, s.word, s.tone, s.live, s.label, s.short],
    [
      'stuck',
      'Looks stuck',
      'amber',
      false,
      'Looks stuck on a request · 13 min',
      'Looks stuck · 13 min',
    ],
  );
  assert.match(s.explain, /nothing has finished for 11 min/);
  assert.match(s.explain, /graphics chip is quiet \(2%\)/);
  assert.match(s.explain, /looks like a hung request, not a long one/);
  assert.match(s.explain, /not paid/);
  // Both halves are needed. Hung for 11 minutes but the request is young: still Working.
  assert.equal(
    st({
      base: 'Idle',
      working: run(NOW - 500, { stuckFor: 400, gpuPercent: 1 }),
    }).key,
    'working',
  );
  // Twelve minutes but the chip was busy lately (no stuckFor): a long request, not Looks stuck.
  assert.equal(
    st({
      base: 'Idle',
      working: run(NOW - 800, { mayBeStuck: true, gpuPercent: 1 }),
    }).key,
    'long',
  );
});

test('a switch says what it waits for, and a held one says so', () => {
  const plain = st({ base: 'Switching', side: live });
  assert.equal(plain.label, 'Switching to Gemma 4 26B');
  const wait = st({ base: 'Switching', side: live, working: run() });
  assert.equal(wait.label, 'Switching · finishing a request first');
  assert.match(wait.explain, /finishes the request it is on first/);
  const held = st({ base: 'Serving', side: waits, working: run(NOW - 660) });
  assert.deepEqual(
    [held.key, held.tone, held.label],
    ['switch-waiting', 'gold', 'Switch waiting on a request · 11 min'],
  );
});

test('a switch behind a request Darkbloom takes no new work for says so, not Switching (Oct 24)', () => {
  const drain = st({
    base: 'Switching',
    side: live,
    working: run(NOW - 300, { draining: true }),
  });
  assert.deepEqual(
    [drain.key, drain.tone, drain.label],
    [
      'switching',
      'purple',
      'Waiting for a request to finish · not taking new work · 5 min',
    ],
  );
  assert.match(drain.explain, /Then it switches to Gemma 4 26B\./);
  // The drain timed out (servingNow.closed, not draining): BloomGauge reopens it.
  const timedOut = st({
    base: 'Switching',
    working: run(NOW - 900, { closed: true, autoForceAt: NOW + 300 }),
  });
  assert.deepEqual(
    [timedOut.key, timedOut.tone, timedOut.short],
    ['switching', 'gold', 'Waiting on a request · 15 min'],
  );
  assert.match(timedOut.explain, /reopens it when the request ends/);
  assert.match(timedOut.explain, /by itself at 20 minutes/);
  // The same sentence as everywhere else, with the model's own minutes (Qwen 3.8 27B: 26).
  const slow = st({
    base: 'Switching',
    working: run(NOW - 900, { closed: true, autoForceAt: NOW - 900 + 26 * 60 }),
  });
  assert.match(slow.explain, /by itself at 26 minutes if the request is still running/);
});

test('a held switch on a long request says so and when it restarts (Oct 21, Oct 24)', () => {
  const long = st({
    base: 'Serving',
    side: waits,
    working: run(NOW - 800, { mayBeStuck: true, autoForceAt: NOW + 400 }),
  });
  assert.equal(long.key, 'switch-waiting');
  assert.match(long.explain, /has run 13 min/);
  assert.doesNotMatch(long.explain, /hung/);
  assert.match(long.explain, /Restart now/);
  assert.match(long.explain, /by itself at 20 minutes/);
  const hung = st({
    base: 'Serving',
    side: waits,
    working: run(NOW - 800, { mayBeStuck: true, stuckFor: 700 }),
  });
  assert.match(hung.explain, /looks hung: the graphics chip is quiet/);
  const young = st({ base: 'Serving', side: waits, working: run(NOW - 660) });
  assert.doesNotMatch(young.explain, /stuck|hung|12 minutes/);
});

test('the automatic restart is said before a long-request notice (Qwen 3.5 9B shows that at 18, the restart is announced from 12)', () => {
  const at14 = { autoForceAt: NOW - 840 + 20 * 60 };  // 14 minutes in, restarting at 20
  const held = st({ base: 'Serving', side: waits, working: run(NOW - 840, at14) });
  assert.equal(held.key, 'switch-waiting');
  assert.match(held.explain, /did not start\. BloomGauge tries again when the request ends\. BloomGauge restarts Darkbloom by itself at 20 minutes/);
  assert.doesNotMatch(held.explain, /Restart now/);
  const plain = st({ base: 'Serving', working: run(NOW - 840, at14) });
  assert.equal(plain.key, 'working');
  assert.match(plain.explain, /so \$0 until then is normal\. BloomGauge restarts Darkbloom by itself at 20 minutes/);
  // Said only when the Mac has one waiting for this request.
  for (const side of [null, waits]) {
    const none = st({ base: 'Serving', side, working: run(NOW - 840) });
    assert.doesNotMatch(none.explain, /by itself/);
  }
});

test('a stop waiting on a request is Working, not Stopped; Loading yields to a request', () => {
  const s = st({
    base: 'Stopped',
    reason: 'by-you',
    working: run(NOW - 120, { draining: true }),
  });
  assert.equal(s.key, 'working');
  assert.match(s.explain, /before it stops or restarts/);
  assert.equal(st({ base: 'Loading' }).key, 'loading');
  assert.equal(st({ base: 'Loading', working: run() }).key, 'working');
});

test('Guardian’s soft verdict rides the hover, not the word', () => {
  const s = st({ base: 'Idle', reason: 'not-routed' });
  assert.equal(s.label, 'Waiting for paid jobs');
  assert.match(s.explain, /not reaching this Mac \(not routed\)/);
});

test('not earning keeps its reason', () => {
  assert.equal(
    st({ base: 'Not earning', reason: 'not-routed' }).label,
    'Not earning · not routed',
  );
});

test('every state has a sentence for the hover', () => {
  const all = [
    st({ base: 'Serving' }),
    st({ base: 'Idle' }),
    st({ base: null }),
    st({ base: 'Stopped' }),
    st({ base: 'Offline' }),
    st({ base: "Can't reach" }),
    st({ base: 'Loading' }),
    st({ base: 'Not earning' }),
    st({ base: 'Switching', side: live }),
    st({ base: 'Idle', working: run() }),
    st({ base: 'Idle', working: run(NOW - 900, { mayBeStuck: true }) }),
    st({
      base: 'Idle',
      working: run(NOW - 900, { mayBeStuck: true, stuckFor: 700 }),
    }),
    st({ base: 'Idle', side: waits, working: run() }),
  ];
  for (const s of all)
    assert.ok(s.explain.length > 20 && s.explain.endsWith('.'), s.key);
});
