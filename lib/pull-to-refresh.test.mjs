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
const { startChartPolling } = await import('./chart-polling.ts');
const { getRefreshState, requestRefresh, resetRefreshSignal } =
  await import('./refresh-signal.ts');
const {
  PULL,
  idlePull,
  pullCancel,
  pullEnd,
  pullMove,
  pullStart,
  pullView,
  rubberBand,
} = await import('./pull-to-refresh.ts');

const settle = async () => {
  for (let index = 0; index < 8; index++) await Promise.resolve();
};

// A card as the dashboard writes them: onValue clears the error, onError sets it.
function card(t, load, options = {}) {
  const state = { loads: 0, values: [], error: '' };
  state.stop = startChartPolling({
    load: (signal) => {
      state.loads++;
      return load(state.loads, signal);
    },
    onValue: (value) => {
      state.values.push(value);
      state.error = '';
    },
    onError: (error) => {
      state.error = error.message;
    },
    intervalMs: 20000,
    ...options,
  });
  t.after(() => state.stop());
  return state;
}

test('one refresh refetches every card on screen at once and clears an error that recovers', async (t) => {
  resetRefreshSignal();
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const earnings = card(t, async (n) => {
    if (n === 1)
      throw Error('Daily earnings could not be refreshed. Retrying.');
    return `earnings ${n}`;
  });
  const status = card(t, async (n) => `status ${n}`);
  await settle();
  assert.equal(
    earnings.error,
    'Daily earnings could not be refreshed. Retrying.',
  );
  assert.deepEqual(status.values, ['status 1']);
  // No timer moves: the refresh skips the 20 s wait (and the error backoff).
  const pending = requestRefresh();
  assert.equal(getRefreshState().running, true);
  assert.equal(earnings.loads, 2);
  assert.equal(status.loads, 2);
  assert.deepEqual(await pending, { total: 2, ok: 2, failed: 0 });
  assert.equal(earnings.error, '');
  assert.deepEqual(earnings.values, ['earnings 2']);
  assert.deepEqual(status.values, ['status 1', 'status 2']);
  const after = getRefreshState();
  assert.equal(after.running, false);
  assert.equal(after.seq, 1);
  assert.deepEqual(after.outcome, { total: 2, ok: 2, failed: 0 });
  // Polling carries on at the card's own pace afterwards.
  t.mock.timers.tick(20000);
  await settle();
  assert.equal(status.loads, 3);
});

test('a refresh replaces a slow request in flight; the old answer never commits or errors', async (t) => {
  resetRefreshSignal();
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let first, firstSignal;
  const slow = card(
    t,
    (n, signal) => {
      if (n > 1) return Promise.resolve('fresh');
      firstSignal = signal;
      // A transport that ignores abort, as a reconnecting phone can.
      return new Promise((resolve) => {
        first = resolve;
      });
    },
    { timeoutMs: 15000 },
  );
  await settle();
  const outcome = await requestRefresh();
  assert.equal(firstSignal.aborted, true);
  assert.deepEqual(outcome, { total: 1, ok: 1, failed: 0 });
  first('stale');
  await settle();
  t.mock.timers.tick(15000);
  await settle();
  assert.deepEqual(slow.values, ['fresh']);
  assert.equal(slow.error, '');
  assert.equal(slow.loads, 2);
});

test('failures are counted; paused queries and cards that left the screen are not refreshed', async (t) => {
  resetRefreshSignal();
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const down = card(t, async () => {
    throw Error('Target history could not be refreshed. Retrying.');
  });
  const frozen = card(t, async (n) => `frozen ${n}`, { repeat: false });
  const gone = card(t, async (n) => `gone ${n}`);
  await settle();
  gone.stop();
  const outcome = await requestRefresh();
  assert.deepEqual(outcome, { total: 1, ok: 0, failed: 1 });
  assert.equal(down.loads, 2);
  assert.equal(frozen.loads, 1);
  assert.equal(gone.loads, 1);
  assert.match(down.error, /could not be refreshed/);
});

