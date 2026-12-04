// Beta 59 preview + Confirm (lib/mode-confirm.ts): the Confirm bar's words, the estimate rules
// and the timed choice. The engine side is native/test_mode_confirm.py.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { QWEN_WRITES_NOTE } from './disk-writes.ts';
import {
  GEMMA,
  RESTART,
  SET_NOTE,
  confirmText,
  defaultThen,
  effectiveChange,
  estimateLabel,
  homeChoices,
  managerConfirmBody,
  RECOMMENDED,
  manualConfirmBody,
  modelEstimate,
  setEstimate,
  startPreview,
  timedChoice,
} from './mode-confirm.ts';

const Q9 = 'qwen3.5-9b';
const NEMO = 'nemotron';
const names = {
  [GEMMA]: 'Gemma 4 26B',
  [Q9]: 'Qwen 3.5 9B',
  [NEMO]: 'Nemotron',
};
const name = (id) => names[id] ?? id;
const applied = (over = {}) => ({
  mode: 'manager',
  serving: [GEMMA],
  running: true,
  home: GEMMA,
  takeover: null,
  enrolled: false,
  canJoin: true,
  ...over,
});
const preview = (a, over = {}) => ({
  ...startPreview(over.mode ?? 'manual', a),
  ...over,
});

test('a preview starts from what runs and changes nothing until Confirm', () => {
  const a = applied();
  const p = startPreview('manual', a);
  assert.deepEqual(p.picks, [GEMMA]);
  assert.equal(p.runFor, 0);
  assert.equal(p.change, '');
  assert.equal(p.home, GEMMA);
  // Previewing the mode that is on, unchanged, needs no Confirm.
  assert.equal(confirmText(applied({ mode: 'manual' }), p, name), null);
  assert.equal(confirmText(a, startPreview('manager', a), name), null);
});

test('Manual: what restarts, in the mock’s words', () => {
  const a = applied();
  assert.deepEqual(confirmText(a, preview(a, { picks: [GEMMA, Q9] }), name), {
    text: `Run Gemma 4 26B + Qwen 3.5 9B. ${RESTART}`,
    ready: true,
    note: QWEN_WRITES_NOTE, // Qwen is not running yet (lib/disk-writes.test.mjs)
  });
  assert.equal(RESTART, 'Darkbloom restarts: a few minutes without work.');
  assert.deepEqual(confirmText(a, preview(a, { picks: [GEMMA] }), name), {
    text: 'Turn the Manager off. Gemma 4 26B keeps running: nothing restarts.',
    ready: true,
  });
  assert.equal(confirmText(a, preview(a, { picks: [] }), name).ready, false);
});

test('Manual timed: says where it goes after, and which model it goes back to', () => {
  const a = applied({ mode: 'manual' });
  const p = preview(a, { picks: [Q9], runFor: 4, then: 'previous' });
  assert.equal(
    confirmText(a, p, name).text,
    `Run Qwen 3.5 9B for 4 h, then back to Gemma 4 26B. ${RESTART}`,
  );
  assert.match(
    confirmText(a, { ...p, then: 'manager' }, name).text,
    /then the Manager\./,
  );
  assert.match(
    confirmText(a, { ...p, then: 'autopilot' }, name).text,
    /then Autopilot\./,
  );
  // The running model can't be "tried"; a stopped Darkbloom isn't started for a timed run.
  assert.equal(confirmText(a, { ...p, picks: [GEMMA] }, name).ready, false);
  assert.equal(
    confirmText(applied({ running: false, serving: [] }), p, name).ready,
    false,
  );
});

test('a timed run started from the Manager goes back to the Manager unless you choose', () => {
  // Andrew, Oct 16: End trial turns the Manager back on if it was on before the trial.
  const on = applied();
  assert.equal(defaultThen(on), 'manager');
  const p = preview(on, { picks: [Q9], runFor: 1 });
  assert.equal(p.then, 'manager');
  assert.equal(
    confirmText(on, p, name).text,
    `Run Qwen 3.5 9B for 1 h, then the Manager. ${RESTART}`,
  );
  // What the Mac is sent: it turns the Manager on when the trial ends.
  const body = manualConfirmBody({
    preview: p,
    requestId: 'r1',
    expectedControl: 'c',
    expectedProvider: 'p',
    expectedSession: 's',
    verifyRuntime: false,
  });
  assert.equal(body.runFor, 1);
  assert.equal(body.then, 'manager');
  // A choice is kept across tabs, and "Back to what runs now" stays one tap away.
  const chosen = startPreview('manual', on, { ...p, then: 'previous' });
  assert.equal(chosen.then, 'previous');
  assert.equal(startPreview('manager', on, chosen).then, 'previous');
});

