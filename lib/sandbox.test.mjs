// The Sandbox card (lib/sandbox.ts, components/dashboard/sandbox-card.tsx): its words for every
// state, the validator for the answer, the requests it sends, and the card rendered for each
// case. No app, no network, no Darkbloom.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';

// A time is shown in the person's own zone.
process.env.TZ = 'America/Chicago';

const root = new URL('../', import.meta.url);
const project = fileURLToPath(root);
// The bundler's resolution: '@/…' from the project root, extensionless .ts/.tsx.
registerHooks({
  resolve(specifier, context, next) {
    const parent = context.parentURL ?? '';
    const local =
      specifier.startsWith('@/') ||
      ((specifier.startsWith('./') || specifier.startsWith('../')) &&
        parent.startsWith(root.href) &&
        !parent.includes('/node_modules/'));
    if (local) {
      const base = specifier.startsWith('@/')
        ? fileURLToPath(new URL(specifier.slice(2), root))
        : fileURLToPath(new URL(specifier, parent));
      for (const file of [base, base + '.ts', base + '.tsx'])
        if (fs.existsSync(file) && fs.statSync(file).isFile())
          return { url: pathToFileURL(file).href, shortCircuit: true };
    }
    return next(specifier, context);
  },
  load(url, context, next) {
    // A component's own stylesheet (the bundler's job): nothing to run here.
    if (url.startsWith(root.href) && url.endsWith('.css'))
      return { format: 'module', source: '', shortCircuit: true };
    if (
      url.startsWith(root.href) &&
      !url.includes('/node_modules/') &&
      /\.tsx?$/.test(url)
    ) {
      const file = fileURLToPath(url);
      const source = ts.transpileModule(fs.readFileSync(file, 'utf8'), {
        fileName: file,
        compilerOptions: {
          module: ts.ModuleKind.ESNext,
          target: ts.ScriptTarget.ES2022,
          jsx: ts.JsxEmit.ReactJSX,
          verbatimModuleSyntax: false,
        },
      }).outputText;
      return { format: 'module', source, shortCircuit: true };
    }
    return next(url, context);
  },
});

const load = (file) => import(pathToFileURL(project + file).href);
const lib = await load('lib/sandbox.ts');
const React = await import('react');
const { renderToStaticMarkup } = await import('react-dom/server');
const { SandboxCard, SandboxCardView } = await load(
  'components/dashboard/sandbox-card.tsx',
);

const NOW = 1_800_000_000;
const slot = (total, free) => ({ total, free });
/** A reading as GET /api/sandbox answers it (placeholders only). */
const view = (over = {}) => ({
  available: true,
  reason: null,
  state: 'ready',
  known: true,
  detail: null,
  slots: { linux: slot(3, 3), macos: slot(2, 2) },
  totals: { linux: 3, macos: 2 },
  jobsRunning: 0,
  accepting: true,
  images: [],
  workspaces: null,
  cache: null,
  readAt: NOW - 20,
  stale: false,
  checking: false,
  blocker: null,
  canPause: true,
  canResume: false,
  canSlots: true,
  canRepair: false,
  repairBlocker: null,
  stuck: false,
  autoRepair: false,
  canAuto: true,
  pay: null,
  inferenceHeld: null,
  result: null,
  lastRequestId: null,
  remote: false,
  at: NOW,
  ...over,
});
const ui = (over = {}) => ({
  asking: null,
  sending: false,
  error: '',
  linux: null,
  macos: null,
  slotsOpen: false,
  ...over,
});
const noop = () => {};
const on = {
  ask: noop,
  confirm: noop,
  choose: noop,
  auto: noop,
  openSlots: noop,
};
const render = (v, state = ui()) =>
  renderToStaticMarkup(
    React.createElement(SandboxCardView, { view: v, ui: state, on, now: NOW }),
  );
const working = {
  id: 'a',
  kind: 'pause',
  status: 'working',
  detail: 'Pausing the Sandbox…',
  at: NOW,
};