test('a second request while one runs joins it; a card that never answers times out as failed', async (t) => {
  resetRefreshSignal();
  t.mock.timers.enable({ apis: ['setTimeout'] });
  const hung = card(
    t,
    (n) => (n === 1 ? Promise.resolve('ok') : new Promise(() => {})),
    {
      timeoutMs: 60000,
    },
  );
  await settle();
  const one = requestRefresh({ timeoutMs: 50 });
  const two = requestRefresh({ timeoutMs: 50 });
  assert.equal(one, two);
  assert.equal(hung.loads, 2);
  t.mock.timers.tick(50);
  assert.deepEqual(await one, { total: 1, ok: 0, failed: 1 });
  assert.equal(getRefreshState().seq, 1);
});

// The gesture. y grows downward, as in touch events.
const start = (over = {}) =>
  pullStart(idlePull, {
    x: 100,
    y: 200,
    touches: 1,
    atTop: true,
    blocked: false,
    busy: false,
    ...over,
  });
const move = (gesture, dy, over = {}) =>
  pullMove(gesture, {
    x: 100,
    y: 200 + dy,
    touches: 1,
    atTop: true,
    cancelable: true,
    ...over,
  });
// The finger travel that just reaches the threshold.
const armTravel = (() => {
  let dy = PULL.slop;
  while (rubberBand(dy - PULL.slop) < PULL.threshold) dy++;
  return dy;
})();

test('threshold: pull past it and release to refresh; release short of it springs back', () => {
  assert.ok(armTravel > 90 && armTravel < 130, `arms at ${armTravel}px`);
  let g = start();
  assert.equal(g.tracking, true);
  let r = move(g, 4);
  assert.equal(r.prevent, false, 'inside the slop nothing is decided');
  assert.equal(r.gesture.engaged, false);
  r = move(r.gesture, 40);
  assert.equal(r.gesture.phase, 'pulling');
  assert.equal(
    r.prevent,
    true,
    'a pull holds off native scrolling and Safari’s reload',
  );
  r = move(r.gesture, armTravel - 1);
  assert.equal(r.gesture.phase, 'pulling');
  assert.equal(pullEnd(r.gesture).refresh, false);
  r = move(r.gesture, armTravel);
  assert.equal(r.gesture.phase, 'armed');
  // Back up a little: disarms; down again: arms.
  assert.equal(move(r.gesture, armTravel - 20).gesture.phase, 'pulling');
  const end = pullEnd(r.gesture);
  assert.equal(end.refresh, true);
  assert.deepEqual(end.gesture, idlePull);
  // The pull stiffens and never passes its limit.
  assert.ok(move(r.gesture, 2000).gesture.distance < PULL.max);
  assert.ok(rubberBand(50) < rubberBand(100));
  assert.equal(rubberBand(-10), 0);
});

test('cancel: a system cancel or a second finger never refreshes', () => {
  const armed = move(start(), armTravel + 20).gesture;
  assert.equal(armed.phase, 'armed');
  const cancelled = pullCancel(armed);
  assert.deepEqual(cancelled, idlePull);
  assert.equal(pullEnd(cancelled).refresh, false);
  const pinch = move(armed, armTravel + 30, { touches: 2 });
  assert.equal(pinch.prevent, false);
  assert.equal(pullEnd(pinch.gesture).refresh, false);
});

test('not at the top, on a chart or strip, sideways, upward or mid-scroll: the page scrolls as usual', () => {
  // Scrolled down: the touch is never tracked, so nothing is prevented.
  const scrolled = start({ atTop: false });
  assert.equal(scrolled.tracking, false);
  let r = move(scrolled, armTravel + 40);
  assert.equal(r.prevent, false);
  assert.equal(pullEnd(r.gesture).refresh, false);
  // Charts with drag-to-scrub, the sub-nav strip, open dialogs (blocked), a running refresh (busy), pinch.
  assert.equal(start({ blocked: true }).tracking, false);
  assert.equal(start({ busy: true }).tracking, false);
  assert.equal(start({ touches: 2 }).tracking, false);
  // The page moved away from the top before the pull was decided.
  r = move(start(), 30, { atTop: false });
  assert.equal(r.prevent, false);
  assert.equal(r.gesture.tracking, false);
  // Mostly sideways (a horizontal strip or chart the selector missed).
  r = move(start(), 20, { x: 140 });
  assert.equal(r.prevent, false);
  assert.equal(r.gesture.tracking, false);
  // Upward: ordinary scrolling.
  r = move(start(), -30);
  assert.equal(r.prevent, false);
  assert.equal(r.gesture.tracking, false);
  // The browser already started scrolling (touchmove no longer cancelable).
  r = move(start(), 40, { cancelable: false });
  assert.equal(r.prevent, false);
  assert.equal(r.gesture.tracking, false);
  // Once a pull is ours, a sideways drift does not hand it back.
  const pulled = move(start(), 60).gesture;
  r = move(pulled, 70, { x: 160 });
  assert.equal(r.gesture.engaged, true);
  assert.equal(r.prevent, true);
});

