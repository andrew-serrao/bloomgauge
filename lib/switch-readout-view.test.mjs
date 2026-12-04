// What the switch readout's card and strip say (1.61 G1): lib/switch-readout-view.ts against
// the golden payloads in native/switch_readout_golden.json, whose `ui` is the wording the
// approved mock shows for each of the 36 snapshots (times in America/Chicago).
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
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
const view = await import('./switch-readout-view.ts');
const { readSwitchReadout } = await import('./switch-readout.ts');
const {
  COLLAPSE_AFTER_SECONDS,
  QUEUE_CAP_MS,
  QUEUE_STEP_MS,
  STRIP_LINGER_SECONDS,
  cardMode,
  holdTogether,
  isTicking,
  lightLabel,
  lightQueue,
  lightViews,
  logViews,
  readoutHeader,
  readoutStrip,
  readoutTitle,
  stepViews,
} = view;

const golden = JSON.parse(
  fs.readFileSync(
    new URL('../native/switch_readout_golden.json', import.meta.url),
    'utf8',
  ),
);
const snapshots = golden.cases.flatMap((c) =>
  c.phases.flatMap((p) => p.snapshots.map((s) => ({ ...s, case: c.id }))),
);
const timeZone = 'America/Chicago';
const options = { timeZone };
const read = (s) => readSwitchReadout(s.expected);
const snapshot = (id, label) =>
  snapshots.find((s) => s.case === id && s.label === label);

test('the header says what the approved mock says, for all 36 snapshots', () => {
  assert.equal(snapshots.length, 36);
  for (const s of snapshots) {
    const r = read(s);
    assert.deepEqual(
      readoutHeader(r, r.at, options),
      s.ui.header,
      `${s.case} ${s.label} (${r.kind})`,
    );
  }
});

test('the strip says what the mock says, and is absent when the mock shows none', () => {
  for (const s of snapshots) {
    const r = read(s);
    const strip = readoutStrip(r, r.at, options);
    const at = `${s.case} ${s.label} (${r.kind})`;
    if (s.ui.strip === null) {
      assert.equal(strip, null, at);
    } else {
      assert.deepEqual({ text: strip.text, sub: strip.sub }, s.ui.strip, at);
      assert.equal(strip.tone, s.ui.header.tone, `${at} tone`);
      assert.deepEqual(
        strip.states,
        r.stages.map((x) => x.state),
        `${at} dots`,
      );
    }
  }
});

test('the lights are named and worded as the mock does, and a light is a button named "<Light>: <word>"', () => {
  for (const s of snapshots) {
    const r = read(s);
    const lights = lightViews(r, r.at);
    assert.deepEqual(
      lights.map((l) => l.name),
      s.ui.lightNames,
      `${s.case} ${s.label}`,
    );
    assert.deepEqual(
      lights.map((l) => l.word),
      s.ui.stateWords,
      `${s.case} ${s.label}`,
    );
    assert.deepEqual(
      lights.map(lightLabel),
      s.ui.lightNames.map((n, i) => `${n}: ${s.ui.stateWords[i]}`),
    );
  }
});

test('a title names the model and a name comes from the one name per model', () => {
  const titles = new Map();
  for (const s of snapshots)
    titles.set(s.ui.header.title, readoutTitle(read(s), options));
  assert.equal(
    titles.get('Gemma 4 26B → GPT-OSS 20B'),
    'Gemma 4 26B → GPT-OSS 20B',
  );
  // A name function replaces the default names.
  const r = read(snapshot('held', 'Held by the restart limit'));
  assert.equal(
    readoutTitle(r, { name: (id) => `<${id}>` }),
    'Not switching yet',
  );
  assert.equal(
    readoutHeader(r, r.at, { name: (id) => `<${id}>`, timeZone }).sub,
    '<gemma-4-26b-qat-4bit> keeps serving',
  );
});