test('the state line has words for every state', () => {
  const words = (o) => lib.stateText(view(o));
  assert.equal(words(), 'Ready for jobs');
  assert.equal(words({ state: 'running', jobsRunning: 1 }), 'Running 1 job');
  assert.equal(words({ state: 'running', jobsRunning: 2 }), 'Running 2 jobs');
  assert.equal(words({ state: 'paused' }), 'Paused: no new jobs');
  assert.equal(words({ state: 'stopped' }), 'Stopped');
  assert.equal(
    words({ state: 'error', detail: 'It stopped answering' }),
    'Error: It stopped answering',
  );
  assert.equal(words({ state: 'not_installed' }), 'Not set up on this Mac');
  assert.equal(words({ state: 'waitlisted' }), 'Waiting for approval');
  assert.equal(
    words({ state: 'hibernating', known: false, detail: 'asleep' }),
    'hibernating: asleep',
  );
  assert.equal(
    words({ state: null, reason: 'unreadable' }),
    'Not readable right now',
  );
});

test('amber for stopped, error and a stuck slot only', () => {
  const warn = (o) => lib.stateWarn(view(o));
  assert.deepEqual(
    [warn(), warn({ state: 'paused' }), warn({ state: 'running' })],
    [false, false, false],
  );
  assert.deepEqual(
    [
      warn({ state: 'stopped' }),
      warn({ state: 'error' }),
      warn({ stuck: true }),
    ],
    [true, true, true],
  );
});

test('slot lines leave out a platform with no slots or none reported', () => {
  assert.deepEqual(
    lib.slotLines(view({ slots: { linux: slot(3, 3), macos: slot(2, 1) } })),
    ['macOS 1 of 2 in use', 'Linux 0 of 3 in use'],
  );
  assert.deepEqual(
    lib.slotLines(view({ slots: { linux: slot(0, 0), macos: slot(2, 0) } })),
    ['macOS 2 of 2 in use'],
  );
  assert.deepEqual(
    lib.slotLines(
      view({ slots: { linux: slot(3, null), macos: slot(2, null) } }),
    ),
    [],
  );
  assert.deepEqual(lib.slotLines(view({ slots: null })), []);
});

test('an image download reads with its percentage', () => {
  const image = (o) => ({
    platform: 'macos',
    state: 'downloading',
    progress: 40.2,
    ...o,
  });
  assert.deepEqual(lib.imageLines(view({ images: [image()] })), [
    'Downloading the macOS image, 40%',
  ]);
  assert.deepEqual(
    lib.imageLines(view({ images: [image({ progress: null })] })),
    ['Downloading the macOS image'],
  );
  assert.deepEqual(
    lib.imageLines(
      view({ images: [image({ state: 'ready', progress: 100 })] }),
    ),
    [],
  );
  assert.deepEqual(
    lib.imageLines(
      view({
        state: 'downloading_images',
        images: [image({ state: 'x', platform: 'linux', progress: 5 })],
      }),
    ),
    ['Downloading the Linux image, 5%'],
  );
});

test('the VM cache is a meter in decimal GB', () => {
  const m = lib.cacheMeter(
    view({ cache: { usedBytes: 60e9, maxBytes: 100e9 } }),
  );
  assert.deepEqual(m, { text: '60 GB of 100 GB', share: 0.6 });
  assert.equal(lib.cacheMeter(view()), null);
});

test('pay: the week, up to five rows, and rows with no Mac are all your Macs', () => {
  assert.equal(lib.weekPayText(view()), null);
  const pay = {
    weekMicroUsd: 1_250_000,
    rows: Array.from({ length: 5 }, (_, i) => ({
      at: NOW - i * 3600,
      microUsd: 2_000_000 - i,
      allMacs: i === 1,
    })),
  };
  assert.equal(lib.weekPayText(view({ pay })), '$1.25 in the last 7 days');
  const rows = lib.payRows(view({ pay }), 'America/Chicago');
  assert.equal(rows.length, 5);
  assert.deepEqual(
    rows.map((r) => r.where),
    [null, 'all your Macs', null, null, null],
  );
  assert.equal(rows[0].amount, '$2.00');
  assert.equal(
    lib.weekPayText(view({ pay: { weekMicroUsd: 0, rows: [] } })),
    '$0.00 in the last 7 days',
  );
  assert.equal(
    lib.weekPayText(view({ pay: { weekMicroUsd: 4_300, rows: [] } })),
    '$0.0043 in the last 7 days',
  );
});

