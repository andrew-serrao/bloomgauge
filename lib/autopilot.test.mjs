import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  DISABLE_CONFIRM,
  FINISH_LINE,
  JOIN_CONFIRM,
  JOIN_LINE,
  AUTOPILOT_SHADOW_NOTICE,
  CHOICE_TEXT,
  JOIN_WORKING,
  MANUAL_LINE,
  MANUAL_LINE_LATER,
  REFUSAL_LINE,
  RUNNING_LINE,
  V0915_LINE,
  autopilotCardShown,
  autopilotCompactShown,
  autopilotJoinShown,
  autopilotLines,
  autopilotRead,
  autopilotRefusal,
  disableRequest,
  eventAge,
  eventLine,
  joinElapsed,
  joinProblem,
  joinRequest,
  joinStep,
  joinWaiting,
  joiningCommand,
  keepRefusal,
  managerRefusal,
  manualLine,
  modelControlsRefusal,
  refusalKept,
  refusalPayload,
  phaseLine,
  readAutopilot,
  recentEvents,
  refusalLine,
  residentLine,
} from './autopilot.ts';
import { pulseRunStatus } from './pulse-run-status.ts';

const NOW = 1_790_900_000;
// GET /api/autopilot (native/autopilot_view.py AutopilotView.view).
const raw = (extra = {}) => ({
  at: NOW,
  enrolled: true,
  phase: 'shadow',
  owner: 'darkbloom',
  version: '0.9.16',
  cantTakeCommands: false,
  stale: false,
  models: 3,
  resident: [
    { model: 'gemma-4-26b-qat-4bit', residentSeconds: 4000, idleSeconds: 20 },
  ],
  operation: null,
  operationWords: null,
  events: [],
  command: null,
  canDisable: true,
  disableNote: null,
  served: true,
  remote: false,
  ...extra,
});
const view = (extra) => readAutopilot(raw(extra));
const noSetupCard = { card: null };

test('each phase has its own plain sentence', () => {
  assert.equal(
    phaseLine(view({ phase: 'shadow' })),
    'Darkbloom Autopilot trial (watching only): Darkbloom offers all 3 downloaded models and records what it would change. Nothing moves yet; your idle setting still applies. BloomGauge keeps your model loaded.',
  );
  assert.equal(
    phaseLine(view({ phase: 'waiting' })),
    'Enrolled in Darkbloom Autopilot; waiting for Darkbloom to start it.',
  );
  assert.equal(
    phaseLine(view({ phase: 'active' })),
    'Autopilot manages which of your 3 models are loaded.',
  );
  assert.equal(
    phaseLine(
      view({
        phase: 'transitioning',
        operation: {
          reason: 'demand',
          target: 'qwen3.5-27b-8bit',
          releasing: [],
        },
        operationWords: 'demand is up',
      }),
      (m) => (m === 'qwen3.5-27b-8bit' ? 'Qwen3.5 27B' : m),
    ),
    'Loading Qwen3.5 27B: demand is up.',
  );
  assert.equal(
    phaseLine(view({ phase: 'paused' })),
    'Paused: models stay as they are.',
  );
  // Without the backend's words, the contract's reason words.
  for (const [reason, words] of [
    ['bootstrap', 'first model for this Mac'],
    ['protected_floor', 'keeping enough Macs warm'],
    ['idle_surplus', 'no demand for an hour'],
  ])
    assert.equal(
      phaseLine(
        view({
          phase: 'transitioning',
          operation: { reason, target: 'gemma', releasing: [] },
        }),
      ),
      `Loading gemma: ${words}.`,
    );
});

test('the trial never says Autopilot picks the models; only active and transitioning do', () => {
  for (const phase of ['shadow', 'waiting', 'paused', 'recovering']) {
    const line = phaseLine(view({ phase }));
    assert.doesNotMatch(line, /Autopilot manages|Loading /, phase);
  }
  assert.match(phaseLine(view({ phase: 'active' })), /Autopilot manages/);
});