test('with the Manager off, or unable to take over after a run, Then starts at back to what runs', () => {
  const off = applied({ mode: 'manual' });
  assert.equal(defaultThen(off), 'previous');
  const p = preview(off, { picks: [Q9], runFor: 1 });
  assert.equal(p.then, 'previous');
  assert.equal(
    confirmText(off, p, name).text,
    `Run Qwen 3.5 9B for 1 h, then back to Gemma 4 26B. ${RESTART}`,
  );
  // Never a default that thenUnavailable refuses (the Manager has no saved plan yet).
  assert.equal(defaultThen(applied({ firstPlan: true })), 'previous');
});

test('a timed set is not sent in 59: one model only, and Then only with a time', () => {
  const a = applied();
  assert.deepEqual(
    timedChoice(preview(a, { picks: [Q9], runFor: 8, then: 'manager' })),
    {
      runFor: 8,
      then: 'manager',
    },
  );
  assert.deepEqual(timedChoice(preview(a, { picks: [Q9, GEMMA], runFor: 8 })), {
    runFor: 0,
  });
  assert.deepEqual(
    timedChoice(preview(a, { picks: [Q9], runFor: 0, then: 'autopilot' })),
    { runFor: 0 },
  );
});

test('Manager: takeover, already running, change and home', () => {
  const off = applied({ mode: 'manual' });
  assert.equal(
    confirmText(off, preview(off, { mode: 'manager' }), name).text,
    'Turn the Manager on. Gemma 4 26B is already running: nothing restarts.',
  );
  const pair = applied({
    mode: 'manual',
    serving: [GEMMA, NEMO],
    takeover: GEMMA,
  });
  assert.equal(
    confirmText(pair, preview(pair, { mode: 'manager' }), name).text,
    `Turn the Manager on and start Gemma 4 26B alone. ${RESTART}`,
  );
  const on = applied();
  assert.equal(
    confirmText(on, preview(on, { mode: 'manager', change: Q9 }), name).text,
    `Run Qwen 3.5 9B now; Gemma 4 26B stays the Manager’s model. ${RESTART}`,
  );
  // "Select model" left empty, or the model already running: no move.
  assert.equal(
    confirmText(on, preview(on, { mode: 'manager', change: GEMMA }), name),
    null,
  );
  assert.equal(
    confirmText(on, preview(on, { mode: 'manager', home: Q9 }), name).text,
    `Run Qwen 3.5 9B. The Manager moves to it and won’t switch away. ${RESTART}`,
  );
});

test('Manager: Run is Recommended or a model you choose (remove-home-model step 3)', () => {
  const following = applied({ following: true, recommended: Q9 });
  const p = preview(following, { mode: 'manager' });
  assert.equal(p.run, RECOMMENDED); // what runs now: nothing to confirm
  assert.equal(confirmText(following, p, name), null);
  assert.equal(
    confirmText(following, { ...p, run: Q9 }, name).text,
    `Run Qwen 3.5 9B. The Manager moves to it and won’t switch away. ${RESTART}`,
  );
  const body = (a, run) =>
    managerConfirmBody({
      applied: a,
      preview: { ...preview(a, { mode: 'manager' }), run },
      requestId: 'r',
      expectedControl: 'v',
    });
  assert.equal(body(following, Q9).home, Q9);
  assert.equal(body(following, Q9).follow, undefined);
  // Your pick held: Recommended lets go of it.
  const held = applied({ following: true, held: true, home: Q9, recommended: GEMMA });
  assert.equal(preview(held, { mode: 'manager' }).run, Q9);
  assert.equal(
    confirmText(held, { ...preview(held, { mode: 'manager' }), run: RECOMMENDED }, name).text,
    'Run the recommended model (Gemma 4 26B now). The Manager moves only when another model pays clearly more for 15 minutes.',
  );
  assert.deepEqual(
    [body(held, RECOMMENDED).follow, body(held, RECOMMENDED).home],
    [true, undefined],
  );
  // Following off (an older Mac): nothing sent until you choose; the page shows Recommended.
  assert.equal(preview(applied(), { mode: 'manager' }).run, '');
  const off = applied({ mode: 'manual' });
  assert.match(
    confirmText(off, { ...preview(off, { mode: 'manager' }), run: RECOMMENDED }, name).text,
    /^Turn the Manager on and run the recommended model\./,
  );
});

test('Autopilot: Join says what happens; nothing when joined or not offered', () => {
  const a = applied();
  assert.match(
    confirmText(a, preview(a, { mode: 'autopilot' }), name).text,
    /^Join Darkbloom Autopilot\. It starts in shadow mode: it watches and changes no models yet\./,
  );
  assert.equal(
    confirmText(
      applied({ enrolled: true }),
      preview(a, { mode: 'autopilot' }),
      name,
    ),
    null,
  );
  assert.equal(
    confirmText(
      applied({ canJoin: false }),
      preview(a, { mode: 'autopilot' }),
      name,
    ),
    null,
  );
});