const idleRefresh = {
  running: false,
  seq: 0,
  startedAt: 0,
  finishedAt: 0,
  outcome: null,
};

test('reduced motion: the indicator stays put while pulling; only its ring and label change', () => {
  const near = move(start(), 30).gesture;
  const far = move(start(), armTravel + 60).gesture;
  const moving = [near, far].map((g) => pullView(g, idleRefresh, 0, false));
  const still = [near, far].map((g) => pullView(g, idleRefresh, 0, true));
  assert.ok(moving[0].offset < moving[1].offset, 'follows the finger');
  assert.equal(moving[1].offset, far.distance);
  assert.deepEqual(
    still.map((v) => v.offset),
    [PULL.rest, PULL.rest],
  );
  assert.deepEqual(
    still.map((v) => v.progress),
    moving.map((v) => v.progress),
  );
  assert.deepEqual(
    still.map((v) => v.label),
    ['Pull to refresh', 'Release to refresh'],
  );
  assert.equal(still[1].phase, 'armed');
  // Pulling is not announced; refreshing and its result are.
  assert.equal(still[1].announce, '');
  // Hidden when nothing is happening, in both modes.
  assert.equal(pullView(idlePull, idleRefresh, 5000, true).phase, 'hidden');
  assert.equal(pullView(idlePull, idleRefresh, 5000, false).offset, 0);
});

test('after release: a spinner at least briefly, then “Updated”, then it tucks away', () => {
  const running = {
    running: true,
    seq: 1,
    startedAt: 10000,
    finishedAt: 0,
    outcome: null,
  };
  let v = pullView(idlePull, running, 10050, false);
  assert.equal(v.phase, 'refreshing');
  assert.equal(v.offset, PULL.rest);
  assert.equal(v.announce, 'Refreshing');
  assert.equal(v.nextChangeAt, null);
  // Finished in 80 ms: the spinner still shows until minSpinMs.
  const done = {
    ...running,
    running: false,
    finishedAt: 10080,
    outcome: { total: 6, ok: 6, failed: 0 },
  };
  v = pullView(idlePull, done, 10100, false);
  assert.equal(v.phase, 'refreshing');
  assert.equal(v.nextChangeAt, 10000 + PULL.minSpinMs);
  v = pullView(idlePull, done, 10000 + PULL.minSpinMs, false);
  assert.equal(v.phase, 'done');
  assert.equal(v.label, 'Updated');
  assert.equal(v.tone, 'ok');
  assert.equal(v.announce, 'Updated');
  assert.equal(v.nextChangeAt, 10000 + PULL.minSpinMs + PULL.doneMs);
  v = pullView(idlePull, done, 10000 + PULL.minSpinMs + PULL.doneMs, false);
  assert.equal(v.phase, 'hidden');
  // Failures say so, gently.
  const failed = (ok, bad) =>
    pullView(
      idlePull,
      { ...done, outcome: { total: ok + bad, ok, failed: bad } },
      10000 + PULL.minSpinMs,
      true,
    );
  assert.equal(failed(0, 3).label, 'Couldn’t refresh. Retrying.');
  assert.equal(failed(0, 3).tone, 'warn');
  assert.equal(failed(4, 1).label, 'Partly updated. Retrying the rest.');
  // A new pull takes over the indicator even while “Updated” shows.
  const again = move(start(), 40).gesture;
  assert.equal(
    pullView(again, done, 10000 + PULL.minSpinMs, false).phase,
    'pulling',
  );
});