test('a missing number or model is left out of the line, never printed as 0 or undefined', () => {
  const switching = snapshot('normal', 'Waiting for the new session').expected;
  const bare = readSwitchReadout({
    ...switching,
    from: null,
    to: null,
    by: null,
    startedAt: null,
    estimateSeconds: null,
  });
  const header = readoutHeader(bare, bare.at, options);
  assert.equal(header.title, 'Switching model');
  assert.equal(header.sub, '');
  assert.equal(header.timer, '');
  assert.equal(header.timerCaption, '');
  assert.equal(readoutStrip(bare, bare.at, options).text, 'Switching model');

  const noEstimate = readSwitchReadout({ ...switching, estimateSeconds: null });
  const some = readoutHeader(noEstimate, noEstimate.at, options);
  assert.equal(some.timer, '0:08');
  assert.equal(some.timerCaption, '');

  const done = snapshot('normal', 'All six green, switch recorded').expected;
  const noTime = readSwitchReadout({ ...done, downtimeSeconds: null });
  const doneHeader = readoutHeader(noTime, noTime.at, options);
  assert.equal(doneHeader.timer, '');
  assert.equal(doneHeader.timerCaption, '');
  assert.equal(
    readoutStrip(noTime, noTime.at, options).text,
    'GPT-OSS 20B is ready',
  );

  const held = readSwitchReadout({
    ...snapshot('held', 'Held by the restart limit').expected,
    nextTryAt: null,
  });
  assert.equal(readoutHeader(held, held.at, options).timer, '');
  assert.equal(readoutHeader(held, held.at, options).timerCaption, '');

  const notReady = readSwitchReadout({
    ...snapshot('outage', 'Model left memory, reload refused').expected,
    lastReadyAt: null,
  });
  const nr = readoutHeader(notReady, notReady.at, options);
  assert.deepEqual([nr.sub, nr.timer, nr.timerCaption], ['', '', '']);
  assert.equal(nr.title, 'GPT-OSS 20B is not loaded');

  for (const s of snapshots) {
    const r = read(s);
    const strip = readoutStrip(r, r.at, options);
    const words = [
      ...Object.values(readoutHeader(r, r.at, options)),
      strip?.text,
      strip?.sub,
      ...lightViews(r, r.at).flatMap((l) => [l.name, l.word, l.time, l.fact]),
      ...stepViews(r, null, options).flatMap((x) => [x.detail, x.time]),
    ].filter((w) => w !== undefined);
    assert.ok(
      words.every(
        (w) => typeof w === 'string' && !/undefined|NaN|null|Infinity/.test(w),
      ),
      `${s.case} ${s.label}`,
    );
  }
});

test('the timers follow the Mac’s clock as the payload ages', () => {
  const r = read(snapshot('normal', 'Waiting for the new session'));
  // 9 s later the elapsed time reads 0:17 of the same estimate.
  const later = readoutHeader(r, r.at + 9, options);
  assert.equal(later.timer, '0:17');
  assert.equal(later.timerCaption, 'of about 0:50');
  const held = read(snapshot('held', 'Held by the restart limit'));
  assert.equal(readoutHeader(held, held.at + 100, options).timer, '13:16');
  // Once the next try is due: no frozen 0:00 countdown (Nov 4), never a negative one.
  const due = readoutHeader(held, held.nextTryAt + 5, options);
  assert.equal(due.timer, '');
  assert.equal(due.timerCaption, '');
});

test('a manager switch gives its own reason, else its log entry, else just Manager', () => {
  const retry = read(snapshot('held', 'Retry running'));
  assert.equal(
    readoutHeader(retry, retry.at, options).sub,
    'Manager: second try, the wait is over · 6:04:00 PM',
  );
  const home = snapshot('outage', 'Manager home switch running').expected;
  const withLog = readSwitchReadout(home);
  assert.equal(
    readoutHeader(withLog, withLog.at, options).sub,
    'Manager returns home · 5:32:34 PM · not earning since 5:25 PM',
  );
  const noLog = readSwitchReadout({ ...home, log: [] });
  assert.equal(
    readoutHeader(noLog, noLog.at, options).sub,
    'Manager · 5:32:34 PM · not earning since 5:25 PM',
  );
  const rule = readSwitchReadout({
    ...home,
    by: 'optimizer',
    byText: 'busier here',
  });
  assert.ok(
    readoutHeader(rule, rule.at, options).sub.startsWith(
      'Rule: busier here · ',
    ),
  );
});