test('estimates: next 8 h, else earned here; thin data says so', () => {
  assert.equal(
    modelEstimate({ id: 'a', incomeNext8h: { usdPerWarmHour: 0.092 } }),
    0.092,
  );
  assert.equal(
    modelEstimate({
      id: 'a',
      incomeNext8h: { usdPerWarmHour: null },
      observed: { usdPerWarmHour: 0.05, warmHours: 30 },
    }),
    0.05,
  );
  assert.equal(
    modelEstimate({
      id: 'a',
      incomeNext8h: { usdPerWarmHour: null },
      observed: { usdPerWarmHour: 0.5, warmHours: 0.2 },
    }),
    null,
  );
  const next8h = { id: 'a', incomeNext8h: { usdPerWarmHour: 0.092 } };
  const expected = { usdPerHour: 0.013, low: 0.0043, high: 0.039, tier: 'own', switchable: true };
  assert.equal(modelEstimate({ ...next8h, expected }), 0.013);
  assert.equal(
    modelEstimate({ ...next8h, expected: { ...expected, tier: 'network', switchable: false } }),
    0.092,
  );
  assert.equal(modelEstimate({ ...next8h, expected: null }), 0.092);
  assert.equal(modelEstimate(undefined), null);
  assert.equal(estimateLabel(null), 'not enough data');
  // Redesign pass 2: estimates in ≈¢/h, the glossary's unit (whole cents from 10¢).
  assert.equal(estimateLabel(0.0924), '≈9.2¢/h');
  assert.equal(estimateLabel(1.5), '≈150¢/h');
});

test('a set gets ONE estimate, never the sum, with the less-work note', () => {
  assert.equal(setEstimate([0.09, 0.03]), 0.09);
  assert.notEqual(setEstimate([0.09, 0.03]), 0.12);
  assert.equal(setEstimate([0.09]), 0.09);
  assert.equal(setEstimate([null, 0.03]), 0.03);
  assert.equal(setEstimate([null, null]), null);
  assert.equal(setEstimate([]), null);
  assert.equal(
    SET_NOTE,
    'Estimate for the set, not a promise. Each model gets less work when two run together, and the base reward is lower.',
  );
});

test('Confirm bodies: one request, only what changes', () => {
  const a = applied();
  const manual = manualConfirmBody({
    preview: preview(a, { picks: [Q9], runFor: 1, then: 'previous' }),
    requestId: 'id',
    expectedControl: 'v',
    expectedProvider: 'p',
    expectedSession: 's',
    verifyRuntime: false,
  });
  assert.deepEqual(manual, {
    action: 'confirm-mode',
    requestId: 'id',
    mode: 'manual',
    expectedControl: 'v',
    expectedProvider: 'p',
    expectedSession: 's',
    verifyRuntime: false,
    models: [Q9],
    runFor: 1,
    then: 'previous',
  });
  const manager = managerConfirmBody({
    applied: a,
    preview: preview(a, { mode: 'manager', change: Q9, home: GEMMA }),
    requestId: 'id',
    expectedControl: 'v',
  });
  assert.deepEqual(manager, {
    action: 'confirm-mode',
    requestId: 'id',
    mode: 'manager',
    expectedControl: 'v',
    change: Q9,
  });
});