test('a reading over ten minutes old says so and a fresh one does not', () => {
  assert.equal(
    lib.readingText(view({ stale: true, readAt: NOW - 12 * 60 }), NOW),
    'Last read 12 min ago',
  );
  assert.equal(lib.readingText(view(), NOW), null);
});

test('busy while a command runs or its outcome is being checked', () => {
  assert.equal(lib.sandboxBusy(null), false);
  assert.equal(lib.sandboxBusy(view()), false);
  assert.equal(lib.sandboxBusy(view({ result: working })), true);
  assert.equal(lib.sandboxBusy(view({ checking: true })), true);
  assert.equal(
    lib.sandboxBusy(view({ result: { ...working, status: 'unknown' } })),
    false,
  );
});

test('Repair is offered when stopped, in error, or stuck', () => {
  const shown = (o) => lib.repairShown(view(o));
  assert.deepEqual([shown(), shown({ state: 'paused' })], [false, false]);
  assert.deepEqual(
    [
      shown({ state: 'stopped' }),
      shown({ state: 'error' }),
      shown({ stuck: true }),
    ],
    [true, true, true],
  );
});

test('jobs at a time: both counts, 0 to 16 and 0 to 2, never both 0, never unchanged', () => {
  const v = view();
  assert.equal(lib.slotsBlocker(v, 2, 1), '');
  assert.equal(lib.slotsBlocker(v, 16, 0), '');
  assert.equal(lib.slotsBlocker(v, 0, 0), lib.RANGE_TEXT);
  assert.equal(lib.slotsBlocker(v, 17, 1), lib.RANGE_TEXT);
  assert.equal(lib.slotsBlocker(v, 1, 3), lib.RANGE_TEXT);
  assert.equal(lib.slotsBlocker(v, 1.5, 1), lib.RANGE_TEXT);
  assert.equal(lib.slotsBlocker(v, 3, 2), lib.SAME_TEXT);
});

test('requests carry the exact keys the backend wants', () => {
  const id = '11111111-1111-4111-8111-111111111111';
  assert.deepEqual(lib.pauseRequest(id), { action: 'pause', requestId: id });
  assert.deepEqual(lib.resumeRequest(id), { action: 'resume', requestId: id });
  assert.deepEqual(lib.repairRequest(id), { action: 'repair', requestId: id });
  assert.deepEqual(lib.autoRequest(true, id), {
    action: 'auto',
    requestId: id,
    on: true,
  });
  assert.deepEqual(lib.slotsRequest(view(), 1, 2, id), {
    action: 'slots',
    requestId: id,
    linux: 1,
    macos: 2,
    expected: { linux: 3, macos: 2 },
  });
  assert.equal(lib.slotsRequest(view({ totals: null }), 1, 2, id), null);
});

test('readSandbox takes a whole answer and refuses a damaged one', () => {
  assert.deepEqual(lib.readSandbox(view()), view());
  const pay = {
    weekMicroUsd: 5,
    rows: [{ at: NOW, microUsd: 5, allMacs: true }],
  };
  assert.ok(
    lib.readSandbox(
      view({ pay, cache: { usedBytes: 1, maxBytes: 2 }, result: working }),
    ),
  );
  for (const bad of [
    null,
    [],
    'x',
    {},
    { ...view(), canPause: 'yes' },
    { ...view(), slots: { linux: slot(3, 4), macos: slot(2, 2) } },
    { ...view(), slots: { linux: slot(3, 3) } },
    { ...view(), totals: { linux: -1, macos: 1 } },
    { ...view(), images: [{ platform: 'windows', state: 'x', progress: 1 }] },
    { ...view(), images: [{ platform: 'linux', state: 'x', progress: 101 }] },
    { ...view(), cache: { usedBytes: 3, maxBytes: 2 } },
    { ...view(), pay: { weekMicroUsd: 1, rows: [{ at: 1, microUsd: 1 }] } },
    { ...view(), result: { ...working, status: 'later' } },
    { ...view(), at: 'now' },
  ])
    assert.equal(lib.readSandbox(bad), null, JSON.stringify(bad).slice(0, 80));
  const { at: _at, ...missing } = view();
  assert.equal(lib.readSandbox(missing), null);
});