test('the card is one line 60 s after a success or after the first readings, and only then', () => {
  assert.equal(COLLAPSE_AFTER_SECONDS, 60);
  const done = read(snapshot('normal', 'All six green, switch recorded'));
  assert.equal(cardMode(done, done.endedAt + 59.9), 'full');
  assert.equal(cardMode(done, done.endedAt + 60), 'compact');
  const restored = read(snapshot('restore', 'Back on the previous model'));
  assert.equal(cardMode(restored, restored.endedAt + 10), 'full');
  assert.equal(cardMode(restored, restored.endedAt + 61), 'compact');
  // A model that has been ready for hours is one line from the first look.
  const long = read(snapshot('outage', 'Ready before the outage'));
  assert.equal(cardMode(long, long.at), 'compact');
  // The first readings show the full card for a minute.
  const first = read(snapshot('start', 'First readings passed'));
  assert.equal(cardMode(first, first.at), 'full');
  assert.equal(cardMode(first, first.readySince + 61), 'compact');
  // Every other kind is the full card, whatever the clock says.
  for (const s of snapshots) {
    const r = read(s);
    if (['ready', 'done', 'restored'].includes(r.kind)) continue;
    assert.equal(cardMode(r, r.at + 10_000), 'full', `${s.case} ${s.label}`);
  }
  // A success that cannot be dated is not celebrated.
  const undated = readSwitchReadout({ ...done, endedAt: null });
  assert.equal(cardMode(undated, undated.at), 'compact');
  const unknownSince = readSwitchReadout({ ...first, readySince: null });
  assert.equal(cardMode(unknownSince, unknownSince.at), 'compact');
});

test('the strip lingers briefly after a success and never shows for a ready or checking model', () => {
  assert.equal(STRIP_LINGER_SECONDS, 15);
  const done = read(snapshot('normal', 'All six green, switch recorded'));
  assert.ok(readoutStrip(done, done.endedAt + 14.9, options));
  assert.equal(readoutStrip(done, done.endedAt + 15, options), null);
  const undated = readSwitchReadout({ ...done, endedAt: null });
  assert.equal(readoutStrip(undated, undated.at, options), null);
  for (const s of snapshots) {
    const r = read(s);
    if (r.kind === 'ready' || r.kind === 'checking') {
      assert.equal(
        readoutStrip(r, r.at, options),
        null,
        `${s.case} ${s.label}`,
      );
    }
    if (
      ['switching', 'held', 'failed', 'restoring', 'notready'].includes(r.kind)
    ) {
      // A long time later it is still there: these kinds end only when the payload says so.
      assert.ok(readoutStrip(r, r.at + 600, options), `${s.case} ${s.label}`);
    }
  }
});

test('the screen ticks only while its words depend on the clock', () => {
  const at = (id, label) => read(snapshot(id, label));
  const sw = at('normal', 'Waiting for the new session');
  assert.equal(isTicking(sw, sw.at), true);
  assert.equal(isTicking(at('held', 'Held by the restart limit'), 0), true);
  const nr = at('outage', 'Model left memory, reload refused');
  assert.equal(isTicking(nr, nr.at), true);
  const done = at('normal', 'All six green, switch recorded');
  assert.equal(isTicking(done, done.endedAt + 5), true);
  assert.equal(isTicking(done, done.endedAt + 61), false);
  const failed = at('restore', 'Load failed, restore not yet started');
  assert.equal(isTicking(failed, failed.at), false);
  assert.equal(isTicking(at('start', 'Just opened, no readings'), 0), false);
  const ready = at('outage', 'Ready before the outage');
  assert.equal(isTicking(ready, ready.at), false);
});