test('the page: preview is page state, Confirm is the one POST, no optimizer word', () => {
  const control = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  // Tapping a mode only sets the preview: no request from the mode buttons themselves.
  const buttons = control.slice(
    control.indexOf('aria-label="Manager mode"'),
    control.indexOf('</div>', control.indexOf('aria-label="Manager mode"')),
  );
  assert.doesNotMatch(
    buttons,
    /setAutomatic|fetch\(|chooseManager|managerAction/,
  );
  assert.match(buttons, /choosePreview\('manual'\)/);
  assert.match(
    control,
    /action: 'confirm-mode'|manualConfirmBody|managerConfirmBody/,
  );
  const bar = readFileSync(
    new URL('../components/dashboard/mode-confirm-bar.tsx', import.meta.url),
    'utf8',
  );
  for (const source of [
    bar,
    readFileSync(new URL('./mode-confirm.ts', import.meta.url), 'utf8'),
  ])
    assert.doesNotMatch(
      source.replace(/\/\/.*$|\/\*[\s\S]*?\*\//gm, ''),
      /'[^']*[Oo]ptimizer[^']*'|`[^`]*[Oo]ptimizer[^`]*`/,
    );
  // Two choices, Recommended or a model you pick (Andrew, Oct 29), never "Manager chooses".
  assert.match(bar, /role="radiogroup"/);
  assert.match(bar, /A model you pick/);
  assert.doesNotMatch(
    bar.replace(/\/\/.*$|\/\*[\s\S]*?\*\//gm, ''),
    /Manager chooses|Home model|'[^'\n]*\b[Hh]ome\b[^'\n]*'/,
  );
  assert.doesNotMatch(bar, /Home model|Change model/);
  assert.match(bar, /Recommended/);
});

test('Home model offers only available models in the Manager’s pool (BK Guardian, Oct 13)', () => {
  const models = [
    { id: GEMMA, available: true },
    { id: Q9, available: true },
    { id: NEMO, available: false },
    { id: 'other', available: true },
  ];
  assert.deepEqual(
    homeChoices(models, [GEMMA, Q9, NEMO]).map((m) => m.id),
    [GEMMA, Q9],
  );
  // No plan yet: every available model; the home it has now always stays listed.
  assert.deepEqual(
    homeChoices(models, []).map((m) => m.id),
    [GEMMA, Q9, 'other'],
  );
  assert.deepEqual(
    homeChoices(models, [GEMMA], NEMO).map((m) => m.id),
    [GEMMA, NEMO],
  );
  const bar = readFileSync(
    new URL('../components/dashboard/mode-confirm-bar.tsx', import.meta.url),
    'utf8',
  );
  assert.match(bar, /homeChoices\(models, pool, home\)/);
});

test('1.59 review: enrolled in Autopilot, Manual and Manager say turn it off first', async () => {
  const { AUTOPILOT_FIRST } = await import('./mode-confirm.ts');
  const a = applied({ enrolled: true, mode: 'autopilot' });
  for (const mode of ['manual', 'manager'])
    assert.deepEqual(confirmText(a, preview(a, { mode, picks: [Q9], change: Q9 }), name), {
      text: AUTOPILOT_FIRST,
      ready: false,
    });
  assert.equal(AUTOPILOT_FIRST, 'Turn off Darkbloom Autopilot first.');
});

test('1.59 review: a Manager that can’t start says why in its preview', () => {
  const a = applied({ mode: 'manual', serving: [GEMMA, Q9], managerBlock: 'Review the saved plan first.' });
  assert.deepEqual(confirmText(a, preview(a, { mode: 'manager' }), name), {
    text: 'Review the saved plan first.',
    ready: false,
  });
  // Manual is unaffected; a Manager that is on has no block.
  assert.equal(confirmText(a, preview(a, { picks: [GEMMA] }), name).ready, true);
});

test('1.59 review: Stop Darkbloom and Model & service details show in every mode; Guide matches', () => {
  const control = readFileSync(new URL('../components/dashboard/optimizer-control.tsx', import.meta.url), 'utf8');
  const block = control.slice(control.indexOf('id="controls"'), control.indexOf('<ManualModelControl'));
  assert.doesNotMatch(block, /hidden=/);
  // 1.62 polish: a trial or trip line sits in the Models card, or in the Manager card in
  // Manager mode (once either way); Stop Darkbloom is the serving line's button and Model &
  // service details the card's last fold, in every mode. Oct 24 audit: banners(inCard) is a
  // function; the Manager card passes showManagerCard so a trial or trip its status block
  // already names (with End trial / End trip on its own row) is not printed a second time.
  assert.match(control, /\{mode59 !== 'manager' && banners\(false\)\}/);
  assert.match(
    control,
    /<StdCard title="Manager" className="optimizer-manager-card">\s*\{managerStatus\}\s*\{banners\(showManagerCard\)\}/,
  );
  assert.match(control, /\{!inCard && trial && \(/);
  assert.match(control, /\{!inCard && ruleTrip && \(/);
  const manual = readFileSync(
    new URL('../components/dashboard/manual-model.tsx', import.meta.url),
    'utf8',
  );
  assert.match(manual, /actionLabel="Stop Darkbloom"/);
  assert.match(
    manual,
    /\{children\}\s*<FoldRow\s+className="manual-service-details"\s+label="Model & service details"/,
  );
  const guide = readFileSync(new URL('./guide-content.ts', import.meta.url), 'utf8');
  assert.match(guide, /tick as many as you like, then Confirm\./);
  assert.doesNotMatch(guide, /press Run/);
  assert.match(guide, /open Model & service details on Control → Now/);
});

test('a Manager that can’t start blocks a Change model pick too (Guardian nit)', () => {
  const a = applied({ mode: 'manual', managerBlock: 'Review the saved plan first.' });
  assert.deepEqual(confirmText(a, preview(a, { mode: 'manager', change: Q9 }), name), {
    text: 'Review the saved plan first.',
    ready: false,
  });
});

test('a list Darkbloom still offers blocks turning the Manager on, not Change model: the pick replaces it', () => {
  // Autopilot's Turn off leaves its whole set up until the next start (blocker 'wider-list').
  const block =
    'Darkbloom is still offering 4 models. Pick one model in BloomGauge’s model controls.';
  const four = [GEMMA, Q9, NEMO, 'gpt-oss-20b'];
  const a = applied({
    mode: 'manual',
    serving: four,
    home: null,
    managerBlock: block,
    pickClears: true,
    current: GEMMA,
  });
  assert.deepEqual(confirmText(a, preview(a, { mode: 'manager' }), name), {
    text: block,
    ready: false,
  });
  const change = confirmText(a, preview(a, { mode: 'manager', change: Q9 }), name);
  assert.equal(change.ready, true);
  assert.match(change.text, /^Turn the Manager on and run Qwen 3\.5 9B now\./);
  assert.equal(effectiveChange(a, preview(a, { mode: 'manager', change: Q9 })), Q9);
  // The model the launch agent names is what the Mac takes as running: it drops a change to it
  // (native/mode_confirm.py), so the block holds and nothing is offered that it would refuse.
  assert.equal(effectiveChange(a, preview(a, { mode: 'manager', change: GEMMA })), '');
  assert.deepEqual(confirmText(a, preview(a, { mode: 'manager', change: GEMMA }), name), {
    text: block,
    ready: false,
  });
  // Any other block still holds Change model back (the Guardian nit above): the flag is only
  // set for this one, and the launch agent's model is only special under it.
  const other = applied({
    mode: 'manual',
    serving: four,
    home: null,
    managerBlock: block,
    current: GEMMA,
  });
  assert.equal(confirmText(other, preview(other, { mode: 'manager', change: Q9 }), name).ready, false);
  assert.equal(effectiveChange(other, preview(other, { mode: 'manager', change: GEMMA })), GEMMA);
  // The Manager has never run: Change model waits for its first On, and the first On is what the
  // block holds back, so the block's own words show.
  const fresh = applied({ ...a, firstPlan: true });
  assert.deepEqual(confirmText(fresh, preview(fresh, { mode: 'manager', change: Q9 }), name), {
    text: block,
    ready: false,
  });
});

test('Change model = the home while away on a trip you can end is the way back', () => {
  const away = applied({ serving: [Q9], endable: true });
  const p = preview(away, { mode: 'manager', change: GEMMA });
  assert.equal(effectiveChange(away, p), GEMMA);
  assert.deepEqual(confirmText(away, p, name), {
    text: `Go back to Gemma 4 26B now. ${RESTART}`,
    ready: true,
  });
  assert.equal(managerConfirmBody({ applied: away, preview: p, requestId: 'r', expectedControl: 'c', expectedProvider: 'p', firstPlan: null }).change, GEMMA);
  // Nothing to end (a pay switch, a pin): the pick stays dropped and no bar shows.
  const stuck = applied({ serving: [Q9] });
  assert.equal(effectiveChange(stuck, preview(stuck, { mode: 'manager', change: GEMMA })), '');
  assert.equal(confirmText(stuck, preview(stuck, { mode: 'manager', change: GEMMA }), name), null);
  // Home already runs: nothing to go back from.
  const home = applied({ endable: true });
  assert.equal(effectiveChange(home, preview(home, { mode: 'manager', change: GEMMA })), '');
  // With a new home chosen too it is an ordinary trip, not the way back.
  const moved = preview(away, { mode: 'manager', change: GEMMA, home: NEMO });
  assert.match(confirmText(away, moved, name).text, /^Run Gemma 4 26B now; Nemotron stays the Manager’s model\./);
});

test('the Manager card passes the list blocker on to the preview', () => {
  const control = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  assert.match(control, /pickClears: state\?\.automatic\.blocker\?\.code === 'wider-list'/);
  assert.match(control, /current: state\?\.currentModel \?\? null/);
});

test('59.1: Confirm never offers what the backend refuses', async () => {
  const { thenUnavailable, SEVERAL_SERVING } = await import('./mode-confirm.ts');
  // The Manager never ran: Change model and "Then: Manager" wait for its first On.
  const fresh = applied({ mode: 'manual', firstPlan: true });
  assert.deepEqual(confirmText(fresh, preview(fresh, { mode: 'manager', change: Q9 }), name), {
    text: 'Turn the Manager on once first, then change its model.',
    ready: false,
  });
  const timed = preview(fresh, { picks: [Q9], runFor: 1, then: 'manager' });
  assert.equal(confirmText(fresh, timed, name).ready, false);
  assert.match(confirmText(fresh, timed, name).text, /Turn the Manager on once first/);
  assert.ok(thenUnavailable(fresh).manager);
  assert.equal(thenUnavailable(applied()).manager, undefined);
  // Autopilot can't be joined from here (the phone, an older Darkbloom): its chip is off.
  const phone = applied({ mode: 'manual', canJoin: false });
  assert.ok(thenUnavailable(phone).autopilot);
  assert.equal(confirmText(phone, preview(phone, { picks: [Q9], runFor: 1, then: 'autopilot' }), name).ready, false);
  // 3+ models served: a timed run is refused; a stopped Darkbloom: no Change model.
  const many = applied({ mode: 'manual', serving: [GEMMA, NEMO, 'x'] });
  assert.deepEqual(confirmText(many, preview(many, { picks: [Q9], runFor: 4, then: 'previous' }), name), {
    text: SEVERAL_SERVING,
    ready: false,
  });
  const stopped = applied({ running: false, serving: [] });
  assert.equal(confirmText(stopped, preview(stopped, { mode: 'manager', change: Q9 }), name).ready, false);
  // Allowed cases stay ready.
  assert.equal(confirmText(applied(), preview(applied(), { mode: 'manager', change: Q9 }), name).ready, true);
  const bar = readFileSync(new URL('../components/dashboard/mode-confirm-bar.tsx', import.meta.url), 'utf8');
  assert.match(bar, /disabled=\{disabled \|\| !!unavailable\[c\.value\]\}/);
});

test('59.1: cache cleanup is pointed to where it lives (Model & service details on Control → Now)', () => {
  const read = (f) => readFileSync(new URL(`../${f}`, import.meta.url), 'utf8');
  for (const f of [
    'native/optimizer_start.py',
    'native/demand_optimizer.py',
    'native/cache_recovery.py',
    'native/guardian_fit.py',
    'components/dashboard/optimizer-tab.tsx',
  ]) {
    const text = read(f).replace(/'\s*\n\s*'/g, '').replace(/\s+/g, ' ');
    assert.match(text, /Model (&|&amp;) service details on Control → Now/, f);
    assert.doesNotMatch(text, /cache cleanup in (the manual )?Model controls|Manual model controls → Enable/i, f);
  }
  assert.doesNotMatch(read('native/manager.py'), /manual model controls in Control → Now/);
});

test('59.1: the Confirm bar adds no home-indicator inset (the tab bar has it)', () => {
  const css = readFileSync(new URL('../components/dashboard/mode-confirm.css', import.meta.url), 'utf8');
  const bar = css.slice(css.indexOf('.mode-confirm-bar {'), css.indexOf('}', css.indexOf('.mode-confirm-bar {')));
  assert.doesNotMatch(bar.replace(/\/\*[\s\S]*?\*\//g, ''), /safe-area-inset/);
  const app = readFileSync(new URL('../app/globals.css', import.meta.url), 'utf8');
  assert.match(app, /\.app-bottom-nav \{[\s\S]*?env\(safe-area-inset-bottom\)/);
});

test('59.1: a failed estimate read drops the old figures and says so', async () => {
  const M = await import('./mode-confirm.ts');
  assert.equal(M.estimateText(M.NO_ESTIMATES, [Q9]), ''); // first answer on its way
  const good = M.estimatesRead([
    { id: Q9, incomeNext8h: { usdPerWarmHour: 0.03 } },
    { id: GEMMA, incomeNext8h: { usdPerWarmHour: 0.09 } },
  ]);
  assert.equal(M.estimateText(good, [Q9]), '≈3.0¢/h');
  assert.equal(M.estimateText(good, [Q9, GEMMA]), '≈9.0¢/h'); // a set: never the sum
  // Then a 500: nothing stale is kept.
  const failed = M.estimatesFailed();
  assert.equal(failed.values, null);
  assert.equal(M.estimateText(failed, [Q9]), 'estimate unavailable');
  const bar = readFileSync(new URL('../components/dashboard/mode-confirm-bar.tsx', import.meta.url), 'utf8');
  assert.match(bar, /onError: \(\) => setEstimates\(estimatesFailed\(\)\)/);
  assert.doesNotMatch(bar, /onError: \(\) => \{\}/);
});

test('1.63: the network evidence switch is gone from the card and the intro (Andrew, Oct 21)', () => {
  const read = (f) => readFileSync(new URL(`../${f}`, import.meta.url), 'utf8');
  const control = read('components/dashboard/optimizer-control.tsx');
  assert.doesNotMatch(control, /Switch on strong network evidence|onExcursions/);
  for (const f of ['components/dashboard/optimizer-intro.tsx', 'lib/optimizer-intro.ts']) {
    assert.doesNotMatch(read(f).replace(/\s+/g, ' '), /Switch on strong network evidence/, f);
    assert.doesNotMatch(read(f), /Switch to better models/, f);
  }
});

test('1.62 polish: one line for what’s serving, in every mode (59.1: its state shows once)', () => {
  const read = (f) => readFileSync(new URL(`../components/dashboard/${f}`, import.meta.url), 'utf8');
  // No "Model controls" heading with its own pill any more: the Models card's serving line
  // (name, state word, Stop) shows in Manual, Manager and Autopilot alike.
  assert.doesNotMatch(read('optimizer-control.tsx'), /heading=|pill=/);
  const manual = read('manual-model.tsx');
  assert.doesNotMatch(manual, /manual-model-heading|Model controls<\/strong>/);
  assert.match(
    manual,
    /<ActionRow\s+label=\{[\s\S]*?servingNames\.join\(' \+ '\)/,
  );
  // The Manager card has no Serving now row (Oct 30 pass): the status card and the Models
  // card's serving line say whether it is ready.
  assert.match(read('optimizer-control.tsx'), /serving=\{false\}/);
  // Manual's checklist still marks which model runs.
  assert.match(
    read('manual-models-menu.tsx'),
    /<span className="manual-picker-badge serving">Serving<\/span>/,
  );
});

test('1.62 polish 21: the Confirm bar shows only with something to confirm; Confirm still sends every change', async () => {
  const { confirmBarLine, previewChanges } = await import('./mode-confirm.ts');
  // Manual with nothing serving and nothing previewed: "Choose a model." had a disabled Confirm
  // and a Cancel with nothing to drop. No bar.
  const idle = applied({ mode: 'manual', serving: [], running: false, home: null });
  const none = startPreview('manual', idle);
  assert.deepEqual(confirmText(idle, none, name), { text: 'Choose a model.', ready: false });
  assert.equal(confirmBarLine(confirmText(idle, none, name), idle, null), null);
  // Ticking a model and unticking it again changes nothing: still no bar.
  assert.equal(previewChanges(idle, { ...none, picks: [] }), false);
  assert.equal(confirmBarLine(confirmText(idle, none, name), idle, { ...none, picks: [] }), null);
  // A pick is a change Confirm can send: the bar shows, ready.
  const pick = { ...none, picks: [Q9] };
  assert.deepEqual(confirmBarLine(confirmText(idle, pick, name), idle, pick), {
    text: 'Start Darkbloom with Qwen 3.5 9B: a few minutes before work.',
    ready: true,
    note: QWEN_WRITES_NOTE,
  });
  // Every ready line shows, previewed or not: Confirm is never hidden from a change it can send.
  const stoppedWithSaved = applied({ mode: 'manual', serving: [GEMMA], running: false });
  const ready = confirmText(stoppedWithSaved, startPreview('manual', stoppedWithSaved), name);
  assert.equal(ready.ready, true);
  assert.deepEqual(confirmBarLine(ready, stoppedWithSaved, null), ready);
  // Your preview that changes something but can't be sent yet keeps its line: it says what is
  // missing (Confirm disabled) and Cancel drops the preview.
  const fresh = applied({ mode: 'manual', firstPlan: true });
  const early = preview(fresh, { mode: 'manager', change: Q9 });
  const blocked = confirmText(fresh, early, name);
  assert.equal(blocked.ready, false);
  assert.deepEqual(confirmBarLine(blocked, fresh, early), blocked);
  const timed = preview(applied({ mode: 'manual' }), { picks: [GEMMA], runFor: 1 });
  assert.equal(previewChanges(applied({ mode: 'manual' }), timed), true);
  assert.equal(confirmBarLine(null, idle, pick), null);
  // The page passes the bar this line; Confirm itself still checks the full line's `ready`.
  const control = readFileSync(new URL('../components/dashboard/optimizer-control.tsx', import.meta.url), 'utf8');
  assert.match(control, /<ConfirmBar\s+\/\/[^\n]*\n\s*line=\{confirmBarLine\(line, applied, preview\)\}/);
  assert.match(control, /if \(!state \|\| !line\?\.ready \|\| pending\.current\) return;/);
});

test('1.62 polish 14: one Refresh status re-reads the model controls and the mode card', () => {
  const read = (f) => readFileSync(new URL(`../components/dashboard/${f}`, import.meta.url), 'utf8');
  const control = read('optimizer-control.tsx');
  const manual = read('manual-model.tsx');
  // No second button: Check again is gone from the mode card.
  assert.doesNotMatch(control, />\s*Check again\s*</);
  // The mode card's refresh (POST /api/optimizer/control 'refresh') is asked by Refresh status.
  assert.match(control, /onRefresh=\{\(\) => void checkAgain\(\)\}\s*refreshBusy=\{sending\}/);
  assert.match(control, /action: 'refresh',\s*requestId: crypto\.randomUUID\(\),/);
  // Refresh status sends its own request too (POST /api/model-control 'refresh'), and waits
  // while either is busy.
  assert.match(manual, /function refreshBoth\(\) \{\s*void refreshStatus\(\);\s*onRefresh\?\.\(\);\s*\}/);
  assert.match(manual, /disabled=\{busy \|\| refreshBusy\}\s*onClick=\{refreshBoth\}\s*>\s*<RefreshCw size=\{16\} \/>\s*Refresh status/);
  assert.match(manual, /body: JSON\.stringify\(\{ action: 'refresh' \}\)/);
});

test('1.62 redesign: one Refresh status and no third status pill in the model controls', () => {
  const read = (f) =>
    readFileSync(
      new URL(`../components/dashboard/${f}`, import.meta.url),
      'utf8',
    );
  const manual = read('manual-model.tsx');
  // DESIGN.md §4: Check request status is folded into the one Refresh status (refreshStatus
  // re-reads an unconfirmed request); Retry same request still sends the same request again.
  assert.equal(manual.match(/Refresh status\s*<\/Button>/g)?.length, 1);
  assert.doesNotMatch(manual, /Check request status/);
  assert.match(
    manual,
    /if \(\s*retry\.current \|\|[\s\S]*?\) \{\s*setRevision\(\(n\) => n \+ 1\);\s*return;\s*\}/,
  );
  assert.match(manual, /if \(retry\.current\) void send\(retry\.current\);/);
  assert.doesNotMatch(
    read('optimizer-control.tsx'),
    /Refresh status\s*<\/Button>/,
  );
  // The serving line says its state in plain words: the header and the readout keep the pills.
  // (Pass 2: the state word is one kit row's label, the readout's word first.)
  assert.doesNotMatch(manual, /status-pill|readout-pill/);
  assert.match(
    manual,
    /const stateWord = readoutPill\s*\?\s*readoutPill\.text/,
  );
  // Pass 3: Idle reads as the app's quiet words, in neutral. 1.62.2: Serving and Idle go
  // through the one live status (lib/live-status), with its hover; the plain words stay as the
  // fallback until the snapshot's clock is known.
  assert.match(
    manual,
    /role="status"[\s\S]*?>[\s\S]*?\{status \? \(\s*<StatusLight status=\{status\} \/>\s*\) : stateWord === 'Idle' \? \(\s*'Waiting for paid jobs'\s*\) : \(\s*stateWord\s*\)\}\s*<\/span>/,
  );
});

test('1.62 redesign: Control › Now is Status, Models, Manager, Settings, This Mac and Go to', () => {
  const tab = readFileSync(
    new URL('../components/dashboard/optimizer-tab.tsx', import.meta.url),
    'utf8',
  );
  const now = tab.slice(
    tab.indexOf('<AppScreen name="now">'),
    tab.indexOf('<AppScreen name="diagnostics">'),
  );
  // Status, the problems that apply, the Models card (and the Manager card), Settings, This
  // Mac, Go to. Notifications moved to More › Settings (DESIGN.md §4, pass 2).
  let at = -1;
  for (const part of [
    '<SwitchReadoutCard',
    '<StallRecovery',
    '<AutopilotCard />',
    '<OptimizerControl',
    '<StdCard title="Settings"',
    '<ThisMacActions serving={serving} />',
    '<StdCard title="Go to" id="manage"',
  ]) {
    const next = now.indexOf(part);
    assert.ok(next > at, part);
    at = next;
  }
  assert.doesNotMatch(now, /<NotificationSettings/);
  assert.match(
    readFileSync(
      new URL('../components/dashboard/settings-screen.tsx', import.meta.url),
      'utf8',
    ),
    /<NotificationSettings \/>/,
  );
  const settings = now.slice(
    now.indexOf('<StdCard title="Settings"'),
    now.indexOf('</StdCard>', now.indexOf('<StdCard title="Settings"')),
  );
  assert.match(settings, /<KeepEarning \/>[\s\S]*<KeepModelLoaded \/>/);
  assert.doesNotMatch(settings, /NotificationSettings/);
  assert.doesNotMatch(now, /className="eyebrow"|<MoreSection/);
  // Manager Switching Rules: no link row under the rules; the old Manage links (#manage) are
  // Now's Go to card.
  const rule = tab.slice(
    tab.indexOf('<AppScreen name="rule">'),
    tab.indexOf('<AppScreen name="now">'),
  );
  assert.doesNotMatch(rule, /<NavRow|<StdCard|text-link|id="manage"/);
  // Now's Go to card doesn't repeat the Rules tab beside Now (Oct 30 pass).
  assert.doesNotMatch(now, /label="Manager Switching Rules"/);
});