test('the card adds the manual-pick line by version, and no earnings-floor line', () => {
  const lines = autopilotLines(view({ phase: 'active' }));
  assert.deepEqual(lines, [
    'Autopilot manages which of your 3 models are loaded.',
    MANUAL_LINE_LATER,
  ]);
  // Darkbloom 0.9.18 replaced the announcement (base rewards need macOS 27; lib/macos27.ts).
  for (const phase of ['waiting', 'shadow', 'active', 'paused', 'unknown'])
    for (const line of autopilotLines(view({ phase })))
      assert.doesNotMatch(line, /earnings floor|rules to come/, phase);
  // 0.9.15 refuses `start --model` while enrolled: the exact line from the spec.
  assert.equal(
    MANUAL_LINE,
    'While you’re enrolled, Darkbloom doesn’t allow switching models by hand; BloomGauge’s Manager steps back.',
  );
  assert.equal(manualLine(view({ version: '0.9.15' })), MANUAL_LINE);
  // 0.9.16 accepts it but rewrites the enrolled set: never suggest picking while enrolled.
  assert.equal(manualLine(view({ version: '0.9.16' })), MANUAL_LINE_LATER);
  assert.match(MANUAL_LINE_LATER, /Turn off Autopilot first/);
  assert.match(REFUSAL_LINE, /Turn off Autopilot first/);
});

test('0.9.15 adds BK Guardian’s sentence', () => {
  const lines = autopilotLines(
    view({ phase: 'shadow', version: '0.9.15', cantTakeCommands: true }),
  );
  assert.equal(
    V0915_LINE,
    'Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes this and installs automatically.',
  );
  assert.equal(lines[1], V0915_LINE);
  assert.equal(lines[2], MANUAL_LINE);
});