test('lights that turn green between two polls play left to right, 300 ms apart, none skipped', () => {
  assert.equal(QUEUE_STEP_MS, 300);
  assert.equal(QUEUE_CAP_MS, 1500);
  const all = (...states) => states;
  // Four lights go green in one poll: 0, 300, 600, 900 ms, then the next one starts.
  const q = lightQueue(
    all('ok', 'active', 'pending', 'pending', 'pending', 'pending'),
    all('ok', 'ok', 'ok', 'ok', 'active', 'pending'),
  );
  assert.deepEqual(
    q.map((c) => [c.id, c.state, c.delayMs]),
    [
      ['restart', 'ok', 0],
      ['load', 'ok', 300],
      ['network', 'ok', 600],
      ['test', 'active', 900],
    ],
  );
  // All six at once (a page that was asleep): 0 to 1.5 s, in order.
  const six = lightQueue(
    all('pending', 'pending', 'pending', 'pending', 'pending', 'pending'),
    all('ok', 'ok', 'ok', 'ok', 'ok', 'ok'),
  );
  assert.deepEqual(
    six.map((c) => c.delayMs),
    [0, 300, 600, 900, 1200, 1500],
  );
  assert.deepEqual(
    six.map((c) => c.id),
    ['check', 'restart', 'load', 'network', 'test', 'earn'],
  );
  // A failure after greens is drawn after them, not before.
  const fail = lightQueue(
    all('active', 'pending', 'pending', 'pending', 'pending', 'pending'),
    all('ok', 'ok', 'bad', 'pending', 'pending', 'pending'),
  );
  assert.deepEqual(
    fail.map((c) => [c.id, c.state, c.delayMs]),
    [
      ['check', 'ok', 0],
      ['restart', 'ok', 300],
      ['load', 'bad', 600],
    ],
  );
  // One light going green is drawn at once; nothing changed draws nothing.
  const one = lightQueue(
    all('ok', 'ok', 'active', 'active', 'pending', 'pending'),
    all('ok', 'ok', 'ok', 'active', 'pending', 'pending'),
  );
  assert.deepEqual(
    one.map((c) => [c.id, c.delayMs]),
    [['load', 0]],
  );
  const same = all('ok', 'ok', 'ok', 'ok', 'ok', 'ok');
  assert.deepEqual(lightQueue(same, same), []);
  // The first look draws everything as it is, in order, with no wait for a non-green one.
  const first = lightQueue(
    null,
    all('ok', 'ok', 'active', 'pending', 'pending', 'pending'),
  );
  assert.equal(first.length, 6);
  assert.deepEqual(first.map((c) => c.delayMs).slice(0, 3), [0, 300, 600]);
  // The queue never runs past the cap, whatever the number of lights.
  const wide = lightQueue(Array(12).fill('pending'), Array(12).fill('ok'));
  assert.ok(wide.every((c) => c.delayMs <= QUEUE_CAP_MS));
  // A new attempt (everything resets) draws at once.
  const reset = lightQueue(
    all('ok', 'ok', 'ok', 'ok', 'ok', 'ok'),
    all('active', 'pending', 'pending', 'pending', 'pending', 'pending'),
  );
  assert.ok(reset.every((c) => c.delayMs === 0));
});