test('an image that finished or never started is not shown as downloading', () => {
  const image = (state, progress) => ({ platform: 'macos', state, progress });
  for (const [state, progress] of [
    ['downloaded', 100],
    ['not_downloaded', null],
    ['downloading', 100],
  ])
    assert.deepEqual(
      lib.imageLines(view({ images: [image(state, progress)] })),
      [],
      state,
    );
  assert.deepEqual(lib.imageLines(view({ images: [image('pulling', 10)] })), [
    'Downloading the macOS image, 10%',
  ]);
});

test('the view carries why Repair cannot be pressed', () => {
  assert.ok(
    lib.readSandbox(view({ repairBlocker: 'A Sandbox job is running.' })),
  );
  assert.equal(lib.readSandbox(view({ repairBlocker: 3 })), null);
  const without = view();
  delete without.repairBlocker;
  assert.equal(lib.readSandbox(without), null);
});

test('no add-on folder: no card', () => {
  assert.equal(lib.showSandbox(null), false);
  assert.equal(
    lib.showSandbox(view({ available: false, reason: 'absent', state: null })),
    false,
  );
  assert.equal(lib.showSandbox(view()), true);
});

// --- the card ----------------------------------------------------------------------------
test('ready: the state, the slots and Pause, and no Resume', () => {
  const html = render(view());
  assert.match(html, /Ready for jobs/);
  assert.match(html, /macOS 0 of 2 in use/);
  assert.match(html, /aria-label="Pause the Sandbox"/);
  assert.doesNotMatch(html, /Resume the Sandbox/);
  assert.doesNotMatch(html, /Repair the Sandbox"/);
  assert.match(html, /Jobs at a time/);
  assert.doesNotMatch(html, /Terminal/);
  assert.match(html, /Repair the Sandbox when a slot is stuck/);
  assert.match(html, /aria-checked="false"/);
});

test('running: the job, the held-inference row, and amber only when it is warned', () => {
  const html = render(
    view({
      state: 'running',
      jobsRunning: 1,
      inferenceHeld: true,
      slots: { linux: slot(3, 3), macos: slot(2, 1) },
      canSlots: false,
    }),
  );
  assert.match(html, /Running 1 job/);
  assert.match(
    html,
    /Darkbloom isn’t serving models while a Sandbox job runs\./,
  );
  assert.match(html, /macOS 1 of 2 in use/);
  assert.doesNotMatch(html, /data-tone="warn"/);
  assert.doesNotMatch(
    render(view({ inferenceHeld: null })),
    /isn’t serving models/,
  );
  assert.doesNotMatch(
    render(view({ inferenceHeld: false })),
    /isn’t serving models/,
  );
});

test('paused: Resume replaces Pause', () => {
  const html = render(
    view({ state: 'paused', canPause: false, canResume: true }),
  );
  assert.match(html, /Paused: no new jobs/);
  assert.match(html, /aria-label="Resume the Sandbox"/);
  assert.doesNotMatch(html, /Pause the Sandbox/);
});

test('stuck: amber, a line saying so, and Repair', () => {
  const html = render(
    view({
      stuck: true,
      canRepair: true,
      slots: { linux: slot(3, 3), macos: slot(2, 1) },
    }),
  );
  assert.match(html, /data-tone="warn"/);
  assert.match(html, /A slot looks stuck/);
  assert.match(html, /aria-label="Repair the Sandbox"/);
});

test('error and stopped: amber with Repair, and the Sandbox’s own words for it', () => {
  const html = render(
    view({
      state: 'error',
      detail: 'The agent stopped answering',
      slots: null,
      totals: null,
      canRepair: true,
      canPause: false,
    }),
  );
  assert.match(html, /Error: The agent stopped answering/);
  assert.match(html, /data-tone="warn"/);
  assert.match(html, /Repair the Sandbox/);
  assert.match(
    render(view({ state: 'stopped', canRepair: true, canPause: false })),
    /Stopped/,
  );
});

test('busy: the answer shows, the controls wait, nothing else can be sent', () => {
  const html = render(view({ canPause: false, result: working }));
  assert.match(html, /Pausing the Sandbox…/);
  assert.match(html, /aria-live="polite"/);
  assert.match(
    html,
    /<button[^>]*disabled=""[^>]*aria-label="Pause the Sandbox"|aria-label="Pause the Sandbox"[^>]*disabled=""|disabled=""[^>]*>Pause</,
  );
});

test('an unknown outcome and an error are said in words', () => {
  const unknown = {
    ...working,
    status: 'unknown',
    detail: 'Interrupted · checking…',
  };
  assert.match(render(view({ result: unknown })), /Interrupted · checking…/);
  assert.match(
    render(
      view(),
      ui({ error: 'Not confirmed. Check the Sandbox before trying again.' }),
    ),
    /role="alert"/,
  );
});

test('a stale reading shows its age and no command can be sent', () => {
  const html = render(
    view({
      stale: true,
      readAt: NOW - 12 * 60,
      canPause: false,
      canSlots: false,
      stuck: false,
      blocker: 'BloomGauge can’t read the Sandbox right now. Try again soon.',
    }),
  );
  assert.match(html, /Last read 12 min ago/);
  assert.match(html, /can’t read the Sandbox right now/);
  assert.doesNotMatch(html, /sent nothing/);
  // an old reading is words with no controls
  assert.doesNotMatch(html, /Pause the Sandbox|Jobs at a time|stuck\b/);
});

test('unreadable at first: the card says so and offers nothing', () => {
  const html = render(
    view({
      reason: 'unreadable',
      state: null,
      known: false,
      slots: null,
      totals: null,
      canPause: false,
      canSlots: false,
      blocker: 'BloomGauge can’t read the Sandbox right now. Try again soon.',
    }),
  );
  assert.match(html, /Not readable right now/);
  assert.doesNotMatch(html, /Jobs at a time/);
  assert.doesNotMatch(html, /when a slot is stuck/);
});

test('the phone: Pause or Resume only, and “Change this on the Mac.”', () => {
  const html = render(
    view({
      remote: true,
      canAuto: false,
      canSlots: false,
      canRepair: false,
      stuck: true,
    }),
  );
  assert.match(html, /Change this on the Mac\./);
  assert.match(html, /aria-label="Pause the Sandbox"/);
  assert.doesNotMatch(html, /Repair the Sandbox/);
  assert.doesNotMatch(html, /when a slot is stuck/);
  assert.doesNotMatch(html, /Jobs at a time</);
});

test('the confirm boxes say what will happen, and Cancel is there', () => {
  const pause = render(view(), ui({ asking: 'pause' }));
  assert.match(
    pause,
    /Running jobs finish\. No new jobs start until you resume\./,
  );
  assert.match(pause, /role="group" aria-label="Confirm: Pause the Sandbox\?"/);
  assert.match(pause, />Cancel</);
  const slots = render(view(), ui({ asking: 'slots', linux: 1, macos: 1 }));
  assert.match(
    slots,
    /Linux 1, macOS 1\. Darkbloom’s installer runs again and may update the Sandbox\./,
  );
  assert.match(
    render(view({ canRepair: true, stuck: true }), ui({ asking: 'repair' })),
    /Darkbloom’s installer runs again/,
  );
  assert.doesNotMatch(render(view()), /role="group" aria-label="Confirm/);
});

test('pay and disk show when there are any', () => {
  const html = render(
    view({
      pay: {
        weekMicroUsd: 2_500_000,
        rows: [{ at: NOW - 60, microUsd: 2_500_000, allMacs: true }],
      },
      cache: { usedBytes: 60e9, maxBytes: 100e9 },
    }),
  );
  assert.match(html, /\$2\.50 in the last 7 days/);
  assert.match(html, /Recent Sandbox pay/);
  assert.match(html, /all your Macs/);
  assert.match(html, /VM cache/);
  assert.match(html, /60 GB of 100 GB/);
  assert.doesNotMatch(render(view()), /Recent Sandbox pay/);
  assert.doesNotMatch(render(view()), /VM cache/);
});

test('Repair offered but not pressable shows its reason beside it', () => {
  const reason =
    'BloomGauge doesn’t know how many jobs this Sandbox runs at a time, so it sent nothing. Set the Sandbox up with Darkbloom again.';
  const html = render(
    view({
      state: 'stopped',
      slots: null,
      totals: null,
      canPause: false,
      canRepair: false,
      repairBlocker: reason,
    }),
  );
  assert.match(html, /aria-label="Repair the Sandbox"/);
  assert.match(
    html,
    /disabled=""[^>]*aria-label="Repair the Sandbox"|aria-label="Repair the Sandbox"[^>]*disabled=""/,
  );
  assert.ok(html.includes(reason));
  assert.ok(
    !render(view({ stuck: true, canRepair: true })).includes(
      'Set the Sandbox up',
    ),
  );
});

test('a stuck slot beside a running job says so in words that hold', () => {
  const html = render(
    view({
      state: 'running',
      stuck: true,
      jobsRunning: 1,
      canRepair: false,
      repairBlocker: 'A Sandbox job is running. Try again when it finishes.',
      slots: { linux: slot(3, 3), macos: slot(2, 0) },
    }),
  );
  assert.match(html, /more slots are taken than jobs are running/);
  assert.doesNotMatch(html, /no job is running/);
  assert.match(html, /Try again when it finishes\./);
});

test('an unknown state shows its words and no controls', () => {
  const html = render(
    view({
      state: 'hibernating',
      known: false,
      canPause: false,
      canSlots: false,
    }),
  );
  assert.match(html, /hibernating/);
  assert.doesNotMatch(
    html,
    /Pause the Sandbox|Jobs at a time|when a slot is stuck/,
  );
});

test('an add-on not set up or approved yet shows its words and no controls', () => {
  for (const state of [
    'not_installed',
    'waiting_for_approval',
    'waitlisted',
    'enrolling',
  ]) {
    const html = render(
      view({
        state,
        slots: null,
        totals: null,
        canPause: false,
        canSlots: false,
        blocker: 'Set it up with Darkbloom first.',
      }),
    );
    assert.match(html, /Set it up with Darkbloom first\./, state);
    assert.doesNotMatch(
      html,
      /Pause the Sandbox|Jobs at a time|when a slot is stuck/,
      state,
    );
  }
});

test('Change can be pressed only for a new choice the Sandbox takes now', () => {
  const change = (v, state) =>
    /<button[^>]*>Change<\/button>/.exec(
      render(v, ui({ slotsOpen: true, ...state })),
    )?.[0];
  assert.doesNotMatch(change(view(), { linux: 1, macos: 1 }), /disabled=""/);
  assert.match(change(view(), {}), /disabled=""/); // the counts already set
  assert.match(
    change(view({ canSlots: false }), { linux: 1, macos: 1 }),
    /disabled=""/,
  );
  assert.match(
    change(view({ result: working }), { linux: 1, macos: 1 }),
    /disabled=""/,
  );
});

test('the page has the card, and it is empty before a reading', () => {
  assert.match(
    fs.readFileSync(project + 'app/page.tsx', 'utf8'),
    /<SandboxCard active=\{visible\('this-mac'\) && tab === 'mac'\} \/>/,
  );
  assert.equal(
    renderToStaticMarkup(React.createElement(SandboxCard, { active: true })),
    '',
  );
});

test('while a command works every control waits, and the confirm box is named', () => {
  const html = render(
    view({
      state: 'paused',
      canResume: true,
      canSlots: true,
      result: working,
      stuck: true,
      canRepair: true,
    }),
  );
  for (const label of ['Resume the Sandbox', 'Repair the Sandbox'])
    assert.match(
      html,
      new RegExp(
        `disabled=""[^>]*aria-label="${label}"|aria-label="${label}"[^>]*disabled=""`,
      ),
      label,
    );
  assert.equal(html.match(/<fieldset[^>]*disabled=""/g)?.length, 2);
  assert.match(
    html,
    /role="switch"[^>]*disabled=""|disabled=""[^>]*role="switch"/,
  );
  const asking = render(
    view({ result: working }),
    ui({ asking: 'pause', sending: true }),
  );
  assert.match(asking, /aria-label="Confirm: Pause the Sandbox\?"/);
  assert.match(
    asking,
    /<button[^>]*disabled=""[^>]*>[^<]*(<svg.*?<\/svg>)?Pause</,
  );
});