test('no line tells the person to type a command', () => {
  const all = [
    ...[
      'off',
      'waiting',
      'shadow',
      'active',
      'transitioning',
      'recovering',
      'paused',
      'unknown',
    ].flatMap((phase) => autopilotLines(view({ phase }))),
    ...autopilotLines(view({ version: '0.9.15', cantTakeCommands: true })),
    DISABLE_CONFIRM,
    FINISH_LINE,
    REFUSAL_LINE,
    JOIN_LINE,
    JOIN_CONFIRM,
    JOIN_WORKING,
  ];
  for (const line of all)
    assert.doesNotMatch(line, /darkbloom [a-z]|Terminal|`/);
});

test('the confirmation and the finish line are the agreed words', () => {
  assert.equal(
    DISABLE_CONFIRM,
    'Turn off Darkbloom Autopilot? The Manager can choose models again.',
  );
  assert.equal(FINISH_LINE, 'Pick one model in Model controls to finish.');
  assert.deepEqual(disableRequest('id-1'), {
    action: 'disable',
    requestId: 'id-1',
  });
});

test('loaded models and recent changes in plain words', () => {
  assert.equal(residentLine(view()), 'Loaded now: gemma-4-26b-qat-4bit.');
  assert.equal(residentLine(view({ enrolled: false })), null);
  assert.equal(residentLine(view({ resident: [] })), null);
  const v = view({
    events: [
      {
        at: NOW - 30,
        kind: 'command',
        phase: 'transitioning',
        models: ['gemma'],
        reason: 'demand',
        target: 'qwen',
        result: 'failed',
        detail: null,
      },
      {
        at: NOW - 60,
        kind: 'command',
        phase: 'transitioning',
        models: [],
        reason: 'demand',
        target: 'qwen',
        result: 'started',
        detail: null,
      },
      {
        at: NOW - 90,
        kind: 'loaded',
        phase: 'shadow',
        models: ['gemma'],
        reason: null,
        target: null,
        result: null,
        detail: null,
      },
      {
        at: NOW - 95,
        kind: 'loaded',
        phase: 'shadow',
        models: ['gemma'],
        reason: null,
        target: null,
        result: null,
        detail: null,
      },
      {
        at: NOW - 120,
        kind: 'phase',
        phase: 'shadow',
        models: [],
        reason: null,
        target: null,
        result: 'off',
        detail: null,
      },
      {
        at: NOW - 200,
        kind: 'disable',
        phase: null,
        models: [],
        reason: null,
        target: null,
        result: 'done',
        detail: 'x',
      },
    ],
  });
  assert.deepEqual(
    recentEvents(v, 5).map((e) => e.line),
    [
      'Loading qwen: demand is up (didn’t finish)',
      'Loading qwen: demand is up',
      'Loaded: gemma',
      'Trial started (watching only)',
      'Turned off from BloomGauge',
    ],
  );
  // Darkbloom's error codes never show.
  for (const e of v.events)
    assert.doesNotMatch(eventLine(e), /_|residency_changed/);
  assert.equal(eventAge(NOW - 5, NOW), 'just now');
  assert.equal(eventAge(NOW - 20, NOW), '20s ago');
  assert.equal(eventAge(NOW - 600, NOW), '10 min ago');
  assert.equal(eventAge(NOW - 7200, NOW), '2 h ago');
  assert.equal(eventAge(NOW - 86400 * 3, NOW), '3 days ago');
});

test('the reading is checked', () => {
  assert.equal(readAutopilot(null), null);
  assert.equal(readAutopilot({ at: NOW }), null);
  const v = readAutopilot(
    raw({ phase: 'surprise', models: -2, resident: [{}, { model: 'a' }] }),
  );
  assert.equal(v.phase, null);
  assert.equal(v.models, 0);
  assert.deepEqual(v.resident, [
    { model: 'a', residentSeconds: null, idleSeconds: null },
  ]);
  assert.equal(
    readAutopilot(
      raw({ command: { id: 'x', action: 'disable', status: 'odd', at: NOW } }),
    ).command,
    null,
  );
});

test('hidden during a new install’s setup, until Darkbloom was approved and serving', () => {
  // (BK Onboarding) Getting ready on screen: no card, even for an enrolled Mac.
  assert.equal(autopilotCardShown(view(), { card: 'getting-ready' }), false);
  assert.equal(autopilotCardShown(view(), { card: 'consent' }), false);
  // Not yet approved and serving on this Mac.
  assert.equal(autopilotCardShown(view({ served: false }), noSetupCard), false);
  // Setup over: shown while enrolled.
  assert.equal(autopilotCardShown(view(), noSetupCard), true);
  assert.equal(autopilotCardShown(view(), { card: 'checklist' }), true);
  // Not enrolled: hidden, except for the result of the person's own Turn off.
  assert.equal(
    autopilotCardShown(view({ enrolled: false, phase: 'off' }), noSetupCard),
    false,
  );
  // The person's own Join shows its result in More › Settings, not on Now (Oct 7).
  assert.equal(
    autopilotCardShown(
      view({
        enrolled: false,
        phase: 'off',
        command: {
          id: 'j',
          action: 'enable',
          status: 'failed',
          detail:
            'Darkbloom couldn’t finish joining Autopilot. Try again later.',
          at: NOW,
          finishedAt: NOW,
        },
      }),
      noSetupCard,
    ),
    false,
  );
  assert.equal(
    autopilotCardShown(
      view({
        enrolled: false,
        phase: 'off',
        command: {
          id: 'r',
          action: 'disable',
          status: 'done',
          detail:
            'Autopilot is off. Pick one model in Model controls to finish.',
          at: NOW,
          finishedAt: NOW,
        },
      }),
      noSetupCard,
    ),
    true,
  );
  assert.equal(autopilotCardShown(null, noSetupCard), false);
});

test('S1a’s refusal codes become a banner with the choice', () => {
  assert.deepEqual(
    autopilotRefusal(409, {
      error: 'x',
      code: 'autopilot',
      phase: 'shadow',
      choices: ['disable', 'keep'],
    }),
    {
      code: 'autopilot',
      message: 'x',
      phase: 'shadow',
      choices: ['disable', 'keep'],
    },
  );
  assert.deepEqual(autopilotRefusal(409, { code: 'autopilot' }).choices, [
    'disable',
    'keep',
  ]);
  // An Autopilot command is running: no choice to offer, just wait.
  const running = autopilotRefusal(409, {
    code: 'autopilot',
    phase: 'transitioning',
    choices: [],
  });
  assert.deepEqual(running.choices, []);
  assert.equal(refusalLine(running), RUNNING_LINE);
  assert.deepEqual(
    autopilotRefusal(409, { error: 'y', code: 'darkbloom-0.9.15' }),
    {
      code: 'darkbloom-0.9.15',
      message: V0915_LINE,
    },
  );
  assert.equal(autopilotRefusal(409, { code: 'busy' }), null);
  assert.equal(autopilotRefusal(400, { code: 'autopilot' }), null);
  assert.equal(
    refusalLine({
      code: 'autopilot',
      message: '',
      phase: null,
      choices: ['disable', 'keep'],
    }),
    REFUSAL_LINE,
  );
  assert.equal(
    refusalLine({ code: 'darkbloom-0.9.15', message: '' }),
    V0915_LINE,
  );
});

test('the Pulse never suggests picking a model while enrolled', () => {
  const session = {
    id: 4,
    status: 'active',
    models: ['a', 'b', 'c'],
    startedAt: NOW - 600,
  };
  const report = (autopilot) => ({
    at: NOW,
    sessionId: 4,
    models: ['a', 'b', 'c'],
    managedBy: 'darkbloom',
    counting: true,
    detail: 'Counting.',
    automationSupported: false,
    ...(autopilot ? { autopilot } : {}),
  });
  const plain = pulseRunStatus({}, session, NOW, report());
  assert.equal(plain.progress, 'Managed by Darkbloom');
  assert.match(plain.reason, /pick one model in Model controls/);
  const trial = pulseRunStatus(
    {},
    session,
    NOW,
    report({ enrolled: true, phase: 'shadow' }),
  );
  assert.equal(trial.progress, 'Darkbloom Autopilot trial');
  assert.doesNotMatch(trial.reason, /pick one model in Model controls/);
  assert.match(trial.reason, /turn off Autopilot first/);
  assert.match(trial.reason, /nothing moves yet/);
  const active = pulseRunStatus(
    {},
    session,
    NOW,
    report({ enrolled: true, phase: 'active' }),
  );
  assert.equal(active.progress, 'Darkbloom Autopilot');
  assert.match(active.reason, /manages which of your models are loaded/);
  const odd = pulseRunStatus(
    {},
    session,
    NOW,
    report({ enrolled: true, phase: null }),
  );
  assert.match(odd.reason, /waiting for Darkbloom to start it/);
});

test('the card is mounted only where agreed, and hides itself when not enrolled', () => {
  const tab = readFileSync(
    new URL('../components/dashboard/optimizer-tab.tsx', import.meta.url),
    'utf8',
  );
  const pulse = readFileSync(
    new URL('../components/dashboard/earnings-pulse.tsx', import.meta.url),
    'utf8',
  );
  const card = readFileSync(
    new URL('../components/dashboard/autopilot-card.tsx', import.meta.url),
    'utf8',
  );
  const settings = readFileSync(
    new URL('../components/dashboard/settings-screen.tsx', import.meta.url),
    'utf8',
  );
  assert.equal(tab.match(/<AutopilotCard \/>/g)?.length, 1);
  assert.equal(pulse.match(/<AutopilotCard compact \/>/g)?.length, 1);
  assert.match(card, /autopilotCardShown\(view, setupCard\)/);
  // Join lived in a row of More › Settings (Andrew, Oct 7); redesign pass 2 (spec §8) cut it:
  // Autopilot lives on Control, the Autopilot choice in the Models card (below).
  assert.doesNotMatch(settings, /AutopilotSetting/);
  assert.match(card, /autopilotJoinShown\(view, setupCard\)/);
  // Beta 59 (Andrew, Oct 9): the offer on Control › Now lives in the Autopilot mode itself, with
  // one line on what BloomGauge still does there.
  assert.match(
    readFileSync(new URL('../components/dashboard/optimizer-control.tsx', import.meta.url), 'utf8'),
    /AUTOPILOT_MODE_LINE =\s+'BloomGauge still keeps Darkbloom running and tells you if the Mac goes offline\.'/,
  );
  assert.equal(tab.match(/<AutopilotSetting anchor="autopilot-offer" \/>/g), null);
  assert.equal(
    readFileSync(
      new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
      'utf8',
    ).match(
      /<AutopilotSetting anchor="autopilot-mode"(?: joinButton=\{false\})? \/>/g,
    )?.length,
    1,
  );
  assert.match(
    card,
    /<div id=\{anchor\} className="settings-row autopilot-setting">/,
  );
  // The Now card offers no Join and no "If you join" model list; only the Settings row joins.
  const now = card.slice(
    card.indexOf('export function AutopilotCard('),
    card.indexOf('export function AutopilotSetting('),
  );
  const row = card.slice(
    card.indexOf('export function AutopilotSetting('),
    card.indexOf('export function AutopilotModelsNotice('),
  );
  assert.doesNotMatch(now, /<Join |JOIN_LINE|Not joined/);
  assert.match(row, /<Join view=\{view!\} onView=\{setView\} \/>/);
  assert.match(row, /\{JOIN_LINE\}/);
  assert.doesNotMatch(
    row,
    /AutopilotAdvice|AutopilotEarnings|autopilot-events/,
  );
  // Only Join's own result on the row; a Turn off's stays on the Now card.
  assert.match(
    row,
    /\{view!\.command\?\.action === 'enable' && \(?\s*<CommandResult view=\{view!\} \/>/,
  );
  // 1.62 polish 18 (Andrew): an enrolled Mac's Control tab returns before Now
  // (optimizer-tab.tsx), so the Now card is only a Turn off's result. The enrolled body that
  // never showed (advice, earnings, recent changes) is gone, and so is its link to the screen
  // it is on.
  assert.match(
    now,
    /if \(!autopilotCardShown\(view, setupCard\) \|\| view\.enrolled\) return null;/,
  );
  assert.doesNotMatch(
    now,
    /AutopilotAdvice|AutopilotEarnings|autopilot-events|Recent Autopilot changes|<TurnOff/,
  );
  assert.doesNotMatch(card, /Model controls →|finishLink/);
  assert.equal(card.match(/<Join /g)?.length, 1);
  // The card sends only the two confirmed commands (and a Cancel of a join that has not started).
  assert.match(card, /request=\{disableRequest\}/);
  assert.match(card, /request=\{joinRequest\}/);
  // Its definition, Confirmed's call and joinAutopilot (Control › Now's Confirm, beta 59: the
  // same Join request).
  assert.equal(card.match(/postAutopilot\(/g)?.length, 4);
  assert.match(card, /return postAutopilot\(joinRequest\(requestId\)\);/);
  assert.doesNotMatch(card, /--force|--no-autopilot/);
});

test('the outdated earnings-floor line is gone everywhere (Darkbloom 0.9.18, Oct 7)', () => {
  for (const file of [
    'lib/autopilot.ts',
    'components/dashboard/autopilot-card.tsx',
    'components/dashboard/earnings-pulse.tsx',
    'components/dashboard/optimizer-tab.tsx',
    'components/dashboard/settings-screen.tsx',
    'components/dashboard/manual-model.tsx',
    'lib/manual-control.ts',
  ]) {
    const text = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8');
    assert.doesNotMatch(text, /FLOOR_LINE/, file);
    assert.doesNotMatch(
      text,
      /earnings floor for enrolled Macs on macOS 27|rules to come|enrollment floor|rules not out/,
      file,
    );
  }
});

// "Join Darkbloom Autopilot" (Andrew, Oct 1): GET /api/autopilot on a Mac that isn't enrolled.
const notEnrolled = (extra = {}) =>
  view({
    enrolled: false,
    phase: 'off',
    owner: null,
    models: 0,
    resident: [],
    canDisable: false,
    canJoin: true,
    joinNote: null,
    ...extra,
  });

test('Join is a quiet row in More › Settings: never a card on Now, never in the Pulse', () => {
  // Andrew, Oct 7: "the annoying 'join autopilot' banner that you cant get rid of".
  assert.equal(autopilotCardShown(notEnrolled(), noSetupCard), false);
  assert.equal(autopilotCompactShown(notEnrolled(), noSetupCard), false);
  assert.equal(autopilotJoinShown(notEnrolled(), noSetupCard), true);
  // The phone: no Join.
  assert.equal(
    autopilotJoinShown(notEnrolled({ remote: true }), noSetupCard),
    false,
  );
  // (BK Onboarding) never while Getting ready shows, nor before Darkbloom served here.
  assert.equal(
    autopilotJoinShown(notEnrolled(), { card: 'getting-ready' }),
    false,
  );
  assert.equal(autopilotJoinShown(notEnrolled(), { card: 'consent' }), false);
  assert.equal(
    autopilotJoinShown(notEnrolled({ served: false }), noSetupCard),
    false,
  );
  assert.equal(autopilotJoinShown(null, noSetupCard), false);
  // Private-only or an unknown version: the server offers nothing, so no row.
  assert.equal(
    autopilotJoinShown(notEnrolled({ canJoin: false }), noSetupCard),
    false,
  );
  // 0.9.15 and older: the row says why not yet, instead of the button; still no card.
  const old = notEnrolled({ canJoin: false, joinNote: V0915_LINE });
  assert.equal(autopilotJoinShown(old, noSetupCard), true);
  assert.equal(autopilotCardShown(old, noSetupCard), false);
  assert.equal(old.joinNote, V0915_LINE);
  assert.equal(
    readAutopilot(
      raw({
        enrolled: false,
        canJoin: false,
        joinNote:
          'Autopilot needs Darkbloom 0.9.16 or later; it updates automatically.',
      }),
    ).joinNote,
    'Autopilot needs Darkbloom 0.9.16 or later; it updates automatically.',
  );
  // The person's own Join: its result stays on the row while it runs and after, even
  // once enrolled (with the way to the card); no card for it on Now until enrolled.
  const joining = (status, extra = {}) =>
    notEnrolled({
      canJoin: false,
      command: {
        id: 'j',
        action: 'enable',
        status,
        detail: 'Joining… Darkbloom is checking your models',
        at: NOW,
        finishedAt: status === 'working' ? null : NOW,
      },
      ...extra,
    });
  assert.equal(autopilotJoinShown(joining('working'), noSetupCard), true);
  assert.equal(autopilotCardShown(joining('working'), noSetupCard), false);
  assert.equal(autopilotCompactShown(joining('working'), noSetupCard), false);
  const joined = joining('done', { enrolled: true, phase: 'shadow' });
  assert.equal(autopilotJoinShown(joined, noSetupCard), true);
  assert.equal(autopilotCardShown(joined, noSetupCard), true);
  // Enrolled Macs: the card on Now and the compact line, as before; no Settings row.
  assert.equal(autopilotJoinShown(view(), noSetupCard), false);
  assert.equal(autopilotCardShown(view(), noSetupCard), true);
  assert.equal(autopilotCompactShown(view(), noSetupCard), true);
  for (const phase of ['waiting', 'shadow', 'active', 'paused', 'unknown'])
    assert.equal(autopilotCardShown(view({ phase }), noSetupCard), true, phase);
});

test('the Join confirmation is plain: downloaded models only, no floor', () => {
  assert.match(JOIN_CONFIRM, /^Join Darkbloom Autopilot\? /);
  assert.match(
    JOIN_CONFIRM,
    /finish current work, restart, and check your downloaded models \(a few minutes\)\. /,
  );
  // Trimmed for beta 49 (BK Onboarding): the first sentence already says what happens.
  assert.doesNotMatch(JOIN_CONFIRM, /keeps serving/);
  assert.equal(JOIN_CONFIRM.split(/(?<=[.?])\s/).length, 4); // the question + 3 sentences
  assert.match(
    JOIN_CONFIRM,
    /only models already on this Mac; nothing is downloaded/,
  );
  assert.match(JOIN_CONFIRM, /you can turn Autopilot off here anytime\)\.$/);
  // Oct 7: Darkbloom 0.9.18 replaced the floor announcement.
  assert.doesNotMatch(JOIN_CONFIRM, /floor|macOS 27|rules to come/);
  // The one line (Settings row and Control › Now; beta 57: Darkbloom's floor, as its offer).
  // Beta 58 (Andrew, Oct 8 22:0x): one short line; the conditions are behind the ⓘ.
  assert.match(JOIN_LINE, /^With Autopilot, Darkbloom may load or unload your models\. Its offer: at least 110% .* until Nov 7\.$/);
  assert.ok(JOIN_LINE.split(' ').length <= 22);
  assert.doesNotMatch(`${JOIN_LINE} ${CHOICE_TEXT}`, /decides|chooses|for a month|about a month/);
  assert.doesNotMatch(JOIN_LINE, /only watches|BloomGauge/);
  for (const line of [JOIN_CONFIRM, JOIN_LINE])
    assert.doesNotMatch(line, /\$|\d+\.\d+ ?(%|USD)|guarantee|will earn/);
  assert.equal(JOIN_WORKING, 'Joining… Darkbloom is checking your models');
  assert.deepEqual(joinRequest('id-2'), {
    action: 'enable',
    requestId: 'id-2',
  });
  assert.equal(
    eventLine({
      at: NOW,
      kind: 'enable',
      phase: null,
      models: [],
      reason: null,
      target: null,
      result: 'done',
      detail: null,
    }),
    'Joined from BloomGauge',
  );
});

// S1a's payloads (autopilot.AutopilotOwns / DarkbloomCantTakeCommands .payload()), as the
// 409 body and inside the status the controls read.
const owns = {
  code: 'autopilot',
  phase: 'shadow',
  choices: ['disable', 'keep'],
  error:
    'Darkbloom Autopilot is on for this Mac. It moves no models yet (Darkbloom is still testing it), but while it’s on Darkbloom won’t accept model changes and BloomGauge sent none. To choose a model yourself, turn Autopilot off on the Autopilot card in Models, or keep it.',
};
const cant = {
  code: 'darkbloom-0.9.15',
  version: '0.9.15',
  error:
    'Darkbloom 0.9.15 can’t take commands from other apps. 0.9.16 fixes this and installs automatically.',
};

test('a pick while enrolled shows the banner before and after the click', () => {
  // GET /api/model-control: providerControl.autopilot (provider_control.autopilot_view).
  const control = (refusal) => ({
    at: NOW,
    providerControl: {
      status: 'running',
      autopilot: {
        enrolled: true,
        phase: 'shadow',
        owner: 'darkbloom',
        start: 'restart',
        refusal,
      },
    },
  });
  const before = modelControlsRefusal(control(owns));
  assert.deepEqual(before, {
    code: 'autopilot',
    message: owns.error,
    phase: 'shadow',
    choices: ['disable', 'keep'],
  });
  assert.equal(refusalLine(before), REFUSAL_LINE);
  // 0.9.15: the sentence, no choice.
  const old = modelControlsRefusal(control(cant));
  assert.deepEqual(old, { code: 'darkbloom-0.9.15', message: V0915_LINE });
  assert.equal(refusalLine(old), V0915_LINE);
  // Not enrolled, or an older BloomGauge status: no banner.
  assert.equal(modelControlsRefusal(control(null)), null);
  assert.equal(
    modelControlsRefusal({ providerControl: { status: 'running' } }),
    null,
  );
  assert.equal(modelControlsRefusal(null), null);
  // The 409 after a click carries the same payload.
  assert.deepEqual(autopilotRefusal(409, owns), before);
  assert.deepEqual(refusalPayload(cant), old);
});

test('the Manager card reads its own refusal, or an On blocker with the code', () => {
  assert.equal(
    managerRefusal({ autopilot: { enrolled: true, refusal: owns } })?.code,
    'autopilot',
  );
  const blocked = managerRefusal({
    autopilot: { enrolled: true, refusal: null },
    automatic: {
      canEnable: false,
      detail: cant.error,
      blocker: {
        code: 'darkbloom-0.9.15',
        action: 'upgrade',
        version: '0.9.15',
      },
    },
  });
  assert.deepEqual(blocked, { code: 'darkbloom-0.9.15', message: V0915_LINE });
  assert.equal(
    managerRefusal({ automatic: { blocker: { code: 'multi-model' } } }),
    null,
  );
});

test('Keep Autopilot hides that banner while the page stays open', () => {
  const r = refusalPayload({ ...owns, phase: 'paused' });
  assert.equal(refusalKept(r), false);
  keepRefusal(r);
  assert.equal(refusalKept(r), true);
  // A different situation (another phase, or 0.9.15) shows again.
  assert.equal(
    refusalKept(refusalPayload({ ...owns, phase: 'active' })),
    false,
  );
});

test('Model controls and the Manager card wire the banner to the status and the 409', () => {
  const manual = readFileSync(
    new URL('../components/dashboard/manual-model.tsx', import.meta.url),
    'utf8',
  );
  const control = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  for (const source of [manual, control]) {
    assert.match(source, /autopilotRefusal\(response\.status, value\)/);
    assert.match(source, /<AutopilotRefusalNotice/);
    assert.match(source, /keepRefusal\(banner\)/);
  }
  assert.match(manual, /modelControlsRefusal\(data\)/);
  assert.match(control, /managerRefusal\(state\)/);
});

// Oct 7 (BK Main, live 63aea71): More › Settings in a hidden page showed no Autopilot row,
// because the view was only read while the page was visible. The row reads once anyway.
test('the Settings row reads once in a hidden page; polling stays visible-only', () => {
  const at = (o) =>
    autopilotRead({
      active: true,
      visible: true,
      known: false,
      readHidden: false,
      ...o,
    });
  assert.equal(at({}), 'poll');
  assert.equal(at({ readHidden: true }), 'poll');
  assert.equal(at({ active: false }), null);
  assert.equal(at({ active: false, readHidden: true, visible: false }), null);
  // Hidden: the Now card and the Models tab wait; the Settings row reads once.
  assert.equal(at({ visible: false }), null);
  assert.equal(at({ visible: false, readHidden: true }), 'once');
  assert.equal(at({ visible: false, readHidden: true, known: true }), null);
  const card = readFileSync(
    new URL('../components/dashboard/autopilot-card.tsx', import.meta.url),
    'utf8',
  );
  const row = card.slice(
    card.indexOf('export function AutopilotSetting('),
    card.indexOf('export function AutopilotModelsNotice('),
  );
  assert.match(row, /useAutopilotView\(active, true\)/);
  // Every other reader keeps the visible-only polling.
  assert.equal(card.match(/useAutopilotView\(active, true\)/g)?.length, 1);
  assert.match(card, /if \(read !== 'once'\) return;/);
  assert.match(
    card,
    /if \(read !== 'poll'\) return;\s*return startChartPolling\(/,
  );
});

// Join's progress bar and results on Control › Now (Andrew, Oct 24).
const joinCommand = (extra = {}) => ({
  id: 'j1',
  action: 'enable',
  status: 'working',
  detail: 'Joining… Darkbloom is checking your models',
  at: NOW - 150,
  finishedAt: null,
  stage: 'checking',
  ...extra,
});

test('a running Join is read with its stage, an unknown stage as none', () => {
  assert.equal(
    view({ enrolled: false, command: joinCommand({ stage: 'draining' }) })
      .command.stage,
    'draining',
  );
  assert.equal(
    view({ enrolled: false, command: joinCommand({ stage: 'rebooting' }) })
      .command.stage,
    null,
  );
  // An older Mac sends no stage: the middle step, never a guess at the first or last.
  const old = joinCommand();
  delete old.stage;
  const read = view({ enrolled: false, command: old });
  assert.equal(read.command.stage, null);
  assert.equal(joinStep(read.command.stage), 1);
});

test('the lit step follows the stage, and the clock is the Mac’s own', () => {
  assert.equal(joinStep('waiting'), 0);
  assert.equal(joinStep('draining'), 0);
  assert.equal(joinStep('checking'), 1);
  assert.equal(joinStep('confirming'), 2);
  const c = joinCommand();
  assert.equal(joinElapsed(c, NOW - 100), 'just started'); // clock behind: never negative
  assert.equal(joinElapsed(c, c.at + 59), 'just started');
  assert.equal(joinElapsed(c, c.at + 150), '2 min');
  assert.equal(joinElapsed(c, c.at + 3 * 3600 + 120), '3 h 2 min');
});

test('only the person’s own Join shows the bar; only a Join that ended unenrolled shows a problem', () => {
  const running = view({ enrolled: false, command: joinCommand() });
  assert.equal(joiningCommand(running)?.id, 'j1');
  assert.equal(joinProblem(running), null);
  // Turn off never draws the Join bar.
  const off = view({
    command: joinCommand({ action: 'disable', status: 'working' }),
  });
  assert.equal(joiningCommand(off), null);
  for (const status of ['failed', 'unconfirmed']) {
    const v = view({
      enrolled: false,
      command: joinCommand({ status, finishedAt: NOW, stage: null }),
    });
    assert.equal(joiningCommand(v), null);
    assert.equal(joinProblem(v)?.status, status);
  }
  // Enrolled after all (a late confirmation): no problem card.
  assert.equal(
    joinProblem(
      view({ enrolled: true, command: joinCommand({ status: 'unconfirmed' }) }),
    ),
    null,
  );
  assert.equal(
    joinProblem(
      view({ enrolled: false, command: joinCommand({ status: 'done' }) }),
    ),
    null,
  );
  assert.equal(joiningCommand(null), null);
  assert.equal(joinProblem(null), null);
});

test('Control › Now draws the Join states and takes the Join reply at once', () => {
  const control = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  // The POST's reply is the view: no wait for the 15 s read to learn the Join runs.
  assert.match(control, /setAutopilotView\(await joinAutopilot\(requestId\)\)/);
  // The Confirm bar is replaced, not left behind, while Darkbloom works.
  assert.match(control, /joining \? \(\s*<JoinProgress/);
  // Manual and Manager wait while Darkbloom joins.
  assert.match(control, /disabled=\{!state \|\| confirmBusy \|\| !!joining\}/);
});

test('while draining, the bar says how many requests Darkbloom waits on', () => {
  const read = (extra) =>
    view({ enrolled: false, command: joinCommand(extra) }).command;
  assert.equal(joinWaiting(read({ stage: 'draining', remaining: 3 })), '3 requests running');
  assert.equal(joinWaiting(read({ stage: 'draining', remaining: 1 })), '1 request running');
  assert.equal(joinWaiting(read({ stage: 'draining', remaining: 0 })), '');
  assert.equal(joinWaiting(read({ stage: 'checking', remaining: 3 })), '');
  assert.equal(joinWaiting(read({ stage: 'draining', remaining: 'many' })), '');
  assert.equal(joinWaiting(read({ stage: 'draining' })), '');
});

test('while waiting to join, the bar says a request has to end first', () => {
  const read = (extra) =>
    view({ enrolled: false, command: joinCommand(extra) }).command;
  assert.equal(read({ stage: 'waiting', requestSeconds: 240 }).stage, 'waiting');
  assert.equal(
    joinWaiting(read({ stage: 'waiting', requestSeconds: 240 })),
    'Waiting for a request to end · 4 min',
  );
  assert.equal(
    joinWaiting(read({ stage: 'waiting', requestSeconds: 20 })),
    'Waiting for a request to end',
  );
  assert.equal(joinWaiting(read({ stage: 'waiting' })), 'Waiting for a request to end');
  assert.equal(
    view({ enrolled: false, command: joinCommand({ status: 'cancelled' }) }).command.status,
    'cancelled',
  );
});

// Andrew, Oct 29: picking Autopilot says it runs in shadow mode and changes nothing yet.
test('the shadow notice is short and says nothing moves yet', () => {
  assert.match(AUTOPILOT_SHADOW_NOTICE, /^Shadow mode: /);
  assert.match(AUTOPILOT_SHADOW_NOTICE, /makes no model changes yet/);
  assert.ok(AUTOPILOT_SHADOW_NOTICE.length <= 130);
  const control = readFileSync(
    new URL('../components/dashboard/optimizer-control.tsx', import.meta.url),
    'utf8',
  );
  assert.match(control, /\{AUTOPILOT_SHADOW_NOTICE\}/);
});