test('the captions: seconds so far, when each light finished, and a word for every empty circle in the steady views', () => {
  const mid = read(snapshot('normal', 'Load and network in parallel'));
  const lights = lightViews(mid, mid.at);
  assert.deepEqual(
    lights.map((l) => l.time),
    ['+4s', '+9s', '3s', '3s', '', ''],
  );
  assert.deepEqual(
    lights.map((l) => l.fact),
    ['Cleared to go', 'New session', '', '', '', ''],
  );
  const done = read(snapshot('normal', 'All six green, switch recorded'));
  assert.deepEqual(
    lightViews(done, done.at).map((l) => l.fact),
    [
      'Cleared to go',
      'New session',
      '+11.6 GB',
      'Listed',
      'Verified',
      'Switched in 45.9 s',
    ],
  );
  // Steady views: no timers, the caption stands where the time would.
  const outage = read(snapshot('outage', 'The 5:28 PM screenshot moment'));
  const steady = lightViews(outage, outage.at);
  assert.deepEqual(
    steady.map((l) => l.name),
    ['Check', 'Darkbloom', 'Loading', 'Network', 'Test', 'Earn'],
  );
  assert.deepEqual(
    steady.map((l) => l.time),
    [
      'No switch',
      'Running',
      'Not loaded',
      'Online',
      'Not checked',
      'Not earning',
    ],
  );
  // The checking view: empty circles say so even when the engine sent no caption.
  const checking = read(snapshot('start', 'Just opened, no readings'));
  assert.ok(
    lightViews(checking, checking.at).every((l) => l.time === 'Not checked'),
  );
  const later = read(snapshots.filter((x) => x.case === 'start')[1]);
  assert.deepEqual(
    lightViews(later, later.at).map((l) => l.time),
    [
      'No switch',
      'Running',
      'Not checked',
      'Not checked',
      'Not checked',
      'Not checked',
    ],
  );
  // A dash while switching reads "Not needed".
  const dash = readSwitchReadout({
    ...snapshot('normal', 'Test question sent').expected,
    stages: snapshot('normal', 'Test question sent').expected.stages.map((s) =>
      s.id === 'check' ? { ...s, state: 'na', fact: '' } : s,
    ),
  });
  assert.equal(lightViews(dash, dash.at)[0].fact, 'Not needed');
  // A done light with a caveat keeps its small gold dot; a light that is not green has none.
  const caveat = read(snapshot('restore', 'Going back'));
  assert.equal(lightViews(caveat, caveat.at)[0].note, true);
  const noted = readSwitchReadout({
    ...snapshot('restore', 'Going back').expected,
    stages: snapshot('restore', 'Going back').expected.stages.map((s, i) =>
      i === 0 ? { ...s, state: 'active' } : s,
    ),
  });
  assert.equal(lightViews(noted, noted.at)[0].note, false);
});

test('while lights fill in one by one, a light waiting its turn shows no caption of the state it has not reached', () => {
  const done = read(snapshot('normal', 'All six green, switch recorded'));
  const shown = ['ok', 'ok', 'active', 'pending', 'pending', 'pending'];
  const lights = lightViews(done, done.at, shown);
  assert.deepEqual(
    lights.map((l) => l.state),
    shown,
  );
  assert.deepEqual(
    lights.map((l) => l.fact),
    ['Cleared to go', 'New session', '', '', '', ''],
  );
  assert.equal(lights[2].word, 'working');
  // 1.62 redesign: the light is "Loading" (Load is the network's demand).
  assert.equal(lightLabel(lights[2]), 'Loading: working');
});

test('the steps behind a light carry their step numbers; all steps add the internal names', () => {
  const r = read(snapshot('normal', 'Load and network in parallel'));
  const network = stepViews(r, 'network', options);
  assert.deepEqual(
    network.map((x) => [x.step, x.label]),
    [
      [6, 'Network accepts this Mac'],
      [7, 'Network lists the model'],
    ],
  );
  const all = stepViews(r, null, options);
  assert.equal(all.length, 11);
  assert.deepEqual(
    all.map((x) => x.id),
    [
      'req',
      'pre',
      'purge',
      'budget',
      'cmd',
      'sess',
      'load',
      'trust',
      'roster',
      'decode',
      'done',
    ],
  );
  assert.ok(all.every((x) => x.code && typeof x.step === 'number'));
  // A step into a running switch reads "+4.2 s"; a step nothing happened to has no time and says so.
  const pending = all.find((x) => x.id === 'decode');
  assert.equal(pending.time, '');
  assert.equal(pending.detail, 'Waiting its turn');
  assert.ok(
    all
      .filter((x) => x.state === 'ok')
      .every((x) => /^\+\d+\.\d s$/.test(x.time)),
  );
  // The steady views use the clock, and "Not checked yet".
  const outage = read(snapshot('outage', 'The 5:28 PM screenshot moment'));
  const steady = stepViews(outage, null, options);
  const decode = steady.find((x) => x.id === 'decode');
  assert.deepEqual([decode.detail, decode.time], ['Not checked yet', '']);
  const load = steady.find((x) => x.id === 'load');
  assert.deepEqual([load.state, load.time], ['bad', '5:27:00 PM']);
  assert.equal(
    steady.find((x) => x.id === 'roster').detail,
    'Not needed right now',
  );
});

test('the log reads newest first with the Mac’s clock', () => {
  const r = read(snapshot('restore', 'Back on the previous model'));
  const log = logViews(r, options);
  assert.deepEqual(
    log.map((x) => x.title),
    [
      'Gemma 4 26B verified',
      'Going back to Gemma 4 26B',
      'Darkbloom could not load it',
      'You picked Qwen 3.5 35B A3B',
    ],
  );
  assert.equal(log.at(-1).time, '5:08:20 PM');
  assert.deepEqual(
    logViews(read(snapshot('normal', 'Request taken')), options),
    [],
  );
});

// 1.61 G3: the model line, the warm-up line and the MODEL pill.
const { pillView, readoutModelLine, readoutWarmLine } = view;
const { modelPill } = await import('./switch-readout.ts');

test('the model line is the mock’s, for all 36 snapshots', () => {
  for (const s of snapshots) {
    const r = read(s);
    const line = readoutModelLine(r, options);
    assert.equal(
      `${line.name} · ${line.text}`,
      s.ui.modelLine,
      `${s.case} ${s.label} (${r.kind})`,
    );
  }
});

test('the model line says in memory, not in memory or checking, and shows no memory numbers', () => {
  const by = (kind, label) =>
    readoutModelLine(
      read(
        snapshots.find(
          (s) => s.expected.kind === kind && (!label || s.label === label),
        ),
      ),
      options,
    );
  assert.deepEqual([by('ready').loaded, by('ready').checking], [true, false]);
  assert.deepEqual(
    [by('checking').loaded, by('checking').checking],
    [false, true],
  );
  // Loading in a running switch is working (purple); nothing else is.
  for (const s of snapshots) {
    const line = readoutModelLine(read(s), options);
    assert.equal(
      line.working,
      ['switching', 'restoring'].includes(s.expected.kind) &&
        line.text === 'Loading',
      `${s.case} ${s.label}`,
    );
  }
  for (const s of snapshots) {
    const { text } = readoutModelLine(read(s), options);
    assert.doesNotMatch(text, /GB|\d+\.\d/, `${s.case} ${s.label}`);
    assert.doesNotMatch(text, /undefined|NaN|null/);
  }
  // Not in memory and the last ready second is known: since when. Unknown: just Not loaded.
  const out = read(snapshots[26]);
  assert.equal(readoutModelLine(out, options).text, 'Not loaded since 5:25 PM');
  assert.equal(
    readoutModelLine({ ...out, lastReadyAt: null }, options).text,
    'Not loaded',
  );
  // A payload that names no model has no line (never a guess).
  assert.equal(
    readoutModelLine({ ...out, to: null, from: null }, options),
    null,
  );
});

test('the warm-up line shows the last attempt with its time, and is hidden once the model is loaded', () => {
  for (const s of snapshots) {
    const r = read(s);
    const at = `${s.case} ${s.label} (${r.kind})`;
    const line = readoutWarmLine(r, options);
    // Not in memory, the mock words the last attempt itself (checked below, with its time).
    const inMemory = r.stages.find((l) => l.id === 'load').state === 'ok';
    if (r.kind === 'notready' && !inMemory) continue;
    assert.equal(line, s.ui.warmLine, at);
  }
  // Ready, done, restored and checking say nothing.
  for (const s of snapshots) {
    const r = read(s);
    if (['ready', 'done', 'restored', 'checking'].includes(r.kind))
      assert.equal(readoutWarmLine(r, options), '', `${s.case} ${s.label}`);
  }
  // Not ready: the last attempt, in the engine's own words and with its time.
  const times = {
    23: '5:25:05 PM',
    24: '5:25:45 PM',
    25: '5:27:00 PM',
    26: '5:27:00 PM',
  };
  for (const [i, time] of Object.entries(times)) {
    const line = readoutWarmLine(read(snapshots[i]), options);
    assert.ok(line.includes(time), `${i}: ${line}`);
    assert.doesNotMatch(line, /undefined|NaN|null/);
  }
  // In memory but not counted: the mock's line, whatever link holds it up (a closed door, a
  // network that does not accept this Mac, a check not done); never "X is loaded" news
  // under a red pill.
  const back = read(snapshots[27]);
  assert.equal(
    readoutWarmLine(back, options),
    'Back in memory. Not counted yet.',
  );
  const steadyRows = (rows) =>
    back.rows.map((row) => ({ ...row, ...rows[row.id] }));
  for (const rows of [
    { sess: { state: 'bad', detail: 'Darkbloom is not admitting work' } },
    { trust: { state: 'pending', detail: 'Not accepted yet' } },
    { load: { detail: 'GPT-OSS 20B is loaded' } },
  ])
    assert.equal(
      readoutWarmLine({ ...back, rows: steadyRows(rows) }, options),
      'Back in memory. Not counted yet.',
    );
  // Only the newest attempt: the 5:27 PM line does not repeat the 5:25 PM tries.
  assert.doesNotMatch(readoutWarmLine(read(snapshots[26]), options), /5:25/);
  // A held switch without a next-try time falls back to the reason, never a made-up time.
  const held = read(snapshots[10]);
  assert.equal(
    readoutWarmLine({ ...held, nextTryAt: null }, options),
    held.now.text,
  );
});

test('the MODEL pill is the readout’s word; Idle only for a ready model nothing paid in 10 minutes', () => {
  for (const s of snapshots) {
    const r = read(s);
    assert.deepEqual(pillView(r), s.ui.modelPill, `${s.case} ${s.label}`);
    assert.deepEqual(pillView(r), modelPill(r));
    const idle = pillView(r, true);
    if (s.ui.modelPill.text === 'Serving')
      assert.deepEqual(idle, { tone: 'ok', text: 'Waiting for paid jobs' });
    else assert.deepEqual(idle, s.ui.modelPill);
  }
  // Serving needs the model in memory: a red Load never reads Serving, paid or not.
  for (const s of snapshots.filter(
    (x) => x.expected.stages.find((l) => l.id === 'load').state === 'bad',
  )) {
    assert.notEqual(pillView(read(s)).text, 'Serving');
    assert.notEqual(pillView(read(s), false).tone, 'ok');
  }
});

test('a strip line that wraps keeps its time or duration whole and the dot with the word before it', () => {
  assert.equal(
    holdTogether('GPT-OSS 20B is ready · 45.9 s'),
    'GPT-OSS 20B is ready\u00A0· 45.9\u00A0s',
  );
  assert.equal(
    holdTogether('GPT-OSS 20B is not loaded · 3:06'),
    'GPT-OSS 20B is not loaded\u00A0· 3:06',
  );
  // Nothing to hold together: the words are unchanged.
  assert.equal(
    holdTogether('Switching to GPT-OSS 20B'),
    'Switching to GPT-OSS 20B',
  );
  // Only the whitespace differs from the words the golden file pins.
  for (const s of snapshots) {
    const strip = readoutStrip(read(s), read(s).at, options);
    if (strip)
      assert.equal(
        holdTogether(strip.text).replace(/\u00A0/g, ' '),
        strip.text,
        `${s.case} ${s.label}`,
      );
  }
});
