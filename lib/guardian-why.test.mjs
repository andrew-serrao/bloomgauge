import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      [
        './stall-recovery',
        './manual-control',
        './serving-now',
        './model-slots',
        './glossary',
        './model-label',
        './macos27',
      ].includes(specifier)
        ? `${specifier}.ts`
        : specifier,
      context,
    );
  },
});
const lib = await import('./guardian-why.ts');
const {
  AUTOPILOT_MODEL,
  CAUSES,
  PRESSURE_UNREADABLE,
  TARGETS,
  actionButton,
  agoText,
  cellName,
  durationText,
  emptyFeed,
  feedFailed,
  feedUpdate,
  incidents,
  linkWords,
  lowerFirst,
  macClock,
  mainReason,
  peerWindowLabel,
  percentText,
  plain,
  pressureText,
  readGuardianFit,
  readGuardianHealth,
  readGuardianReport,
  readGuardianUpdates,
  tryConfirmation,
  verdictPressure,
} = lib;
const { manualConsequence, manualPickEffect } =
  await import('./manual-control.ts');

// Every view these tests build is kept, and the last test checks that none of it says
// Darkbloom's internal terms (Review C T2: a jargon guard over every fixture).
const built = [];
const kept =
  (name, build) =>
  (...args) => {
    const out = build(...args);
    built.push([name, out]);
    return out;
  };
const earningChain = kept('earningChain', lib.earningChain);
const overviewCallout = kept('overviewCallout', lib.overviewCallout);
const reliabilityCard = kept('reliabilityCard', lib.reliabilityCard);
const feedView = lib.feedView; // its `input` is the data itself, not words
const feedNotice = kept('feedNotice', lib.feedNotice);
const tryStep = kept('tryStep', lib.tryStep);

const T0 = 1_790_683_200; // Tue Sep 29 07:00 CDT
const MIN = 60;
const H = 3600;
const fmt = (now = T0) => ({
  now,
  clock: (at) => `@${Math.round((at - T0) / MIN)}m`,
  model: (id) => id.split('-')[0],
});
const MODEL = 'gemma-4-26b-qat-4bit';

/** A /api/guardian/health payload shaped like native/guardian_verdict.py's. */
function health(verdict = {}, over = {}) {
  return {
    at: T0,
    sli24h: 0.943,
    sli7d: 0.8712,
    verdict: {
      at: T0,
      code: 'earning',
      since: T0 - 2 * H,
      minutes: 120,
      reasons: [],
      detail: 'Paid jobs are arriving (the last at 06:58).',
      model: MODEL,
      confidence: 'high',
      providerOnline: true,
      onBattery: false,
      lastJobAt: T0 - 2 * MIN,
      lastBaseAt: T0 - 3 * MIN,
      missedEpochs: 0,
      link: null,
      linkDetail: null,
      demand: null,
      peers: null,
      ...verdict,
    },
    settlementOffsetSec: 148,
    settlement: { offsetSec: 148, nextAt: T0 + 148, lastBaseAt: T0 - 3 * MIN },
    darkRuns: [],
    causesMinutes: {},
    windows: {
      '24h': { sli: 0.943, wanted: 1300, dark: 74, causes: {} },
      '7d': { sli: 0.8712, wanted: 8800, dark: 1134, causes: {} },
    },
    ledger: { baseReward: true, accountShared: false, eligibility: 'base' },
    ...over,
  };
}

/** The same payload for a Mac sharing its account with other Macs (Review B2): base rows carry
 * no device, so the verdict judges this Mac by its own ready records (eligibility 'local'). The
 * account's base reward still arrives (lastBaseAt 3 min ago): another Mac's. */
const sharedHealth = (verdict = {}, over = {}) =>
  health(
    { reasons: ['account_shared'], lastBaseAt: T0 - 3 * MIN, ...verdict },
    {
      ledger: { baseReward: true, accountShared: true, eligibility: 'local' },
      ...over,
    },
  );

/** guardian_modes.py's own sentences (TEXT, EXPLAIN), as Guardian.view() sends them. */
const G1 = {
  explain:
    'When the Manager is off, BloomGauge restarts or reloads the model you chose if Darkbloom stops serving it. If a pair you picked can’t load, it goes back to the model that was serving before. It never picks any other model.',
  manager:
    'BloomGauge’s automatic control chooses the model and keeps it running.',
  manual: `Keeping your model ${'gemma-4-26b-qat-4bit'} running.`,
  /** As the screen shows it: the raw id read as the model's name (fmt.model). */
  manualShown: 'Keeping your model gemma running.',
  off: 'While the Manager is off, BloomGauge doesn’t restart or reload your model when Darkbloom stops serving it.',
  autopilot:
    'Darkbloom Autopilot is on for this Mac, so BloomGauge sends no model commands (Darkbloom won’t accept them). It only starts Darkbloom’s background service again if a relaunch fails.',
  stopped:
    'Darkbloom was stopped (darkbloom stop, Darkbloom’s Pause or Stop in BloomGauge). BloomGauge leaves it stopped until you start it.',
  stuck:
    'Darkbloom was stopped, but its drain timed out, so it is still running and isn’t accepting work. BloomGauge leaves it that way: use Stop Darkbloom in Model controls to try the stop again, or pick a model there to start it again.',
  unavailable:
    'Darkbloom’s availability schedule (Mon,Tue 22:00-08:00) has this Mac off until 10:00 PM. BloomGauge leaves it off.',
};
/** The report's `keepEarning` (guardian_report.keep_earning: G1's view in brief). */
const keepEarning = (over = {}) => ({
  enabled: true,
  scope: 'manual',
  owner: 'you',
  keepWarm: true,
  autopilot: false,
  detail: G1.manual,
  explain: G1.explain,
  attention: null,
  ...over,
});
/** The report's `keepLoaded` (guardian_report.keep_loaded: G2's view in brief). */
const keepLoaded = (over = {}) => ({
  enabled: false,
  state: 'off',
  recommended: true,
  idleMinutes: 60,
  detail:
    'Off. Darkbloom unloads the model after 1 h without requests, its default.',
  reason:
    'Darkbloom pays the base reward only while a model is loaded. Recommended if this Mac mostly earns. The model stays in memory while idle.',
  recommendation:
    'Darkbloom unloaded this Mac’s model 2 times in the last 7 days. Each time, the base reward stopped until a model was loaded again.',
  ...over,
});

/** A /api/guardian/report payload shaped like native/guardian_report.py's. */
function report(over = {}, provider = {}, mac = {}) {
  return {
    at: T0,
    facts: {
      provider: {
        running: true,
        seenAt: T0 - 1,
        startedAt: T0 - 3 * H,
        version: '0.9.11',
        connection: 'online',
        trustLevel: 'hardware',
        authorization: 'app_attest',
        authorizationReason: 'app_attest_verified',
        authorized: true,
        lifecycle: 'serving',
        modelSwitch: null,
        models: [MODEL],
        warm: [MODEL],
        loading: false,
        loadError: null,
        loadUsableGB: 30.2,
        freeForLoadGB: 12.5,
        busy: false,
        ...provider,
      },
      mac: {
        readingsAt: T0 - 1,
        awake: true,
        power: 'ac',
        thermal: 'Nominal',
        // Darkbloom's metric as the verdict reads it (vm_stat with its formula).
        memoryPressure: 0.62,
        memoryPressureSource: 'vm_stat',
        memoryTotalGB: 48,
        battery: null,
        ...mac,
      },
      scope: null,
      keepEarning: null,
      keepLoaded: null,
    },
    bloomgauge: {
      mode: 'demand',
      manager: true,
      status: 'watching',
      detail: 'Holding home model gemma-4-26b-qat-4bit.',
      nextSwitchAt: null,
      stall: { status: 'idle', at: T0, fresh: true },
      verdictProbeOnly: true, // stall_recovery.VERDICT_PROBE_ONLY (the Guardian soak)
      budget: null,
    },
    actions: [],
    restarts: {
      windows: {
        '24h': {
          bloomgauge: 1,
          darkbloom: 0,
          you: 1,
          mac: 0,
          unknown: 0,
          total: 2,
          switches: 1,
          repairs: 0,
        },
        '7d': {
          bloomgauge: 41,
          darkbloom: 2,
          you: 13,
          mac: 2,
          unknown: 5,
          total: 63,
          switches: 38,
          repairs: 3,
        },
      },
      recent: [],
    },
    peers: {
      cell: 'M5 Pro|48',
      now: { at: T0 - 60, online: 41, warm: 25, ready: 25, selfWarm: true },
      windows: {
        '24h': {
          hours: 24,
          spanHours: 24,
          minHours: 6,
          snapshots: 280,
          peerMacs: 40.2,
          peersWarm: 0.612,
          peersReady: 0.6,
          selfSnapshots: 270,
          selfCoverage: 0.964,
          selfWarm: 0.963,
          selfReady: 0.96,
        },
        '7d': {
          hours: 160, // readings in 160 of the week's hours: the week is covered
          spanHours: 168,
          minHours: 48,
          snapshots: 1900,
          peerMacs: 39.6,
          peersWarm: 0.64,
          peersReady: 0.63,
          selfSnapshots: 1700,
          selfCoverage: 0.895,
          selfWarm: 0.918,
          selfReady: 0.91,
        },
      },
    },
    work: {
      at: T0 - 60,
      model: MODEL,
      windows: 40,
      reqPerHour: 11.94,
      percentile: 0.383,
      peers: 41,
      peerMedianReqPerHour: 20.3,
      peerZeroShare: 0.12,
    },
    ...over,
  };
}

const chain = (h, r, now = T0, extra = {}) =>
  earningChain(
    {
      health: h && readGuardianHealth(h),
      report: r && readGuardianReport(r),
      updates: extra.updates ? readGuardianUpdates(extra.updates) : null,
      fit: extra.fit ? readGuardianFit(extra.fit) : null,
      healthGap: extra.healthGap ?? null,
      serving: extra.serving ?? null,
    },
    fmt(now),
  );

/** A /api/guardian/updates payload shaped like native/guardian_release_guard.py view(). */
const updates = (...warnings) => ({
  at: T0,
  ready: true,
  status: 'warn',
  warnings,
  changes: [],
});
const WARNINGS = {
  floor: {
    id: 'below-minimum',
    level: 'problem',
    title: 'Darkbloom is out of date',
    text: 'Darkbloom 0.9.4 is below the minimum version the network accepts (0.9.5): this Mac stays connected but gets no work and no base reward.',
    fix: 'Run `darkbloom update`.',
    quote: null,
    source: 'version-floor',
  },
  mdm: {
    id: 'mdm-phase-out',
    level: 'warn',
    title: 'macOS 27 needed before Darkbloom retires its MDM',
    text: 'Darkbloom is switching off its MDM verification. This Mac runs macOS 26.1 and serves through Darkbloom’s MDM verification; App Attest, which replaces it, needs macOS 27.',
    fix: 'Upgrade to macOS 27 when you can be at the Mac.',
  },
  filevault: {
    id: 'macos-restart-filevault',
    level: 'warn',
    title: 'A macOS update will restart this Mac',
    text: 'A macOS update (macOS 26.1.2) is set to install automatically. With FileVault on, this Mac will wait for your login after the restart and stop earning until then.',
    fix: 'Install it yourself while you’re at the Mac, and log in right after the restart.',
  },
  news: {
    id: 'update-available',
    level: 'info',
    title: 'A Darkbloom update is available',
    text: 'Darkbloom 0.9.12 is available.',
    fix: null,
  },
};

/** A /api/guardian/fit payload shaped like native/guardian_fit.py view() (VERSION 1). */
function fit(status = {}, recommendation = null, mac = {}) {
  return {
    version: 1,
    at: T0,
    mac: {
      cell: 'M5 Pro|48',
      memoryGB: 48,
      pressure: 0.58,
      peers: { at: T0 - 60, providers: 41, cold: 16 },
      ...mac,
    },
    status: {
      code: 'warm',
      cold: false,
      title: 'A model is loaded',
      detail: 'gemma-4-26b-qat-4bit is loaded.',
      model: MODEL,
      needGB: 24.7,
      budgetGB: 31,
      shortGB: null,
      freeGB: null,
      loadError: null,
      memoryUsers: null,
      fileCache: null,
      keepLoaded: null,
      ...status,
    },
    recommendation,
    models: [],
  };
}
const states = (view) =>
  Object.fromEntries(view.links.map((l) => [l.id, l.state]));
const link = (view, id) => view.links.find((l) => l.id === id);

test('the health reader keeps what fits and drops the rest', () => {
  const h = readGuardianHealth(
    health(
      { code: 'mystery', demand: 'junk', peers: { busy: 'yes' } },
      {
        sli24h: 1.4,
        darkRuns: [
          {
            start: T0 - H,
            end: T0 - H + 600,
            minutes: 10,
            asleep: false,
            ongoing: false,
            cause: 'bloomgauge',
            confidence: 'high',
            detail: 'A switch.',
          },
          { start: T0, end: T0 - 1 },
          'junk',
        ],
        causesMinutes: { sleep: 300, bloomgauge: -1, x: 'y' },
      },
    ),
  );
  assert.equal(h.verdict.code, 'unknown');
  assert.equal(h.sli24h, null);
  assert.equal(h.sli7d, 0.8712);
  assert.equal(h.verdict.demand, null);
  assert.equal(h.verdict.peers, null);
  assert.equal(h.darkRuns.length, 1);
  assert.deepEqual(h.causes7d, { sleep: 300 });
  assert.equal(h.nextCheckAt, T0 + 148);
  assert.equal(h.baseReward, true);
  assert.equal(h.accountShared, false);
  assert.equal(h.eligibility, 'base');
  // Several Macs on the account (the verdict's ledger), or a verdict that says so itself.
  const shared = readGuardianHealth(sharedHealth());
  assert.equal(shared.accountShared, true);
  assert.equal(shared.eligibility, 'local');
  assert.equal(
    readGuardianHealth(
      health({ reasons: ['account_shared', 'waiting'] }, { ledger: {} }),
    ).accountShared,
    true,
  );
  assert.equal(
    readGuardianHealth(health({}, { ledger: { eligibility: 'odd' } }))
      .eligibility,
    null,
  );
  assert.equal(readGuardianHealth({ at: T0 }), null);
  assert.equal(readGuardianHealth({ at: T0, verdict: { code: 1 } }), null);
  assert.equal(readGuardianHealth('nope'), null);
});

test('the report reader checks each part on its own', () => {
  const r = readGuardianReport(
    report({
      actions: [
        {
          at: T0 - 60,
          kind: 'stall-probe',
          who: 'bloomgauge',
          model: MODEL,
          detail: 'Test request sent.',
          ok: null,
          source: 'event',
        },
        { at: 'x', kind: 'y', detail: 'z' },
      ],
      peers: { cell: 7 },
      restarts: {
        windows: { '24h': { total: 'x' }, '7d': { total: 3, you: 2 } },
      },
    }),
  );
  assert.equal(r.provider.running, true);
  assert.equal(r.mac.memoryPressure, 0.62);
  assert.equal(r.mac.memoryPressureSource, 'vm_stat');
  assert.equal(r.actions.length, 1);
  assert.equal(r.actions[0].repeats, 1);
  assert.equal(r.peers, null);
  assert.equal(r.restarts['24h'], null);
  assert.equal(r.restarts['7d'].you, 2);
  assert.equal(r.restarts['7d'].bloomgauge, 0);
  assert.equal(r.bloomgauge.manager, true);
  assert.equal(r.keepEarning, null);
  assert.equal(readGuardianReport({ facts: {} }), null);
  const bare = readGuardianReport({ at: T0 });
  assert.equal(bare.provider, null);
  assert.equal(bare.mac, null);
  assert.deepEqual(bare.actions, []);
  // The final report: G1 and G2 in brief, G5's hints with their ids, pressure it can't read.
  const base = report(
    {},
    {},
    {
      memoryPressure: null,
      memoryPressureSource: null,
      battery: {
        source: 'ac',
        hints: [
          { id: 'lid', text: 'Closing the lid puts this Mac to sleep.' },
          'An older report sent the text alone.',
          { id: 'x' },
        ],
      },
    },
  );
  const full = readGuardianReport({
    ...base,
    facts: {
      ...base.facts,
      keepEarning: keepEarning({ scope: 'weird', attention: 7 }),
      keepLoaded: keepLoaded({ state: 'pending' }),
    },
    actions: [
      {
        at: T0 - 60,
        kind: 'user-stop',
        who: 'darkbloom',
        model: null,
        detail: G1.unavailable,
        ok: null,
        source: 'event',
      },
    ],
  });
  assert.deepEqual(full.keepEarning, {
    ...keepEarning(),
    autopilotPhase: null, // not enrolled (or an older report): none
    paused: null, // no pause on purpose (or an older report): none
    scope: null, // a scope this version doesn't know is none
    attention: null,
  });
  assert.equal(full.keepLoaded.state, 'pending');
  assert.equal(full.keepLoaded.recommendation, keepLoaded().recommendation);
  assert.deepEqual(full.mac.battery.hints, [
    { id: 'lid', text: 'Closing the lid puts this Mac to sleep.' },
    { id: null, text: 'An older report sent the text alone.' },
  ]);
  assert.equal(full.mac.memoryPressure, null);
  assert.equal(full.mac.memoryPressureSource, null);
  assert.equal(full.actions[0].who, 'darkbloom');
});

test('earning: every link holds, nothing to do', () => {
  const view = chain(health(), report());
  assert.equal(view.tone, 'good');
  assert.equal(view.headline, 'Serving');
  assert.ok(Object.values(states(view)).every((s) => s === 'ok'));
  assert.equal(view.action, null);
  assert.equal(link(view, 'model').value, 'gemma · memory pressure 0.62');
  assert.equal(link(view, 'verified').value, 'Hardware checked · App Attest');
  assert.equal(link(view, 'taking').value, 'Yes · not draining');
  assert.equal(
    link(view, 'connected').value,
    'Online · Darkbloom 0.9.11 · since @-180m',
  );
  assert.equal(link(view, 'wins').value, '12 req/h · Macs like yours 20');
  assert.equal(link(view, 'paid').value, 'Last paid job @-2m');
  assert.equal('checks' in view, false); // 58 copy cut: no check-times line
  assert.equal(
    view.links.map((l) => l.label).join(' → '),
    'Powered and awake → Connected to Darkbloom → Taking new work → Verified → Model loaded → Measured recently → Winning requests → Jobs paid',
  );
  // Serving through Darkbloom's MDM with authorization path "none": no "none" on a link that holds.
  const legacy = chain(
    health(),
    report(
      {},
      {
        authorization: 'none',
        authorizationReason: 'app_attest_qualification_required',
      },
    ),
  );
  assert.equal(link(legacy, 'verified').value, 'Hardware checked');
});

test('the Sep 29 lockout: base reward only while Macs like yours get work', () => {
  const view = chain(
    health({
      code: 'base_only',
      since: T0 - 47 * MIN,
      minutes: 47,
      reasons: ['no_paid_jobs', 'demand_held', 'peers_busy'],
      lastJobAt: T0 - 11 * H,
      demand: { present: true, held: true, load: 42, heldRatio: 0.9 },
      peers: {
        busy: true,
        peers: 41,
        peerReqPerHour: 14.2,
        quietSeconds: 2820,
      },
    }),
    report({
      bloomgauge: {
        mode: 'demand',
        detail: 'Still no work while network demand held.',
        stall: {
          status: 'stalled',
          trigger: 'peers',
          step: 'restart',
          model: MODEL,
          silenceSeconds: 2820,
          requiredSeconds: 1200,
          demandHeld: true,
          episodeStart: T0 - 47 * MIN,
          taken: ['probe'],
          at: T0,
          fresh: true,
        },
        budget: null,
      },
      actions: [
        {
          at: T0 - 36 * MIN,
          kind: 'stall-nudge',
          who: 'bloomgauge',
          model: MODEL,
          detail: 'Test request through Darkbloom was served.',
          ok: null,
          source: 'event',
        },
        {
          at: T0 - 37 * MIN,
          kind: 'stall-probe',
          who: 'bloomgauge',
          model: MODEL,
          detail: 'Work stopped abruptly while network demand held.',
          ok: null,
          source: 'event',
        },
      ],
    }),
  );
  assert.equal(view.tone, 'warn');
  assert.match(view.headline, /^Waiting for paid jobs( \d|$)/);
  assert.match(
    view.summary,
    /^Ready; no paid job for 47 min\.$/,
  );
  const s = states(view);
  assert.deepEqual(
    [s.power, s.connected, s.taking, s.verified, s.model],
    ['ok', 'ok', 'ok', 'ok', 'ok'],
  );
  assert.equal(s.measured, 'broken');
  assert.equal(s.wins, 'broken');
  assert.equal(s.paid, 'unknown');
  const measured = link(view, 'measured');
  assert.equal(measured.value, 'No request for 47 min');
  // 58 copy cut: one short line; the explanation behind the link's ⓘ.
  assert.equal(
    measured.note,
    'Darkbloom sends timed requests only to recently measured Macs.',
  );
  assert.equal(measured.more, lib.LOCKED_OUT_MORE);
  assert.equal('more' in link(view, 'model'), false);
  assert.equal(measured.did, 'Test request at @-37m (served).');
  assert.equal(measured.next, 'Restart on the same model if it stays idle.');
  assert.equal(
    link(view, 'wins').value,
    'None, while Macs like yours on gemma get 14 req/h',
  );
  assert.equal(link(view, 'paid').value, 'Last paid job @-660m (11 h ago)');
  assert.equal(view.action, null); // BloomGauge's fix, not the user's
  assert.equal(view.bloomgauge, 'Still no work while network demand held.');
  assert.deepEqual(
    view.recent.map((a) => a.text),
    [
      'Test request through Darkbloom was served.',
      'Work stopped abruptly while network demand held.',
    ],
  );
});

test('base reward only while demand fell: quiet, not broken', () => {
  const view = chain(
    health({
      code: 'base_only',
      minutes: 30,
      demand: { present: true, held: false },
      lastJobAt: T0 - H,
    }),
    report(),
  );
  assert.equal(link(view, 'measured').state, 'unknown');
  assert.equal(link(view, 'measured').note, null); // 58 copy cut
  assert.equal(link(view, 'wins').state, 'unknown');
});

test('no model loaded after an idle unload: open Keep my model loaded', () => {
  const h = health({
    code: 'not_eligible',
    since: T0 - 15 * MIN,
    missedEpochs: 3,
    link: 'model_not_loaded',
    linkDetail:
      'No model is loaded (an idle unload or a failed load); base rewards pause while unloaded.',
    lastJobAt: T0 - 2 * H,
  });
  const r = report({
    facts: {
      ...report().facts,
      provider: { ...report().facts.provider, warm: [] },
      // An older report's brief, without G2's own sentences.
      keepLoaded: {
        enabled: false,
        state: 'off',
        recommended: true,
        idleMinutes: 60,
      },
    },
    actions: [
      {
        at: T0 - 5 * MIN,
        kind: 'recovered',
        who: 'bloomgauge',
        model: MODEL,
        detail: 'Watchdog restored gemma after 40 min with no ready model.',
        ok: null,
        source: 'event',
      },
    ],
  });
  const view = chain(h, r);
  assert.equal(view.tone, 'bad');
  assert.equal(view.headline, 'Not earning · no model');
  assert.match(
    view.summary,
    /^No base reward since @-15m\. No model loaded: base reward paused\.$/,
  );
  const model = link(view, 'model');
  assert.equal(model.state, 'broken');
  assert.equal(model.value, 'No model loaded');
  // The restore and its notice are one action.
  const twice = chain(
    h,
    report({
      ...r,
      actions: [
        r.actions[0],
        { ...r.actions[0], kind: 'manager-notice', at: T0 - 5 * MIN + 1 },
      ],
    }),
  );
  assert.equal(twice.recent.length, 1);
  assert.equal(
    model.did,
    'Watchdog restored gemma after 40 min with no ready model (@-5m).',
  );
  // The card opens (Control → Now); the setting itself never changes from here.
  assert.deepEqual(view.action, {
    label: 'Turn on Keep my model loaded',
    detail: 'Idle unload after 60 min stops the base reward.',
    screen: 'now',
    target: 'keep-loaded',
  });
  assert.deepEqual(
    ['measured', 'wins'].map((id) => link(view, id).value),
    ['—', '—'],
  );
  // The final report: G2's own words (its recommendation) as the detail.
  const worded = chain(
    h,
    report({ ...r, facts: { ...r.facts, keepLoaded: keepLoaded() } }),
  );
  assert.deepEqual(worded.action, {
    label: 'Turn on Keep my model loaded',
    detail: keepLoaded().recommendation,
    screen: 'now',
    target: 'keep-loaded',
  });
  // Keep my model loaded already on: BloomGauge reloads, nothing for the user.
  const kept = report({
    facts: {
      ...r.facts,
      keepLoaded: { enabled: true, recommended: false, idleMinutes: 0 },
    },
  });
  assert.equal(chain(h, kept).action, null);
  // Saved, applied at the restart BloomGauge makes once: G2 says so, no action.
  const pending = chain(
    h,
    report({
      facts: {
        ...r.facts,
        keepLoaded: keepLoaded({
          enabled: true,
          state: 'pending',
          recommended: false,
          detail:
            'Saved. Darkbloom applies it after a restart: BloomGauge restarts it once, the next time the model sits unloaded, so no work is interrupted.',
        }),
      },
    }),
  );
  assert.equal(pending.action, null);
  assert.match(link(pending, 'model').next, /BloomGauge restarts it once/);
  // A change that went wrong: open the card to see it.
  const broken = chain(
    h,
    report({
      facts: {
        ...r.facts,
        keepLoaded: keepLoaded({
          enabled: true,
          state: 'error',
          detail:
            'Not saved in Darkbloom yet. Turn it off and on again to retry.',
        }),
      },
    }),
  );
  assert.deepEqual(broken.action, {
    label: 'Check Keep my model loaded',
    detail: 'Not saved in Darkbloom yet. Turn it off and on again to retry.',
    screen: 'now',
    target: 'keep-loaded',
  });
  // Without G2: the plain Darkbloom setting.
  const without = report({ facts: { ...r.facts, keepLoaded: null } });
  assert.equal(chain(h, without).action.label, 'Keep the model loaded');
});

test('a model that does not fit: pick one that fits', () => {
  const view = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({}, { warm: [], loadError: 'Needs 24.7 GB; 14.3 GB usable now' }),
  );
  assert.equal(link(view, 'model').value, 'No model loaded: it doesn’t fit');
  assert.equal(link(view, 'model').note, 'Needs 24.7 GB; 14.3 GB usable now');
  assert.deepEqual(view.action, {
    label: 'Pick a model that fits',
    detail: 'Not enough free memory for this model.',
    screen: 'now#controls',
  });
});

test('memory too full, and close to it', () => {
  const full = chain(
    health({ code: 'not_eligible', link: 'memory_pressure' }),
    report({}, {}, { memoryPressure: 0.83 }),
  );
  assert.equal(link(full, 'model').state, 'broken');
  assert.equal(
    link(full, 'model').value,
    'Memory pressure 0.83 (Darkbloom needs under 0.80)',
  );
  assert.equal(full.action.screen, 'processes');
  const close = chain(health(), report({}, {}, { memoryPressure: 0.77 }));
  assert.equal(link(close, 'model').state, 'warn');
  assert.equal(close.action, null);
  // One number: the one the verdict judged by (its sentence), not a newer reading beside it.
  const judged = chain(
    health({
      code: 'not_eligible',
      link: 'memory_pressure',
      linkDetail: 'Memory pressure is 0.83; Darkbloom needs below 0.80.',
    }),
    report({}, {}, { memoryPressure: 0.81 }),
  );
  assert.equal(
    link(judged, 'model').value,
    'Memory pressure 0.83 (Darkbloom needs under 0.80)',
  );
  assert.match(judged.summary, /Memory pressure 0\.83 \(needs under 0\.80\)/);
  // A verdict without its number, and a lower reading now: no number beside "too full".
  const unnumbered = chain(
    health({ code: 'not_eligible', link: 'memory_pressure' }),
    report({}, {}, { memoryPressure: 0.62 }),
  );
  assert.equal(
    link(unnumbered, 'model').value,
    'Memory pressure too high (Darkbloom needs under 0.80)',
  );
  // Darkbloom still pays (base reward or jobs) while memory is over now: at risk, not broken.
  const risk = chain(health(), report({}, {}, { memoryPressure: 0.8 }));
  assert.equal(link(risk, 'model').state, 'warn');
  assert.equal(
    link(risk, 'model').value,
    'Memory pressure 0.80 (Darkbloom needs under 0.80)',
  );
  assert.equal(risk.action.screen, 'processes');
  // Just under the limit never reads as 0.80.
  const under = chain(health(), report({}, {}, { memoryPressure: 0.7996 }));
  assert.equal(link(under, 'model').value, 'gemma · memory pressure 0.79');
  assert.equal(pressureText(0.7996), '0.79');
  assert.equal(pressureText(0.8), '0.80');
  assert.equal(verdictPressure(readGuardianHealth(health()).verdict), null);
});

test('memory pressure BloomGauge can’t read: said plainly, never guessed', () => {
  const view = chain(
    health(),
    report({}, {}, { memoryPressure: null, memoryPressureSource: null }),
  );
  const model = link(view, 'model');
  assert.equal(model.value, 'gemma · memory pressure unknown');
  assert.equal(model.note, PRESSURE_UNREADABLE);
  assert.equal(model.state, 'ok'); // Darkbloom pays jobs, so memory held at its checks
  // Without Darkbloom's verdict, nothing says memory held.
  const local = chain(
    null,
    report({}, {}, { memoryPressure: null, memoryPressureSource: null }),
  );
  assert.equal(link(local, 'model').state, 'unknown');
  assert.equal(local.headline, 'The local checks pass.');
  // G10's own vm_stat reading stands in when the report has none.
  const fitOnly = chain(
    health(),
    report({}, {}, { memoryPressure: null, memoryPressureSource: null }),
    T0,
    { fit: fit() },
  );
  assert.equal(link(fitOnly, 'model').value, 'gemma · memory pressure 0.58');
});

test('Darkbloom not running: the chain stops there', () => {
  const view = chain(
    health({
      code: 'offline',
      since: T0 - 12 * MIN,
      providerOnline: false,
      link: 'provider_offline',
      linkDetail: 'Darkbloom is not running.',
      detail:
        'Darkbloom is not running while the Mac is awake, and nobody stopped it.',
    }),
    report(
      {
        actions: [
          {
            at: T0 - 8 * MIN,
            kind: 'manager-notice',
            who: 'bloomgauge',
            model: null,
            detail:
              'Darkbloom was not running because its launch agent was not loaded (a relaunch failed). BloomGauge loaded it again.',
            ok: null,
            source: 'event',
          },
        ],
      },
      { running: false, connection: null, authorized: null, warm: [] },
    ),
  );
  assert.equal(view.headline, 'Not earning · not running');
  const s = states(view);
  assert.equal(s.connected, 'broken');
  assert.deepEqual(
    [s.taking, s.verified, s.model, s.measured, s.wins],
    Array(5).fill('unknown'),
  );
  assert.equal(
    link(view, 'connected').value,
    'Darkbloom isn’t running (since @-12m)',
  );
  assert.equal(
    link(view, 'connected').note,
    'Nobody stopped it.',
  );
  // An older row's "launch agent" reads as Darkbloom's background service (plain words).
  assert.match(
    link(view, 'connected').did,
    /background service was not loaded.*BloomGauge loaded it again \(@-8m\)\./,
  );
  assert.doesNotMatch(JSON.stringify(view), /launch agent/);
  // BK Main's wording since 6226484 (manager.py), and its 'recovered' row.
  const repaired = chain(
    health({ code: 'offline', since: T0 - 12 * MIN, link: 'provider_offline' }),
    report(
      {
        actions: [
          {
            at: T0 - 7 * MIN,
            kind: 'recovered',
            who: 'bloomgauge',
            model: null,
            detail: 'Darkbloom’s background service was started again.',
            ok: null,
            source: 'event',
          },
        ],
      },
      { running: false },
    ),
  );
  assert.equal(
    link(repaired, 'connected').did,
    'Darkbloom’s background service was started again (@-7m).',
  );
  // Without that notice the link quotes BloomGauge's status line, which then isn't repeated.
  const quiet = chain(
    health({ code: 'offline', link: 'provider_offline' }),
    report({}, { running: false }),
  );
  // The raw id in BloomGauge's status line reads as the model's name (Andrew, Oct 6).
  assert.equal(link(quiet, 'connected').did, 'Holding home model gemma.');
  assert.equal(quiet.bloomgauge, null);
});

test('paused by you: neutral, with Start as the one action', () => {
  const view = chain(
    health({
      code: 'paused',
      since: T0 - H,
      reasons: ['user_stopped'],
      detail: 'You stopped Darkbloom at 06:00; BloomGauge leaves it stopped.',
    }),
    report({}, { running: false }),
  );
  assert.equal(view.tone, 'neutral');
  assert.equal(view.headline, 'Stopped · by you');
  assert.equal(link(view, 'connected').state, 'paused');
  assert.equal(view.action.label, 'Start Darkbloom');
  assert.equal(view.action.screen, 'now#controls'); // Model controls always has Start (S2)
});

test('on battery: plug in comes first', () => {
  const view = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded', onBattery: true }),
    report({
      facts: {
        ...report().facts,
        provider: { ...report().facts.provider, warm: [] },
        mac: {
          ...report().facts.mac,
          power: 'battery',
          battery: {
            source: 'battery',
            percent: 42,
            runway: 'about 1 h 50 min',
            lid: 'open',
            lidSleeps: true,
            hints: [],
          },
        },
        keepLoaded: { enabled: false, recommended: true, idleMinutes: 60 },
      },
    }),
  );
  assert.equal(link(view, 'power').state, 'warn');
  assert.equal(
    link(view, 'power').value,
    'On battery · 42% · about 1 h 50 min left',
  );
  assert.equal(view.action.label, 'Plug in this Mac');
  const draining = chain(
    health(),
    report({}, {}, { battery: { source: 'draining', percent: 80, hints: [] } }),
  );
  assert.equal(
    link(draining, 'power').value,
    'Plugged in, battery draining · 80%',
  );
  assert.equal(draining.action.label, 'Use a stronger charger');
});

test('drained after a timed-out stop, and a new session being verified', () => {
  const drained = chain(
    health({ code: 'not_eligible', link: 'drained' }),
    report({}, { lifecycle: 'timedOut' }),
  );
  assert.equal(link(drained, 'taking').value, 'Drained: a stop timed out');
  assert.equal(link(drained, 'taking').state, 'broken');
  const young = chain(
    health({ code: 'unknown', reasons: ['waiting'] }),
    report(
      {},
      {
        startedAt: T0 - 6 * MIN,
        trustLevel: 'self_signed',
        authorization: 'none',
        authorized: false,
      },
    ),
  );
  assert.equal(link(young, 'verified').state, 'unknown');
  assert.equal(
    link(young, 'verified').value,
    'Being verified (started 6 min ago)',
  );
  assert.equal(young.headline, 'Checking…');
  const stuck = chain(
    health({
      code: 'not_eligible',
      link: 'trust',
      linkDetail: 'The coordinator has not authorized this Mac to serve.',
    }),
    report(
      {},
      {
        trustLevel: 'hardware',
        authorization: 'none',
        authorizationReason: 'app_attest_qualification_required',
        authorized: false,
      },
    ),
  );
  assert.equal(
    link(stuck, 'verified').value,
    'Not verified: hardware checked · not cleared to serve',
  );
  assert.equal(
    link(stuck, 'verified').note,
    'Not verified yet: no work or base reward.',
  );
  assert.equal(
    link(stuck, 'verified').says,
    'App Attest qualification required',
  );
  assert.equal(stuck.headline, 'Not earning · not verified');
});

test('restarts on hold: quarantine asks the user to check Darkbloom', () => {
  const view = chain(
    health({
      code: 'base_only',
      minutes: 90,
      demand: { present: true, held: true },
    }),
    report({
      bloomgauge: {
        detail: 'Holding.',
        stall: null,
        budget: {
          hour: 0,
          day: 3,
          limits: { hour: 3, day: 6 },
          retryAt: null,
          quarantine: {
            since: T0 - H,
            reason:
              'BloomGauge restarted Darkbloom 3 times in a row without any paid work within 30 minutes, so it stopped restarting it on its own.',
          },
        },
      },
    }),
  );
  assert.match(view.bloomgauge, /stopped restarting it on its own/);
  assert.equal(view.action.label, 'Check Darkbloom on the Mac');
  const waiting = chain(
    health({ code: 'base_only', minutes: 20 }),
    report({
      bloomgauge: {
        detail: 'Waiting.',
        stall: null,
        budget: {
          hour: 3,
          day: 3,
          limits: {},
          retryAt: T0 + 10 * MIN,
          quarantine: null,
        },
      },
    }),
  );
  assert.equal(waiting.bloomgauge, 'Waiting. Next restart allowed at @10m.');
});

test('without Darkbloom’s verdict: local checks only, said plainly', () => {
  const ok = chain(null, report());
  assert.equal(ok.verdict, false);
  assert.equal(ok.headline, 'The local checks pass.');
  assert.equal(ok.summary, 'Earnings unavailable right now.');
  assert.equal(
    chain(null, report(), T0, { healthGap: 'absent' }).summary,
    'Update BloomGauge to read earnings.',
  );
  assert.equal(link(ok, 'model').state, 'ok');
  assert.equal(link(ok, 'measured').value, 'Not measured');
  assert.equal(link(ok, 'wins').value, '12 req/h · Macs like yours 20');
  assert.equal(link(ok, 'wins').state, 'ok');
  const idle = chain(
    null,
    report({
      work: { ...report().work, reqPerHour: 0, peerMedianReqPerHour: 14.2 },
    }),
  );
  assert.equal(link(idle, 'wins').state, 'broken');
  assert.equal(
    idle.headline,
    'Likely not earning · 0 req/h · Macs like yours 14',
  );
  const down = chain(null, report({}, { running: false }));
  assert.equal(down.tone, 'bad');
  assert.equal(down.headline, 'Likely not earning · Darkbloom isn’t running');
  // Neither source: can't be read right now (never "this version can't run the check" unless
  // both are 404s: Review C S1).
  const nothing = chain(null, null);
  assert.equal(nothing.headline, 'Can’t check right now.');
  assert.equal(nothing.summary, 'Can’t reach BloomGauge; retrying.');
  const absent = chain(null, null, T0, { healthGap: 'absent' });
  assert.equal(absent.headline, 'Needs a newer BloomGauge.');
  assert.equal(absent.summary, 'Update BloomGauge to check.');
  // Without the report: the verdict alone still walks the chain.
  const verdictOnly = chain(
    health({
      code: 'base_only',
      minutes: 25,
      demand: { present: true, held: true },
    }),
    null,
  );
  assert.equal(link(verdictOnly, 'model').state, 'ok');
  assert.equal(link(verdictOnly, 'measured').state, 'broken');
});

test('unknown verdicts explain why there is no answer yet', () => {
  const cases = {
    // The menu bar's state lines (glossary, Andrew Oct 6; native/menubar_glance.py, beta 56).
    credits_stale: 'Not earning · Darkbloom side',
    switching: 'Switching',
    darkbloom_updating: 'Stopped · update',
    autopilot_changing: 'Switching · Autopilot',
    network_outage: 'Not earning · Darkbloom side',
    no_account: 'Connect your Darkbloom account.',
    no_base_reward: 'Paid jobs only',
    waiting: 'Checking…',
  };
  for (const [reason, headline] of Object.entries(cases))
    assert.equal(
      chain(health({ code: 'unknown', reasons: [reason] }), report()).headline,
      headline,
    );
  // 58 copy cut: under 24 GB, the short line and the why behind the verdict's ⓘ.
  const small = chain(health({ code: 'unknown', reasons: ['no_base_reward'] }), report());
  assert.equal(small.summary, 'Macs under 24 GB get no base reward.');
  assert.equal(small.more, lib.NO_BASE_MORE);
  assert.equal('more' in chain(health(), report()), false);
});

test('long requests (b53): a quiet spell within the model’s normal quiet is no problem', () => {
  const QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
  const spell = (normal, peers = null) =>
    health({
      code: 'base_only',
      model: QWEN,
      minutes: 36,
      since: T0 - 36 * MIN,
      lastJobAt: T0 - 37 * MIN,
      reasons: ['demand_held', 'no_paid_jobs'],
      demand: { present: true, held: true },
      peers,
      quiet: { normal, usualGapMin: 60, source: 'this Mac', warnMinutes: 60, p95Min: 94 },
    });
  const keep = report({
    facts: {
      ...report().facts,
      keepEarning: keepEarning({ scope: 'manager', owner: 'bloomgauge' }),
    },
  });
  // Andrew, Oct 3 15:37: no "Base reward only" warning on Overview; a calm line instead.
  const calm = overviewCallout(readGuardianHealth(spell(true)), fmt());
  assert.equal(calm.tone, 'neutral');
  assert.equal(calm.title, 'Waiting for paid jobs 36 min');
  assert.match(calm.detail, /^Usual for .*Qwen3\.8.*\.$/);
  assert.doesNotMatch(calm.detail, /\$/);
  assert.equal(
    overviewCallout(
      readGuardianHealth({
        ...spell(true),
        ledger: { baseReward: true, accountShared: true, eligibility: 'local' },
      }),
      fmt(),
    ),
    null,
  );
  assert.equal(
    overviewCallout(readGuardianHealth(spell(false)), fmt()).title,
    'Waiting for paid jobs 36 min',
  );
  assert.equal(readGuardianHealth(spell(true)).verdict.quiet.usualGapMin, 60);
  // A class drought (b53): Macs like this one get none on the model either.
  const dry = spell(false);
  dry.verdict = { ...dry.verdict, drought: { model: QWEN } };
  assert.match(
    overviewCallout(readGuardianHealth(dry), fmt()).detail,
    /^No paid jobs since .*; Macs like yours idle too\.$/,
  );
  assert.equal(readGuardianHealth(spell(false)).verdict.drought, false);
  assert.equal(lib.normalQuiet(readGuardianHealth(spell(true)).verdict), true);
  // Why not earning?: neutral, nothing broken, no Restart; how long its gaps usually run.
  const view = chain(spell(true), keep);
  assert.equal(view.tone, 'neutral');
  assert.match(view.headline, /^Waiting for paid jobs( \d|$)/);
  assert.match(view.summary, /^Ready\. Waiting for paid jobs 36 min is usual for EigenLabs\/Qwen3\.8.*\.$/);
  assert.equal(link(view, 'measured').note, null);
  const s = states(view);
  assert.notEqual(s.measured, 'broken');
  assert.notEqual(s.wins, 'broken');
  assert.notEqual(view.action?.kind, 'restart');
  // Past it, or with Macs like this one busy on the model: the warning as before.
  const late = chain(spell(false), keep);
  assert.match(late.headline, /^Waiting for paid jobs( \d|$)/);
  assert.equal(link(late, 'measured').state, 'broken');
  const busy = spell(true, { busy: true, peers: 6, peerReqPerHour: 300 });
  assert.equal(lib.normalQuiet(readGuardianHealth(busy).verdict), false);
  assert.match(chain(busy, keep).headline, /^Waiting for paid jobs( \d|$)/);
  // The Reliability card doesn't count it as a problem now.
  const card = reliabilityCard(readGuardianHealth(spell(true)), null, fmt());
  assert.notEqual(card.lastIncident?.value, 'Now');
});

test('the Overview callout shows only when not earning', () => {
  const callout = (verdict) =>
    overviewCallout(readGuardianHealth(health(verdict)), fmt());
  assert.equal(callout({}), null);
  assert.equal(callout({ code: 'unknown', reasons: ['waiting'] }), null);
  assert.equal(callout({ code: 'asleep' }), null);
  assert.equal(overviewCallout(null, fmt()), null);
  assert.deepEqual(
    callout({
      code: 'base_only',
      since: T0 - 47 * MIN,
      minutes: 47,
      peers: { busy: true, peers: 41, peerReqPerHour: 14 },
    }),
    {
      tone: 'warn',
      title: 'Waiting for paid jobs 47 min',
      detail: 'No paid jobs since @-47m, while Macs like yours get work.',
    },
  );
  assert.equal(
    callout({
      code: 'base_only',
      minutes: 20,
      since: null,
      demand: { present: true, held: true },
    }).detail,
    'No paid jobs, while gemma has demand.',
  );
  assert.deepEqual(
    callout({
      code: 'not_eligible',
      since: T0 - 15 * MIN,
      link: 'memory_pressure',
    }),
    {
      tone: 'bad',
      title: 'Not earning · memory full',
      detail: 'No base reward since @-15m.',
    },
  );
  assert.equal(
    callout({ code: 'offline', since: T0 - 5 * MIN }).detail,
    'Nobody stopped it; down since @-5m.',
  );
  assert.equal(callout({ code: 'paused', since: T0 - H }).tone, 'neutral');
});

test('Darkbloom 0.9.18: no base reward below macOS 27 (BK Guardian’s verdict.outside, lib/macos27)', () => {
  const words =
    'This Mac is on macOS 26.5. Darkbloom pays base rewards only on macOS 27 or later. Request pay continues.';
  const below = { code: 'base-macos27', macOS: '26.5', since: T0 - H, words };
  const quiet = {
    code: 'not_eligible',
    since: T0 - 20 * MIN,
    minutes: 20,
    lastJobAt: T0 - 40 * MIN,
    lastBaseAt: T0 - 3 * H,
    missedEpochs: 4,
    link: 'unknown',
    outside: below,
  };
  // The reader: Guardian's `code`, or `reason` as beta 54's outside lines name it; other
  // outside causes are not this.
  assert.deepEqual(readGuardianHealth(health({ outside: below })).verdict.baseOutside, {
    code: 'base-macos27',
    words,
    since: T0 - H,
    version: '26.5',
    major: 26,
  });
  assert.equal(
    readGuardianHealth(health({ outside: { reason: 'base-macos27' } })).verdict
      .baseOutside.code,
    'base-macos27',
  );
  for (const odd of [
    null,
    'base-macos27',
    { reason: 'openrouter', words: 'OpenRouter is sending fewer requests. Not your Mac.' },
    { code: 'base-macos28' },
  ])
    assert.equal(readGuardianHealth(health({ outside: odd })).verdict.baseOutside, null);

  // Switch off (the default): today's words, whatever Guardian says.
  const offView = chain(health({ outside: below }), report());
  assert.equal(offView.headline, 'Serving');
  assert.equal(
    earningChain({ health: readGuardianHealth(health(quiet)), report: readGuardianReport(report()) }, fmt()).headline,
    'Not earning · not counted',
  );
  assert.equal(
    overviewCallout(readGuardianHealth(health(quiet)), fmt()).title,
    'Not earning · not counted',
  );

  // Switch on: serving, with the reason; the sentence first, then the paid-job one.
  const on = (h, r = report()) =>
    earningChain(
      { health: readGuardianHealth(h), report: readGuardianReport(r) },
      fmt(),
      true,
    );
  const serving = on(health({ outside: below }));
  assert.equal(serving.headline, 'Serving · no base reward below macOS 27');
  assert.equal(serving.tone, 'warn');
  assert.ok(serving.summary.startsWith(words), serving.summary);
  // A quiet spell: Waiting for paid jobs with the reason, never "Not earning" (a restart can't fix it).
  const idle = on(health(quiet));
  assert.equal(idle.headline, 'Waiting for paid jobs · no base reward below macOS 27');
  assert.equal(idle.summary, words);
  // Guardian sent no words: BloomGauge's own, Darkbloom's rule and not BloomGauge.
  const plainWords = on(health({ ...quiet, outside: { code: 'base-macos27' } }));
  assert.equal(
    plainWords.summary,
    'Darkbloom now pays base rewards only on macOS 27 or later. Request pay continues. This is Darkbloom’s rule, not BloomGauge.',
  );
  // A real local break stays first: memory too full, a stop of yours, Darkbloom not running,
  // and a Mac below 27 that Darkbloom never verified (it gets no work, so no request pay).
  assert.equal(
    on(health({ ...quiet, link: 'memory_pressure' })).headline,
    'Not earning · memory full',
  );
  assert.equal(
    on(health({ ...quiet, link: 'trust' })).headline,
    'Not earning · not verified',
  );
  assert.equal(
    overviewCallout(readGuardianHealth(health({ ...quiet, link: 'trust' })), fmt(), null, true).tone,
    'bad',
  );
  assert.equal(
    on(health({ code: 'paused', reasons: ['user_stopped'], since: T0 - H, outside: below })).headline,
    'Stopped · by you',
  );
  assert.equal(
    on(health({ code: 'offline', since: T0 - H, outside: below })).headline,
    'Not earning · not running',
  );
  // A version of 27 or later contradicts the code: nothing changes.
  assert.equal(
    on(health({ ...quiet, outside: { code: 'base-macos27', macOS: '27.0' } })).headline,
    'Not earning · not counted',
  );
  // App Attest (macOS 27, the old device-management path): Guardian's own words, a short reason.
  const attestWords =
    'Darkbloom pays base rewards only to Macs approved with App Attest. Open Darkbloom setup in BloomGauge to finish it.';
  const attest = on(
    health({ ...quiet, link: 'trust', outside: { code: 'base-app-attest', macOS: '27.1', words: attestWords } }),
  );
  assert.equal(attest.headline, 'Waiting for paid jobs · no base reward');
  assert.equal(attest.summary, attestWords);

  // Overview's line: calm, the state word with the reason; nothing while paid work comes
  // (the weekly card says it then).
  const callout = (verdict) =>
    overviewCallout(readGuardianHealth(health(verdict)), fmt(), null, true);
  assert.deepEqual(callout(quiet), {
    tone: 'neutral',
    title: 'Waiting for paid jobs · no base reward below macOS 27',
    detail: words,
  });
  assert.equal(callout({ outside: below }), null);
  assert.equal(callout({ ...quiet, link: 'memory_pressure' }).title, 'Not earning · memory full');
  assert.equal(
    callout({ ...quiet, outside: { code: 'base-app-attest', words: attestWords } }).detail,
    attestWords,
  );
});

test('the Reliability card', () => {
  const runs = [
    {
      start: T0 - 20 * MIN,
      end: T0,
      minutes: 20,
      darkMinutes: 20,
      asleep: false,
      ongoing: true,
      cause: 'unknown',
      confidence: 'low',
      detail: '',
    },
    {
      start: T0 - 5 * H,
      end: T0 - 5 * H + 14 * MIN,
      minutes: 14,
      asleep: false,
      ongoing: false,
      cause: 'bloomgauge',
      confidence: 'high',
      detail: '',
    },
    {
      start: T0 - 9 * H,
      end: T0 - 7 * H,
      minutes: 120,
      asleep: true,
      ongoing: false,
      cause: 'sleep',
      confidence: 'high',
      detail: '',
    },
    {
      start: T0 - 30 * H,
      end: T0 - 29 * H,
      minutes: 60,
      asleep: false,
      ongoing: false,
      cause: 'user',
      confidence: 'high',
      detail: '',
    },
    {
      start: T0 - 40 * H,
      end: T0 - 40 * H + 6 * MIN,
      minutes: 6,
      asleep: false,
      ongoing: false,
      cause: 'idle-unload',
      confidence: 'medium',
      detail: '',
    },
    {
      start: T0 - 50 * H,
      end: T0 - 50 * H + 30 * MIN,
      minutes: 30,
      asleep: false,
      ongoing: false,
      cause: 'darkbloom-update',
      confidence: 'medium',
      detail: '',
    },
  ];
  const h = health(
    {},
    {
      darkRuns: runs,
      causesMinutes: {
        sleep: 305,
        bloomgauge: 120,
        'idle-unload': 58,
        weird: 5,
        unknown: 2,
      },
    },
  );
  const card = reliabilityCard(
    readGuardianHealth(h),
    readGuardianReport(report()),
    fmt(),
  );
  assert.equal(card.available, true);
  assert.equal(card.ready24h, '94%');
  assert.equal(card.ready7d, '87%');
  assert.equal(card.readyNote, null);
  assert.deepEqual(
    card.dark.map((d) => [d.key, d.label, d.minutes]),
    [
      ['sleep', 'Asleep', 305],
      ['bloomgauge', 'BloomGauge actions', 120],
      ['idle-unload', 'Idle unload', 58],
      ['unknown', 'Unknown', 7], // a cause this version doesn't know joins Unknown
    ],
  );
  assert.equal(card.darkTotal, 490);
  assert.equal(card.restarts.total, 63);
  assert.deepEqual(
    card.restarts.parts.map((p) => `${p.label} ${p.count}`),
    ['BloomGauge 41', 'Darkbloom 2', 'You 13', 'Mac restart 2', 'Unknown 5'],
  );
  assert.deepEqual(card.peers, {
    window: '7 d',
    self: '92%',
    peers: '64%',
    macs: 40,
    cell: 'M5 Pro 48 GB',
  });
  // Awake runs the user didn't cause: 14, 6 and 30 min ended (median 14); one still going.
  assert.deepEqual(card.recover, { minutes: 14, runs: 3 });
  assert.deepEqual(card.lastIncident, {
    ongoing: true,
    value: 'Now',
    detail: 'since @-20m',
  });
  const calm = reliabilityCard(
    readGuardianHealth(health({}, { darkRuns: runs.slice(1) })),
    null,
    fmt(),
  );
  assert.deepEqual(calm.lastIncident, {
    ongoing: false,
    value: '4 h ago', // ended 4 h 46 min ago
    detail: null,
  });
  assert.equal(calm.restarts, null);
  assert.equal(calm.peers, null);
  const stalled = reliabilityCard(
    readGuardianHealth(
      health(
        { code: 'base_only', since: T0 - 47 * MIN },
        { darkRuns: runs.slice(1) },
      ),
    ),
    null,
    fmt(),
  );
  assert.deepEqual(stalled.lastIncident, {
    ongoing: true,
    value: 'Now',
    detail: 'since @-47m',
  });
  const none = reliabilityCard(
    readGuardianHealth(health({}, { darkRuns: [] })),
    null,
    fmt(),
  );
  assert.deepEqual(none.lastIncident, {
    ongoing: false,
    value: 'None',
    detail: 'in 7 days',
  });
  assert.equal(none.recover, null);
});

test('the card without the verdict, and with thin peer data', () => {
  const card = reliabilityCard(
    null,
    readGuardianReport(
      report({
        peers: {
          cell: 'M4|24',
          now: { online: 27, warm: 1 },
          windows: { '24h': { peerMacs: 3, peersWarm: null } },
        },
      }),
    ),
    fmt(),
  );
  assert.equal(card.ready24h, '—');
  // Darkbloom's earnings failed to load (the default): not "needs a newer version" (S1).
  assert.equal(card.readyNote, 'Earnings unavailable right now.');
  // One live reading, labelled as such (S8).
  assert.deepEqual(card.peers, {
    window: 'right now',
    self: null,
    peers: '4%',
    macs: 27,
    cell: 'M4 24 GB',
  });
  // Only a 404 means this BloomGauge has no such check.
  assert.equal(
    reliabilityCard(null, readGuardianReport(report()), fmt(), 'absent')
      .readyNote,
    'Needs a newer BloomGauge.',
  );
  assert.equal(card.lastIncident, null);
  const small = reliabilityCard(
    readGuardianHealth(
      health({}, { sli24h: null, sli7d: null, ledger: { baseReward: false } }),
    ),
    null,
    fmt(),
  );
  assert.equal(small.readyNote, 'No base reward, so readiness isn’t measured.');
  // 58 copy cut: too little awake time says nothing (the numbers read '—').
  const young = reliabilityCard(
    readGuardianHealth(health({}, { sli24h: null, sli7d: null })),
    null,
    fmt(),
  );
  assert.equal(young.readyNote, null);
  assert.equal(young.ready24h, '—');
  assert.equal(small.lastIncident, null);
  assert.equal(reliabilityCard(null, null, fmt()).available, false);
});

test('day 1: no base reward yet says so, not two dashes and "None in 7 days"', () => {
  const day1 = reliabilityCard(
    readGuardianHealth(
      health(
        { lastBaseAt: null, lastJobAt: null },
        { sli24h: null, sli7d: null },
      ),
    ),
    null,
    fmt(),
  );
  assert.equal(day1.available, true);
  assert.equal([day1.ready24h, day1.ready7d].join(' '), '— —');
  assert.equal(
    day1.readyNote,
    'No readings yet. Ready appears after Darkbloom’s first base reward.',
  );
  assert.deepEqual(day1.lastIncident, {
    ongoing: false,
    value: 'None',
    detail: 'so far',
  });
  // Once a base reward row exists, too little awake time still says nothing (58 copy cut).
  const young = reliabilityCard(
    readGuardianHealth(health({}, { sli24h: null, sli7d: null })),
    null,
    fmt(),
  );
  assert.equal(young.readyNote, null);
  assert.equal(young.lastIncident.detail, 'in 7 days');
  // A ready share that exists is never replaced by the day-1 line.
  const rated = reliabilityCard(
    readGuardianHealth(health({ lastBaseAt: null })),
    null,
    fmt(),
  );
  assert.equal(rated.readyNote, null);
  assert.equal(rated.lastIncident.detail, 'in 7 days');
  // A shared account rates by this Mac's own records, so it is never told to wait for a
  // base reward; a Mac without base rewards keeps its own line.
  const shared = reliabilityCard(
    readGuardianHealth(
      health(
        { lastBaseAt: null },
        {
          sli24h: null,
          sli7d: null,
          ledger: {
            baseReward: true,
            accountShared: true,
            eligibility: 'local',
          },
        },
      ),
    ),
    null,
    fmt(),
  );
  assert.equal(shared.readyNote, null);
  const small = reliabilityCard(
    readGuardianHealth(
      health(
        { lastBaseAt: null },
        { sli24h: null, sli7d: null, ledger: { baseReward: false } },
      ),
    ),
    null,
    fmt(),
  );
  assert.equal(small.readyNote, 'No base reward, so readiness isn’t measured.');
  // The Overview callout stays silent on a new Mac, as S11 pins: the day-1 line lives here.
  assert.equal(
    overviewCallout(
      readGuardianHealth(
        health(
          { code: 'unknown', lastBaseAt: null, lastJobAt: null },
          { sli24h: null, sli7d: null },
        ),
      ),
      fmt(),
    ),
    null,
  );
});

test('incidents ignore sleep, your own stops and anything older than a week', () => {
  const run = (hoursAgo, minutes, over = {}) => ({
    start: T0 - hoursAgo * H,
    end: T0 - hoursAgo * H + minutes * MIN,
    minutes,
    asleep: false,
    ongoing: false,
    cause: 'unknown',
    confidence: 'low',
    detail: '',
    ...over,
  });
  const { recover, last } = incidents(
    [
      run(1, 10, { asleep: true, cause: 'sleep' }),
      run(2, 20, { cause: 'user' }),
      run(3, 8),
      run(4, 12),
      run(200, 60),
    ],
    T0,
  );
  assert.deepEqual(recover, { minutes: 10, runs: 2 });
  assert.equal(last.minutes, 8);
});

test('formatting', () => {
  assert.equal(percentText(0.943), '94%');
  assert.equal(percentText(0.9961), '99.6%');
  assert.equal(percentText(0.99), '99%');
  assert.equal(percentText(1), '100%');
  assert.equal(percentText(null), '—');
  assert.equal(durationText(0.4), 'under 1 min');
  assert.equal(durationText(47), '47 min');
  assert.equal(durationText(125), '2 h 5 min');
  assert.equal(durationText(120), '2 h');
  assert.equal(durationText(3 * 1440 + 250), '3 d 4 h');
  assert.equal(durationText(undefined), '—');
  assert.equal(agoText(T0 - 5, T0), 'just now');
  assert.equal(agoText(T0 - 30, T0), '30s ago');
  assert.equal(agoText(T0 - 12 * MIN, T0), '12 min ago');
  assert.equal(agoText(T0 - 5 * H - 59 * MIN, T0), '5 h ago');
  assert.equal(agoText(T0 - 80 * H, T0), '3 days ago');
  assert.equal(cellName('M5 Pro|48'), 'M5 Pro 48 GB');
  assert.equal(cellName('odd'), 'odd');
  assert.equal(lowerFirst('No model loaded'), 'no model loaded');
  assert.equal(
    lowerFirst('Darkbloom isn’t running'),
    'Darkbloom isn’t running',
  );
});

test('the screen’s styles use theme tokens that exist, never raw colours', () => {
  const palette = fs.readFileSync(
    new URL('../app/theme-palette.css', import.meta.url),
    'utf8',
  );
  for (const file of [
    '../components/dashboard/guardian-why.css',
    '../components/dashboard/guardian-why.tsx',
  ]) {
    const source = fs.readFileSync(new URL(file, import.meta.url), 'utf8');
    assert.doesNotMatch(source, /#[0-9a-fA-F]{3,8}\b(?![-\w])|rgba?\(/, file);
    const tokens = [...source.matchAll(/var\(--c-([0-9a-f]{6,8})\)/g)].map(
      (m) => m[1],
    );
    for (const token of tokens)
      assert.match(
        palette,
        new RegExp(`--c-${token}:`),
        `${file}: --c-${token} is not in the palette`,
      );
  }
});

test('release-guard warnings: once, on the link they threaten', () => {
  assert.equal(readGuardianUpdates({ warnings: [] }), null);
  assert.deepEqual(
    readGuardianUpdates(
      updates({ id: 'x', level: 'loud', title: 't', text: 'x' }, WARNINGS.news),
    ).warnings.map((w) => w.id),
    ['update-available'],
  );
  // A macOS restart pending with FileVault on puts "Powered and awake" at risk; the fix is the
  // screen's one action, so the link doesn't repeat it.
  const risk = chain(health(), report(), T0, {
    updates: updates(WARNINGS.filevault, WARNINGS.news),
  });
  const power = link(risk, 'power');
  assert.equal(power.state, 'warn');
  assert.equal(power.value, 'On power · awake');
  assert.deepEqual(power.warnings, [
    {
      level: 'warn',
      title: WARNINGS.filevault.title,
      text: WARNINGS.filevault.text,
      fix: null,
    },
  ]);
  assert.deepEqual(risk.action, {
    label: 'Install the macOS update yourself',
    detail: WARNINGS.filevault.fix,
    screen: null,
  });
  assert.equal(risk.links.flatMap((l) => l.warnings).length, 1); // update-available isn't shown
  // Below the version floor: Verified is broken and the fix is to update.
  const floor = chain(
    health({ code: 'not_eligible', link: 'unknown' }),
    report(),
    T0,
    { updates: updates(WARNINGS.floor) },
  );
  const verified = link(floor, 'verified');
  assert.equal(verified.state, 'broken');
  assert.equal(verified.value, 'Darkbloom is out of date');
  assert.equal(floor.action.label, 'Update Darkbloom');
  // Something broken now outranks an advisory: no model loaded beats the macOS 27 plan, and the
  // advisory keeps its own fix on the link.
  const both = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({
      facts: {
        ...report().facts,
        provider: { ...report().facts.provider, warm: [] },
        keepLoaded: { enabled: false, recommended: true, idleMinutes: 60 },
      },
    }),
    T0,
    { updates: updates(WARNINGS.mdm) },
  );
  assert.equal(both.action.label, 'Turn on Keep my model loaded');
  assert.equal(link(both, 'verified').state, 'warn');
  assert.equal(link(both, 'verified').warnings[0].fix, WARNINGS.mdm.fix);
  // No release guard (404): nothing added.
  assert.ok(
    chain(health(), report()).links.every((l) => l.warnings.length === 0),
  );
});

test('fit advice drives the model link and its one action', () => {
  assert.equal(readGuardianFit({ at: T0, status: { code: 'warm' } }), null);
  const warm = chain(health(), report(), T0, { fit: fit() });
  // One pressure (Review B4): the report's, which is the verdict's own reading (this used to
  // prefer G10's 0.58, a second vm_stat reading that ignores Darkbloom's own number).
  assert.equal(link(warm, 'model').value, 'gemma · memory pressure 0.62');
  assert.equal(link(warm, 'model').state, 'ok');
  // Loaded, but memory too full for the base reward: close the biggest app. The number is
  // the one the verdict judged by; G10's own sentence (with its own number) isn't shown.
  const pressure = chain(
    health({
      code: 'not_eligible',
      link: 'memory_pressure',
      linkDetail: 'Memory pressure is 0.86; Darkbloom needs below 0.80.',
    }),
    report(),
    T0,
    {
      fit: fit(
        {
          code: 'warm-pressure',
          title: 'Memory pressure is too high for the base reward',
          detail: 'gemma is loaded, but pressure is 0.86.',
          freeGB: 5.3,
          memoryUsers: [
            { name: 'Google Chrome', gb: 8.24 },
            { name: 'Xcode', gb: 3.1 },
          ],
        },
        {
          kind: 'keep',
          model: MODEL,
          title: 'Keep gemma',
          reasons: ['Fits.'],
          tryIt: null,
        },
        { pressure: 0.86 },
      ),
    },
  );
  assert.equal(link(pressure, 'model').state, 'broken');
  assert.equal(
    link(pressure, 'model').value,
    'Memory pressure 0.86 (Darkbloom needs under 0.80)',
  );
  assert.equal(link(pressure, 'model').note, null); // 58 copy cut: the value says it
  assert.deepEqual(pressure.action, {
    label: 'Close Google Chrome (8.2 GB)',
    detail: 'Free 5.3 GB, or pick a smaller model.',
    screen: 'processes',
  });
  // Too little memory for the advertised model, and a smaller one fits: try it from here.
  const cold = {
    code: 'needs-memory',
    cold: true,
    title: 'Other apps are using the memory qwen needs',
    detail: 'qwen3.6 needs 36 GB; 29 GB is free.',
    model: 'qwen3.6-35b-a3b',
    shortGB: 7.2,
    freeGB: 9.2,
    memoryUsers: [{ name: 'Google Chrome', gb: 8.2 }],
  };
  const tryIt = {
    model: MODEL,
    route: '/api/model-control',
    action: 'select',
    label: `Try ${MODEL}`,
  };
  const switchTo = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({}, { warm: [] }),
    T0,
    {
      fit: fit(cold, {
        kind: 'switch',
        model: MODEL,
        title: `Try ${MODEL}`,
        reasons: [
          'gemma fits with 6 GB to spare.',
          'Macs like yours earn $0.10/h on it.',
        ],
        tryIt,
      }),
    },
  );
  assert.equal(
    link(switchTo, 'model').value,
    'No room for qwen3.6: 7.2 GB short',
  );
  assert.equal(link(switchTo, 'model').note, 'qwen3.6 needs 36 GB; 29 GB is free.');
  assert.deepEqual(switchTo.action, {
    label: 'Try gemma for 1 h',
    detail: 'gemma fits with 6 GB to spare.',
    screen: null,
    run: { kind: 'switch', model: MODEL, trialHours: 1 },
  });
  // The same, when freeing memory is the recommendation.
  const free = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({}, { warm: [] }),
    T0,
    {
      fit: fit(cold, {
        kind: 'free-memory',
        model: 'qwen3.6-35b-a3b',
        title: 'Free memory for qwen',
        reasons: [],
        tryIt: null,
        freeGB: 9.2,
      }),
    },
  );
  assert.equal(free.action.label, 'Close Google Chrome (8.2 GB)');
  // Unloaded while idle: Keep my model loaded.
  const idle = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({}, { warm: [] }),
    T0,
    {
      fit: fit({
        code: 'idle-unloaded',
        cold: true,
        title: `Darkbloom unloaded ${MODEL} while idle`,
        detail:
          'It fits. Darkbloom unloads a model after 1 hour without requests.',
        keepLoaded: {
          available: true,
          enabled: false,
          state: 'off',
          policyMinutes: 60,
          action: { route: '/api/optimizer/control' },
        },
      }),
    },
  );
  assert.equal(link(idle, 'model').value, 'Unloaded while idle');
  // G10's keepLoaded 'action' (turning it on directly) is never used: the card opens.
  assert.deepEqual(idle.action, {
    label: 'Turn on Keep my model loaded',
    detail: 'Idle unload after 60 min stops the base reward.',
    screen: 'now',
    target: 'keep-loaded',
  });
  assert.doesNotMatch(JSON.stringify(idle), /optimizer\/control|"route"/);
  // Too big, nothing fits: pick a model.
  const big = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({}, { warm: [] }),
    T0,
    {
      fit: fit(
        {
          code: 'too-big',
          cold: true,
          title: 'x is too big',
          detail: 'It needs 60 GB.',
          model: 'qwen3.5-122b',
        },
        {
          kind: 'none',
          model: null,
          title: 'No downloaded model fits this Mac now',
          reasons: ['Every downloaded model needs more memory.'],
          tryIt: null,
        },
      ),
    },
  );
  assert.equal(link(big, 'model').value, 'qwen3.5 is too big for this Mac');
  assert.deepEqual(big.action, {
    label: 'Pick a model that fits',
    detail: 'Every downloaded model needs more memory.',
    screen: 'now#controls',
  });
  // gemma next to another model: advisory, "Serve gemma alone" (it may earn less).
  const mixed = chain(health(), report(), T0, {
    fit: fit(
      {
        code: 'gemma-mixed',
        title: 'Gemma may earn less next to another model',
        detail:
          'gemma is advertised next to gpt-oss. On Macs like this, gemma served next to another model has earned about half as much as when it’s served alone.',
      },
      {
        kind: 'switch',
        model: MODEL,
        title: `Serve ${MODEL} alone`,
        reasons: ['Alone it earned twice as much.'],
        tryIt,
      },
    ),
  });
  assert.equal(link(mixed, 'model').state, 'warn');
  assert.equal(mixed.action.label, 'Serve gemma alone');
  // Not running: links 2 and 3 say it; the fit doesn't repeat it.
  const off = chain(
    health({ code: 'offline' }),
    report({}, { running: false }),
    T0,
    {
      fit: fit({
        code: 'not-running',
        cold: true,
        title: 'Darkbloom isn’t running',
        detail: '',
      }),
    },
  );
  assert.equal(link(off, 'model').value, '—');
  // Unknown diagnosis: the report's facts decide, with its pressure (the verdict's reading).
  const unknown = chain(health(), report(), T0, {
    fit: fit({ code: 'unknown', cold: true }),
  });
  assert.equal(link(unknown, 'model').value, 'gemma · memory pressure 0.62');
  // Without the fit: the same reading.
  assert.equal(
    link(chain(health(), report()), 'model').value,
    'gemma · memory pressure 0.62',
  );
  // G10's warm-pressure (its own reading) while Darkbloom's metric is under 0.80 and the
  // verdict names nothing: the one number decides, and it isn't "too full".
  const disagree = chain(health(), report(), T0, {
    fit: fit(
      { code: 'warm-pressure', title: 'Memory pressure is too high' },
      null,
      {
        pressure: 0.81,
      },
    ),
  });
  assert.equal(link(disagree, 'model').value, 'gemma · memory pressure 0.62');
  // G10 reads daemon-state every few seconds: a model it sees loaded is loaded, even while the
  // report (30 s) doesn't show it yet.
  const fresher = chain(health(), report({}, { warm: [] }), T0, { fit: fit() });
  assert.equal(link(fresher, 'model').value, 'gemma · memory pressure 0.62');
  assert.equal(link(fresher, 'model').state, 'ok');
  // Fits but was never loaded: a restart loads it; BloomGauge's own when it keeps the model
  // running (Keep this Mac earning in Manual, or the Manager).
  const notLoaded = {
    code: 'not-loaded',
    cold: true,
    title: `${MODEL} fits but isn’t loaded`,
    detail:
      'Darkbloom hasn’t loaded it since it started. Restarting Darkbloom loads it.',
  };
  const restart = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({}, { warm: [] }),
    T0,
    { fit: fit(notLoaded) },
  );
  assert.equal(restart.action.label, 'Restart Darkbloom');
  const kept = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({
      facts: {
        ...report().facts,
        keepEarning: keepEarning(),
        provider: { ...report().facts.provider, warm: [] },
      },
    }),
    T0,
    { fit: fit(notLoaded) },
  );
  assert.equal(kept.action, null);
  assert.equal(link(kept, 'model').next, G1.manualShown);
  // Under Darkbloom Autopilot: no "Try" (G10 offers none), and the pick is Autopilot's.
  const pilot = chain(
    health({ code: 'not_eligible', link: 'model_not_loaded' }),
    report({}, { warm: [] }),
    T0,
    {
      fit: fit(
        {
          code: 'too-big',
          cold: true,
          title: 'x is too big',
          detail: 'It needs 60 GB.',
          model: 'qwen3.5-122b',
        },
        {
          kind: 'switch',
          model: MODEL,
          title: `Try ${MODEL}`,
          reasons: ['gemma fits.'],
          tryIt: null,
        },
        { autopilot: true },
      ),
    },
  );
  assert.deepEqual(pilot.action, {
    label: 'Choose a model that fits in Darkbloom Autopilot',
    detail: 'Pick it in Darkbloom Autopilot.',
    screen: null,
  });
});

test('Autopilot on in any phase (G1 alone says so): no "Try" another model', () => {
  // Darkbloom 0.9.16 no longer refuses `start --model` on an enrolled Mac (it rewrites the
  // enrolled models), so BloomGauge never offers the model controls' switch then.
  for (const autopilotPhase of ['shadow', 'waiting', 'active', 'paused']) {
    const r = chain(
      health({ code: 'not_eligible', link: 'model_not_loaded' }),
      report({
        facts: {
          ...report().facts,
          keepEarning: keepEarning({
            scope: 'autopilot',
            owner: 'autopilot',
            autopilot: true,
            autopilotPhase,
            keepWarm: false,
          }),
          provider: { ...report().facts.provider, warm: [] },
        },
      }),
      T0,
      {
        fit: fit(
          {
            code: 'too-big',
            cold: true,
            title: 'x is too big',
            detail: 'It needs 60 GB.',
            model: 'qwen3.5-122b',
          },
          {
            kind: 'switch',
            model: MODEL,
            title: `Try ${MODEL}`,
            reasons: ['gemma fits.'],
            tryIt: null,
          },
        ),
      },
    );
    assert.ok(!/^Try /.test(r.action?.label ?? ''), autopilotPhase);
    assert.equal(r.action?.label, 'Choose a model that fits in Darkbloom Autopilot', autopilotPhase);
  }
});

// ---- the final contracts (Wave 1 merged) --------------------------------------------------

/** A report whose Darkbloom isn't running, with G1's brief. */
const down = (keep = null) =>
  report({
    facts: {
      ...report().facts,
      provider: {
        ...report().facts.provider,
        running: false,
        connection: null,
        authorized: null,
        warm: [],
      },
      keepEarning: keep,
    },
  });

test('a shared account: another Mac’s base reward never speaks for this Mac', () => {
  // Not ready by this Mac's own checks (guardian_verdict.shared_verdict), while the account's
  // base reward arrived 3 minutes ago (another Mac's).
  const detail =
    'No model is loaded (an idle unload or a failed load); base rewards pause while unloaded. This Mac has not been ready since 06:45. Other Macs on this account earn the base reward too, so BloomGauge judges this Mac by its own checks.';
  const h = sharedHealth({
    code: 'not_eligible',
    since: T0 - 15 * MIN,
    reasons: ['account_shared', 'not_ready'],
    detail,
    link: 'model_not_loaded',
    linkDetail:
      'No model is loaded (an idle unload or a failed load); base rewards pause while unloaded.',
    lastJobAt: T0 - 2 * H,
  });
  const view = chain(h, report({}, { warm: [] }));
  assert.equal(view.headline, 'Not earning · no model');
  // Judged by its own checks, in the screen's words (the verdict's sentence has the internals).
  assert.equal(
    view.summary,
    'No model loaded: base reward paused. Not ready since @-15m by this Mac’s checks.',
  );
  assert.doesNotMatch(
    JSON.stringify(view),
    /paid no base reward|counts this Mac|base reward at|Darkbloom checks/,
  );
  assert.deepEqual(overviewCallout(readGuardianHealth(h), fmt()), {
    tone: 'bad',
    title: 'Not earning · no model',
    detail:
      'Not ready since @-15m.',
  });
  // Can't tell: no paid job, and the account's base reward says nothing about this Mac.
  const quietDetail =
    'No paid job has arrived for 40 min. Other Macs on this account earn the base reward too, so BloomGauge can’t tell whether Darkbloom counts this Mac eligible; its own checks say: Memory pressure is 0.83; Darkbloom needs below 0.80.';
  const quiet = chain(
    sharedHealth({
      code: 'unknown',
      since: T0 - 40 * MIN,
      minutes: 40,
      reasons: ['account_shared', 'no_paid_jobs'],
      detail: quietDetail,
      lastJobAt: T0 - 40 * MIN,
    }),
    report(),
  );
  assert.match(quiet.headline, /^Waiting for paid jobs( \d|$)/);
  assert.equal(
    quiet.summary,
    'No paid job for 40 min. Memory pressure 0.83 (needs under 0.80).',
  );
  assert.equal(quiet.tone, 'neutral');
  // One pressure number: the one in the verdict's words, not the report's 0.62 beside it.
  assert.equal(
    link(quiet, 'model').value,
    'Memory pressure 0.83 (Darkbloom needs under 0.80)',
  );
  const cantTell = sharedHealth({
    code: 'unknown',
    reasons: ['account_shared', 'no_paid_jobs'],
  });
  assert.equal(overviewCallout(readGuardianHealth(cantTell), fmt()), null);
  // Without the report, nothing on links 3-5 is claimed from the account's base reward.
  const waiting = { code: 'unknown', reasons: ['account_shared', 'waiting'] };
  const alone = chain(
    sharedHealth({
      ...waiting,
      detail: 'Too early to judge: waiting for a paid job.',
    }),
    null,
  );
  assert.deepEqual(
    ['taking', 'verified', 'model'].map((id) => link(alone, id).value),
    ['Not measured', 'Not measured', 'Not measured'],
  );
  assert.equal(alone.summary, 'Too early to tell.');
  // One Mac on the account: the same base reward does say these links held.
  const single = chain(health({ code: 'unknown', reasons: ['waiting'] }), null);
  assert.deepEqual(
    ['taking', 'verified', 'model'].map((id) => link(single, id).value),
    ['Yes', 'Yes', 'gemma · memory pressure unknown'],
  );
  // The Reliability card: ready means this Mac's own checks, and it is measurable.
  const card = reliabilityCard(readGuardianHealth(sharedHealth()), null, fmt());
  assert.match(
    card.readyMeaning,
    /Other Macs on this account earn the base reward too/,
  );
  // 58 copy cut: one short line on the card, the full meaning behind its ⓘ. Pass 3: the line
  // is the same on every account; how it is measured is the ⓘ's.
  assert.equal(
    card.readyLine,
    'Ready = share of awake time this Mac could take paid work.',
  );
  assert.equal(card.readyNote, null);
  const small = reliabilityCard(
    readGuardianHealth(
      sharedHealth(
        {},
        {
          ledger: {
            baseReward: false,
            accountShared: true,
            eligibility: 'local',
          },
        },
      ),
    ),
    null,
    fmt(),
  );
  assert.equal(small.readyNote, null);
  assert.equal(small.ready24h, '94%');
  const own = reliabilityCard(readGuardianHealth(health()), null, fmt());
  assert.match(own.readyMeaning, /^Ready means Darkbloom paid the base reward or jobs/);
  assert.equal(own.readyLine, card.readyLine);
});

test('pass 3: the week’s not-ready time is one line, never a bar of the causes’ mix', () => {
  const card = (causes) =>
    reliabilityCard(
      readGuardianHealth(health({}, { causesMinutes: causes })),
      null,
      fmt(),
    );
  assert.equal(
    card({ 'darkbloom-update': 9 }).darkLine,
    'Not ready 9 min in 7 days · Darkbloom update',
  );
  assert.equal(
    card({ sleep: 305, 'darkbloom-update': 9 }).darkLine,
    'Not ready 5 h 14 min in 7 days · Asleep 5 h 5 min, Darkbloom update 9 min',
  );
  assert.equal(card({}).darkLine, null);
  const why = fs.readFileSync(
    new URL('../components/dashboard/guardian-why.tsx', import.meta.url),
    'utf8',
  );
  assert.match(
    why,
    /<p className="guardian-dark-line">\{card\.darkLine\}<\/p>/,
  );
  assert.doesNotMatch(
    why,
    /guardian-dark-bar|guardian-legend|Not ready, last 7 d/,
  );
});

test('pass 3: a quiet spell with no fix says Your move: Test my Mac', () => {
  const quietSpell = health({
    code: 'base_only',
    minutes: 150,
    lastJobAt: T0 - 3 * H,
  });
  const quiet = chain(quietSpell, null);
  assert.equal(quiet.quiet, true);
  assert.equal(quiet.action, null);
  assert.equal(
    lib.yourMove(quiet),
    'Quiet spells happen. If it lasts, run Test my Mac.',
  );
  // No paid jobs on a shared account: quiet too.
  const shared = chain(
    sharedHealth({
      code: 'unknown',
      reasons: ['account_shared', 'no_paid_jobs'],
    }),
    null,
  );
  assert.equal(shared.quiet, true);
  // A fix of its own: the action box says it, no second line.
  assert.equal(
    lib.yourMove({
      ...quiet,
      action: { label: 'x', detail: '', screen: null },
    }),
    null,
  );
  // Earning, stopped or broken: no quiet move.
  assert.equal(chain(health(), null).quiet, false);
  assert.equal(lib.yourMove(chain(health(), null)), null);
  assert.equal(chain(health({ code: 'offline' }), null).quiet, false);
  assert.equal(chain(health({ code: 'paused' }), null).quiet, false);
});

test('pass 3: before Darkbloom is set up, the home’s answer and neutral steps, never a fault', () => {
  const read = chain(
    health({ code: 'offline', providerOnline: false, reasons: [] }),
    report({}, { running: false, connection: null }),
  );
  // The chain as read says "Not earning" with a broken link and "Nobody stopped it."
  assert.ok(read.links.some((l) => l.state === 'broken'));
  const view = lib.notSetUpChain(read);
  assert.equal(view.headline, 'Darkbloom isn’t set up yet');
  assert.equal(view.tone, 'neutral');
  assert.equal(view.summary, '');
  assert.equal(view.action, null);
  assert.equal(view.bloomgauge, null);
  assert.equal(lib.yourMove(view), null);
  for (const l of view.links) {
    assert.ok(['ok', 'todo'].includes(l.state), l.id);
    if (l.state === 'todo') {
      assert.equal(l.value, 'Not yet');
      assert.deepEqual(
        [l.note, l.did, l.next, l.says, l.warnings],
        [null, null, null, null, []],
      );
    }
  }
  assert.doesNotMatch(JSON.stringify(view), /Nobody stopped it/);
  // A link that holds stays as read.
  for (const l of read.links.filter((x) => x.state === 'ok'))
    assert.deepEqual(link(view, l.id), l);
  // The screen: the setup steps link under the verdict, no sign-in, Test my Mac or Reliability.
  const why = fs.readFileSync(
    new URL('../components/dashboard/guardian-why.tsx', import.meta.url),
    'utf8',
  );
  assert.match(why, /const chain = settingUp \? notSetUpChain\(read\) : read;/);
  assert.match(why, /\{settingUp && <SetupStepsLink \/>\}/);
  assert.match(
    why,
    /\{!settingUp && <ReliabilityCard view=\{view\} details=\{false\} \/>\}/,
  );
  assert.match(
    fs.readFileSync(new URL('../app/page.tsx', import.meta.url), 'utf8'),
    /<GuardianWhy[^>]*settingUp=\{settingUp\}/,
  );
});

test('paused vs offline: deliberate quiet reads as deliberate, a fault as a fault', () => {
  const scoped = (detail) =>
    keepEarning({ scope: 'stopped', owner: null, keepWarm: false, detail });
  // Darkbloom's own availability schedule (G1's scope 'stopped'): it starts again by itself.
  const schedule = chain(
    health({
      code: 'paused',
      since: T0 - H,
      reasons: ['guardian_scope_stopped'],
      detail: 'Darkbloom is set to stay stopped; BloomGauge leaves it stopped.',
      providerOnline: false,
    }),
    down(scoped(G1.unavailable)),
  );
  assert.equal(schedule.tone, 'neutral');
  assert.equal(schedule.headline, 'Stopped');
  assert.equal(schedule.summary, G1.unavailable);
  assert.equal(link(schedule, 'connected').state, 'paused');
  assert.equal(
    link(schedule, 'connected').value,
    'Off: Darkbloom’s availability schedule',
  );
  assert.equal(schedule.action, null);
  assert.ok(schedule.links.every((l) => l.state !== 'broken'));
  // Your stop: how to start again is the one action.
  const yours = chain(
    health({
      code: 'paused',
      since: T0 - H,
      reasons: ['user_stopped'],
      detail: 'You stopped Darkbloom at 06:00; BloomGauge leaves it stopped.',
      providerOnline: false,
    }),
    down(scoped(G1.stopped)),
  );
  assert.equal(yours.headline, 'Stopped · by you');
  assert.equal(yours.summary, G1.stopped);
  assert.equal(link(yours, 'connected').value, 'Stopped by you at @-60m');
  // Model controls always has Start; Control → Now shows it only with automatic
  // control off (Review C S2).
  assert.deepEqual(yours.action, {
    label: 'Start Darkbloom',
    detail: 'Start it in Model controls.',
    screen: 'now#controls',
  });
  assert.ok(yours.links.every((l) => l.state !== 'broken'));
  // A stop whose drain timed out (G1's 'stuck'), even without the verdict: still a stop.
  const stuck = chain(
    null,
    report({
      facts: {
        ...report().facts,
        provider: { ...report().facts.provider, lifecycle: 'timedOut' },
        keepEarning: scoped(G1.stuck),
      },
    }),
  );
  assert.equal(stuck.headline, 'Stopped');
  // G1's words, with the command said without backticks (S5: phones show them as they are).
  assert.equal(stuck.summary, G1.stuck.replaceAll('`', ''));
  assert.match(stuck.summary, /use Stop Darkbloom in Model controls to try the stop again/);
  assert.equal(stuck.action.screen, 'now#controls');
  assert.equal(link(stuck, 'taking').value, '—');
  assert.ok(stuck.links.every((l) => l.state !== 'broken'));
  // G1 saw the stop a moment before the verdict (at most a minute old) did: still a stop.
  const early = chain(
    health({
      code: 'offline',
      since: T0 - MIN,
      providerOnline: false,
      link: 'provider_offline',
    }),
    down(scoped(G1.stopped)),
  );
  assert.equal(early.headline, 'Stopped');
  assert.equal(early.tone, 'neutral');
  assert.ok(early.links.every((l) => l.state !== 'broken'));
  // Nobody stopped it: a fault, and what BloomGauge does next in G1's words.
  const repairing =
    'Darkbloom is not running: its background service did not start again. BloomGauge starts it at 7:02 AM unless it comes back.';
  const offline = chain(
    health({
      code: 'offline',
      since: T0 - 12 * MIN,
      providerOnline: false,
      link: 'provider_offline',
      detail:
        'Darkbloom is not running while the Mac is awake, and nobody stopped it.',
    }),
    down(keepEarning({ attention: repairing })),
  );
  assert.equal(offline.tone, 'bad');
  assert.equal(link(offline, 'connected').state, 'broken');
  assert.equal(link(offline, 'connected').next, repairing);
  assert.equal(offline.action, null); // BloomGauge's fix, not yours
  // Neither the verdict nor G1 says nobody stopped it: not claimed.
  assert.equal(link(chain(null, down()), 'connected').note, null);
  // Darkbloom updating itself: deliberate, no fault, nothing to do, no Overview line.
  const updatingHealth = health({
    code: 'unknown',
    since: T0 - 3 * MIN,
    reasons: ['darkbloom_updating'],
    detail: 'Darkbloom stopped at 06:57 to update itself.',
    providerOnline: false,
  });
  const updating = chain(updatingHealth, down());
  assert.equal(updating.tone, 'neutral');
  assert.equal(updating.headline, 'Stopped · update');
  assert.equal(link(updating, 'connected').state, 'paused');
  assert.ok(updating.links.every((l) => l.state !== 'broken'));
  assert.equal(updating.action, null);
  assert.equal(
    overviewCallout(readGuardianHealth(updatingHealth), fmt()),
    null,
  );
  // Asleep: said in the past, neutral, and a lid that sleeps the Mac as guardian_power says.
  const lid =
    'Closing the lid puts this Mac to sleep, even on power, and earning stops. Keep it open, or connect an external display.';
  const slept = chain(
    health({
      code: 'asleep',
      since: T0 - 2 * H,
      reasons: ['no_samples'],
      detail: 'No readings since 05:00: the Mac was asleep.',
    }),
    report(
      {},
      {},
      { battery: { source: 'ac', hints: [{ id: 'lid', text: lid }] } },
    ),
  );
  assert.equal(slept.tone, 'neutral');
  assert.equal(slept.headline, 'This Mac was asleep.');
  assert.equal(
    slept.summary,
    'Asleep since @-120m.',
  );
  assert.equal(link(slept, 'power').state, 'paused');
  assert.match(
    link(slept, 'power').note,
    /Closing the lid puts this Mac to sleep, even on power/,
  );
  assert.equal(slept.action, null);
});


test('a pause on purpose reads as a pause, ends in Pause on battery and never says Start Darkbloom', () => {
  const pauseText =
    'Paused on battery since 3:13 PM. Darkbloom stays connected and serves again as soon as the Mac is plugged in.';
  const held = (paused, detail = pauseText) =>
    keepEarning({ scope: 'stopped', owner: null, keepWarm: false, paused, detail });
  const verdict = (reason, detail) =>
    health({ code: 'paused', reasons: [reason], detail, providerOnline: true });
  // Pause on battery, on power by now (the Mac was plugged in a moment ago): Resume now.
  const battery = chain(
    verdict('guardian_paused_battery', 'BloomGauge paused Darkbloom on battery.'),
    down(held('battery')),
  );
  assert.equal(battery.tone, 'neutral');
  assert.equal(battery.headline, 'Paused for power');
  assert.equal(battery.summary, pauseText);
  assert.equal(link(battery, 'connected').state, 'paused');
  assert.equal(link(battery, 'connected').value, 'Paused on battery');
  assert.equal(link(battery, 'connected').note, pauseText);
  assert.deepEqual(battery.action, {
    label: 'Resume now',
    detail: 'Resume now in Pause on battery.',
    screen: 'now',
    target: 'pause-on-battery',
  });
  assert.equal(actionButton(battery.action), 'Open Pause on battery');
  assert.ok(battery.links.every((l) => l.state !== 'broken'));
  // On battery, plugging in is the one way out and the power link already says it.
  const unplugged = chain(
    verdict('guardian_paused_battery', 'BloomGauge paused Darkbloom on battery.'),
    report({
      facts: {
        ...down(held('battery')).facts,
        mac: { ...report().facts.mac, power: 'battery' },
      },
    }),
  );
  assert.equal(unplugged.action.label, 'Plug in this Mac');
  // Your Pause now.
  const yours = chain(
    verdict('guardian_paused_user', 'You paused Darkbloom in BloomGauge.'),
    down(held('user', 'Paused by you since 3:13 PM. Stays paused until you resume.')),
  );
  assert.equal(yours.headline, 'Paused by you');
  assert.equal(link(yours, 'connected').value, 'Paused by you');
  assert.equal(yours.action.target, 'pause-on-battery');
  // A Darkbloom add-on's hold is the add-on's to end: nothing to do here.
  const addon = chain(
    verdict('guardian_paused_addon', 'A Darkbloom add-on holds this Mac.'),
    down(held('addon', 'A Darkbloom add-on (sandbox) holds this Mac.')),
  );
  assert.equal(addon.headline, 'Paused by an add-on');
  assert.equal(link(addon, 'connected').value, 'Held by a Darkbloom add-on');
  assert.equal(link(addon, 'connected').note, 'A Darkbloom add-on (sandbox) holds this Mac.');
  assert.equal(addon.action, null);
  // The verdict alone (no report yet) still names the pause, and offers no button.
  const alone = chain(
    verdict('guardian_paused_battery', 'BloomGauge paused Darkbloom on battery.'),
    null,
  );
  assert.equal(alone.headline, 'Paused for power');
  assert.equal(alone.summary, 'BloomGauge paused Darkbloom on battery.');
  assert.equal(alone.action, null);
  // Your own Stop and the schedule stay what they were.
  const stop = chain(
    health({ code: 'paused', reasons: ['guardian_scope_stopped'], providerOnline: false }),
    down(keepEarning({ scope: 'stopped', owner: null, keepWarm: false, detail: G1.stopped })),
  );
  assert.equal(stop.headline, 'Stopped');
  assert.equal(stop.action.label, 'Start Darkbloom');
  // The brief carries the field only when it is one of the three.
  for (const [given, read] of [
    ['battery', 'battery'],
    ['user', 'user'],
    ['addon', 'addon'],
    ['phone', null],
    [undefined, null],
  ]) {
    const r = down(held(given));
    assert.equal(readGuardianReport(r).keepEarning.paused, read, String(given));
  }
});

test('the Overview callout names who holds Darkbloom in a pause', () => {
  const callout = (reason, detail) =>
    overviewCallout(
      readGuardianHealth(health({ code: 'paused', reasons: [reason], detail })),
      fmt(),
    );
  assert.deepEqual(
    callout('guardian_paused_battery', 'BloomGauge paused Darkbloom on battery.'),
    {
      tone: 'neutral',
      title: 'Paused for power',
      detail: 'BloomGauge paused Darkbloom on battery.',
    },
  );
  assert.equal(callout('guardian_paused_user', 'You paused it.').title, 'Paused by you');
  assert.equal(callout('guardian_paused_addon', 'An add-on.').title, 'Paused by an add-on');
});

test('Keep this Mac earning decides what BloomGauge does next, per scope', () => {
  const offline = health({
    code: 'offline',
    since: T0 - 12 * MIN,
    providerOnline: false,
    link: 'provider_offline',
  });
  const offKeep = keepEarning({
    enabled: false,
    keepWarm: false,
    detail: G1.off,
  });
  // Off in Manual: nothing restarts or reloads; the one move is opening its card.
  const off = chain(offline, down(offKeep));
  assert.equal(link(off, 'connected').next, G1.off);
  assert.deepEqual(off.action, {
    label: 'Turn on Keep this Mac earning',
    detail: G1.explain,
    screen: 'now',
    target: 'keep-earning',
  });
  assert.equal(off.action.run, undefined); // never the setting itself
  // On in Manual: BloomGauge restarts your model; nothing for you.
  const on = chain(offline, down(keepEarning()));
  assert.equal(on.action, null);
  assert.equal(link(on, 'connected').next, G1.manualShown);
  // The Manager: its own restore; nothing for you.
  const managed = chain(
    offline,
    down(
      keepEarning({
        scope: 'manager',
        owner: 'manager',
        keepWarm: false,
        detail: G1.manager,
      }),
    ),
  );
  assert.equal(managed.action, null);
  assert.equal(link(managed, 'connected').next, null);
  // Darkbloom Autopilot: no model commands, its background service only.
  const pilot = chain(
    offline,
    down(
      keepEarning({
        scope: 'autopilot',
        owner: 'autopilot',
        keepWarm: false,
        autopilot: true,
        detail: G1.autopilot,
      }),
    ),
  );
  assert.equal(pilot.action, null);
  assert.equal(link(pilot, 'connected').next, G1.autopilot);
  // Darkbloom unloaded the model while idle, Keep my model loaded off. Turning that on fixes
  // this unload too, whatever Keep this Mac earning says (it restarts Darkbloom once while the
  // model sits unloaded: guardian_idle.hold doesn't depend on G1), and it is what the card
  // itself recommends: its card, even with Keep this Mac earning off.
  const idle = health({ code: 'not_eligible', link: 'model_not_loaded' });
  const unloaded = (keep, loaded = keepLoaded()) =>
    report({
      facts: {
        ...report().facts,
        provider: { ...report().facts.provider, warm: [] },
        keepEarning: keep,
        keepLoaded: loaded,
      },
    });
  const both = chain(idle, unloaded(offKeep));
  assert.equal(both.action.label, 'Turn on Keep my model loaded');
  assert.equal(link(both, 'model').next, G1.off);
  // Keep my model loaded already on (applied), Keep this Mac earning off: nothing else reloads
  // the model, so Keep this Mac earning's card.
  const kept = chain(
    idle,
    unloaded(
      offKeep,
      keepLoaded({ enabled: true, state: 'on', detail: 'On.' }),
    ),
  );
  assert.equal(kept.action.label, 'Turn on Keep this Mac earning');
  // Keep my model loaded waiting for its one restart: nothing for you, its own words next.
  const waiting = chain(
    idle,
    unloaded(
      offKeep,
      keepLoaded({
        enabled: true,
        state: 'pending',
        detail: 'Saved. Darkbloom applies it after a restart.',
      }),
    ),
  );
  assert.equal(waiting.action, null);
  assert.equal(
    link(waiting, 'model').next,
    'Saved. Darkbloom applies it after a restart.',
  );
  // On: BloomGauge reloads it (G1's repair line); Keep my model loaded is the advice.
  const reloading = 'Darkbloom unloaded gemma while idle. Reloading it.';
  const reloads = chain(idle, unloaded(keepEarning({ attention: reloading })));
  assert.deepEqual(reloads.action, {
    label: 'Turn on Keep my model loaded',
    detail: keepLoaded().recommendation,
    screen: 'now',
    target: 'keep-loaded',
  });
  assert.equal(link(reloads, 'model').next, reloading);
  // No paid work while demand held: with it off in Manual no ladder runs, so its card.
  const locked = health({
    code: 'base_only',
    minutes: 47,
    demand: { present: true, held: true },
  });
  const quiet = (keep) =>
    report({
      facts: { ...report().facts, keepEarning: keep },
      bloomgauge: {
        ...report().bloomgauge,
        manager: false,
        stall: { status: 'inactive', at: T0, fresh: true },
      },
    });
  assert.equal(
    chain(locked, quiet(offKeep)).action.label,
    'Turn on Keep this Mac earning',
  );
  assert.equal(link(chain(locked, quiet(offKeep)), 'measured').next, G1.off);
  assert.equal(chain(locked, quiet(keepEarning())).action, null);
  // Something only you can fix (a model too big) keeps its own action, whatever the setting.
  const big = chain(idle, unloaded(offKeep), T0, {
    fit: fit({
      code: 'too-big',
      cold: true,
      title: 'x is too big',
      detail: 'It needs 60 GB.',
      model: 'qwen3.5-122b',
    }),
  });
  assert.equal(big.action.label, 'Pick a model that fits');
});

test('the stall ladder: a restart that couldn’t start, one the budget holds, test requests only', () => {
  const locked = health({
    code: 'base_only',
    since: T0 - 47 * MIN,
    minutes: 47,
    demand: { present: true, held: true },
  });
  const probe = {
    at: T0 - 40 * MIN,
    kind: 'stall-probe',
    who: 'bloomgauge',
    model: MODEL,
    detail:
      'Work stopped abruptly while network demand held. Sending a test request to nudge routing.',
    ok: null,
    source: 'event',
  };
  const unstarted = {
    at: T0 - 10 * MIN,
    kind: 'stall-unstarted',
    who: 'bloomgauge',
    model: MODEL,
    detail:
      'The restart could not start for 5 minutes (the switch checks refused it).',
    ok: false,
    source: 'event',
  };
  const snapshot = {
    status: 'stalled',
    step: null,
    model: MODEL,
    silenceSeconds: 2820,
    episodeStart: T0 - 47 * MIN,
    taken: ['probe'],
    at: T0,
    fresh: true,
  };
  const stalled = (over, actions, bloomgauge = {}) =>
    report({
      bloomgauge: {
        ...report().bloomgauge,
        detail: 'Still no work.',
        stall: { ...snapshot, ...over },
        ...bloomgauge,
      },
      actions,
    });
  // Under the Manager: a restart that couldn't start is said so; it holds the home model next.
  const managed = chain(
    locked,
    stalled({ taken: ['probe', 'unstarted'] }, [unstarted, probe]),
  );
  const measured = link(managed, 'measured');
  assert.equal(
    measured.did,
    'Test request at @-40m; restart failed at @-10m.',
  );
  assert.equal(
    measured.next,
    'Hold the Manager’s model and notify you if it stays idle.',
  );
  assert.ok(managed.recent.some((a) => /could not start/.test(a.text)));
  // Under Keep this Mac earning (the snapshot's keepsModel): your model, never another.
  const keeps = chain(
    locked,
    stalled(
      { taken: ['probe', 'unstarted'], keepsModel: true },
      [unstarted, probe],
      {
        manager: false,
      },
    ),
  );
  assert.equal(
    link(keeps, 'measured').next,
    'Keep your model and notify you if it stays idle.',
  );
  // The restart budget holds the restart: said instead of promised.
  const budget =
    'BloomGauge already restarted Darkbloom 3 times in the last hour, its limit. It can again at 1:05 PM.';
  const held = chain(locked, stalled({ held: true, reason: budget }, [probe]));
  assert.equal(
    link(held, 'measured').next,
    `Restart on the same model waits: ${budget}`,
  );
  // The verdict trigger sends test requests only while Guardian is tested: nothing more is
  // promised, and its 'stall-shadow' rows (what it would have done) are never shown.
  const shadow = {
    at: T0 - 5 * MIN,
    kind: 'stall-shadow',
    who: 'bloomgauge',
    model: MODEL,
    detail:
      "Only a test request. BloomGauge doesn't restart for this reason yet (it is still being tested); it would restart Darkbloom now.",
    ok: null,
    source: 'event',
  };
  const soak = chain(
    locked,
    stalled({ trigger: 'verdict', shadow: 'restart' }, [shadow, probe]),
  );
  assert.equal(link(soak, 'measured').next, null);
  assert.equal(link(soak, 'measured').did, 'Test request at @-40m.');
  assert.ok(soak.recent.every((a) => !/would restart/.test(a.text)));
  // Before its would-be step comes due there is no shadow yet: still nothing promised.
  const waiting = chain(locked, stalled({ trigger: 'verdict' }, [probe]));
  assert.equal(link(waiting, 'measured').next, null);
  // After the soak (VERDICT_PROBE_ONLY off), its ladder runs like the others.
  const after = chain(
    locked,
    stalled({ trigger: 'verdict' }, [probe], { verdictProbeOnly: false }),
  );
  assert.equal(
    link(after, 'measured').next,
    'Restart on the same model if it stays idle.',
  );
});

test('what BloomGauge did lately: plain words, and who did it', () => {
  const view = chain(
    health(),
    report({
      actions: [
        {
          at: T0 - 5 * MIN,
          kind: 'user-stop',
          who: 'darkbloom',
          model: null,
          detail: G1.unavailable,
          ok: null,
          source: 'event',
        },
        {
          at: T0 - 6 * MIN,
          kind: 'guardian',
          who: 'you',
          model: null,
          detail: 'Keep this Mac earning turned off from the phone.',
          ok: null,
          source: 'event',
        },
        {
          at: T0 - 7 * MIN,
          kind: 'bootstrap',
          who: 'bloomgauge',
          model: null,
          detail:
            'Darkbloom’s launch agent is enabled but not loaded (a relaunch failed).',
          ok: true,
          source: 'decision',
          code: 'ok',
          repeats: 1,
        },
      ],
    }),
  );
  assert.deepEqual(
    view.recent.map((a) => [a.who, a.text]),
    [
      ['darkbloom', G1.unavailable],
      ['you', 'Keep this Mac earning turned off from the phone.'],
      [
        'bloomgauge',
        'Darkbloom’s background service is enabled but not loaded (a relaunch failed).',
      ],
    ],
  );
  assert.equal(
    plain('A probe, then two probes. Probe done; launch agent loaded.'),
    'A test request, then two test requests. Test request done; background service loaded.',
  );
});

test('the verdict’s own reason is the one it adds last', () => {
  // Context reasons come first (guardian_verdict adds 'model_not_loaded' before done()).
  const h = health({
    code: 'unknown',
    reasons: ['model_not_loaded', 'no_base_reward'],
  });
  assert.equal(mainReason(readGuardianHealth(h).verdict), 'no_base_reward');
  assert.equal(chain(h, report()).headline, 'Paid jobs only');
  assert.equal(
    mainReason(
      readGuardianHealth(
        health({ reasons: ['demand_held', 'peers_busy', 'no_paid_jobs'] }),
      ).verdict,
    ),
    'no_paid_jobs',
  );
  assert.equal(mainReason(null), null);
});

test('a macOS update is said once: the release guard’s warning, else G5’s hint', () => {
  const hint = {
    id: 'update',
    text: 'macOS 26.1.2 can install on its own. After that restart, this Mac waits for your login before it can earn (FileVault is on).',
  };
  const lid = {
    id: 'lid',
    text: 'Closing the lid puts this Mac to sleep, even on power.',
  };
  const withHints = report(
    {},
    {},
    { battery: { source: 'ac', hints: [hint, lid] } },
  );
  const both = chain(health(), withHints, T0, {
    updates: updates(WARNINGS.filevault),
  });
  assert.deepEqual(
    link(both, 'power').warnings.map((w) => w.title),
    [WARNINGS.filevault.title],
  );
  const hintOnly = chain(health(), withHints);
  assert.deepEqual(link(hintOnly, 'power').warnings, [
    {
      level: 'warn',
      title: 'A macOS update will restart this Mac',
      text: hint.text,
      fix: null,
    },
  ]);
  assert.equal(link(hintOnly, 'power').state, 'warn');
  // The lid hint is a setup tip (Notifications): not on the chain while the Mac is awake.
  assert.doesNotMatch(JSON.stringify(hintOnly.links), /Closing the lid/);
  // UPS power (mains power is out): as guardian_power says it, and nothing to do on the Mac.
  const ups = chain(
    health(),
    report(
      {},
      {},
      {
        battery: {
          source: 'ups',
          percent: 80,
          runway: 'about 40 min',
          hints: [],
        },
      },
    ),
  );
  assert.equal(
    link(ups, 'power').value,
    'On UPS power · 80% · about 40 min left',
  );
  assert.equal(
    link(ups, 'power').note,
    'Stops when the UPS runs out.',
  );
  assert.equal(ups.action, null);
});

test('the Overview callout never raises an alarm for deliberate quiet', () => {
  const callout = (verdict) =>
    overviewCallout(readGuardianHealth(health(verdict)), fmt());
  assert.deepEqual(
    callout({ code: 'paused', since: T0 - H, reasons: ['user_stopped'] }),
    {
      tone: 'neutral',
      title: 'Stopped · by you',
      detail: 'You stopped Darkbloom at @-60m.',
    },
  );
  assert.deepEqual(
    callout({ code: 'paused', reasons: ['guardian_scope_stopped'] }),
    {
      tone: 'neutral',
      title: 'Stopped',
      detail: 'Stopped on purpose.',
    },
  );
  for (const reasons of [
    ['darkbloom_updating'],
    ['network_outage'],
    ['switching'],
  ])
    assert.equal(callout({ code: 'unknown', reasons }), null, reasons[0]);
  assert.equal(callout({ code: 'asleep', reasons: ['no_samples'] }), null);
});

// ---- Wave 2 fix pass (Review W2-C) ------------------------------------------------------------

/** GET /api/model-control as native/optimizer.manual_snapshot sends it (decorated): Darkbloom
 * running qwen, gemma available to switch to. `mode` 'demand' is the Manager on. */
const control = (over = {}, provider = {}) => ({
  at: T0,
  session: 'session-1',
  mode: 'demand',
  currentModel: 'qwen3.6-35b-a3b',
  switching: false,
  canCancel: false,
  status: 'watching',
  detail: 'Holding.',
  models: [
    {
      id: MODEL,
      name: 'Gemma 4 26B',
      available: true,
      canStart: true,
      startReason: null,
      canSwitch: true,
      switchReason: null,
      requiresRuntimeVerification: false,
    },
  ],
  providerControl: {
    status: 'running',
    version: '0.9.11',
    model: 'qwen3.6-35b-a3b',
    detail: 'Running',
    canStart: false,
    canStop: true,
    canEnableEndpoint: false,
    selectionActionSupported: true,
    endpointSetupRequired: false,
    ...provider,
  },
  ...over,
});
const REQUEST_ID = 'aabbeeff-1111-2222-3333-123456789abc';

test('B2: "Try it" says what the pick changes, with the Manager on and off', () => {
  const pick = (state, manager = null, now = T0 + 2) =>
    tryStep(state, MODEL, 'gemma', REQUEST_ID, now, manager);
  // Manager on: the pick becomes the Manager's pin, a lasting change, in the model controls'
  // own words (lib/manual-control.ts, shared with their confirmation).
  const on = pick(control());
  assert.equal(on.step, 'confirm');
  assert.equal(
    on.text,
    'Switch to gemma? Darkbloom restarts (the base reward skips about one payment). The Manager keeps gemma running and won’t switch away from it until you choose Manager again.',
  );
  assert.ok(on.text.includes(manualPickEffect('gemma', true)));
  assert.equal(on.button, 'Switch now');
  assert.deepEqual(on.request, {
    action: 'select',
    requestId: REQUEST_ID,
    model: MODEL,
    expectedProvider: '0.9.11',
    expectedSession: 'session-1',
    verifyRuntime: false,
  });
  assert.equal(pick(control(), true).text, on.text); // the report agrees
  // Manager off (Manual): automatic switching stays off.
  const off = pick(control({ mode: 'observe' }));
  assert.equal(
    off.text,
    'Switch to gemma? Darkbloom restarts (the base reward skips about one payment). Automatic switching stays off.',
  );
  assert.ok(off.text.endsWith(manualPickEffect('gemma', false)));
  // Demand mode without the Manager (the report says so): no pin, as the model controls say.
  assert.equal(pick(control(), false).text, off.text);
  // Stopped: a start, in the model controls' words.
  const start = pick(
    control({ mode: 'observe' }, { status: 'stopped', canStart: true }),
  );
  assert.equal(
    start.text,
    'Start gemma? Starts Darkbloom with gemma and checks that it is loaded. Automatic switching stays off.',
  );
  assert.equal(start.button, 'Start now');
  // Their own blockers, and a status that can't be read.
  assert.deepEqual(pick(control(), null, T0 + 60), {
    step: 'blocked',
    text: 'Waiting for fresh model status. Retrying automatically.',
  });
  assert.deepEqual(pick(null), {
    step: 'blocked',
    text: 'Model status isn’t available right now.',
  });
  assert.equal(
    tryConfirmation(control(), 'gemma'),
    on.text,
    'the same text from the state alone',
  );
});

test('Oct 8: "Try X for 1 h" is the model controls\' trial, confirmed first', () => {
  const trial = { hours: 1, back: 'qwen3.6' };
  const at = new Date(2026, 9, 8, 11, 40).getTime() / 1000;
  const state = { ...control(), at };
  const t = tryStep(state, MODEL, 'gemma', REQUEST_ID, at + 2, null, trial);
  assert.equal(t.step, 'confirm');
  assert.match(
    t.text,
    /^Try gemma for 1 h\? Darkbloom restarts \(the base reward skips about one payment\)\. the Manager runs gemma and keeps it running for 1 hour, then goes back to qwen3\.6 at /,
  );
  assert.equal(t.button, 'Try for 1 h');
  assert.equal(t.request.trialHours, 1);
  assert.equal(t.request.model, MODEL);
  // Manager off: BloomGauge's own trial.
  const off = tryStep({ ...state, mode: 'observe' }, MODEL, 'gemma', REQUEST_ID, at + 2, null, trial);
  assert.match(off.text, /BloomGauge runs gemma/);
  // Stopped, or the model already running: the plain start or switch, no trial.
  const stopped = tryStep(
    { ...control({ mode: 'observe' }, { status: 'stopped', canStart: true }), at },
    MODEL, 'gemma', REQUEST_ID, at + 2, null, trial,
  );
  assert.equal(stopped.button, 'Start now');
  assert.equal(stopped.request.trialHours, undefined);
  // The model controls' own blockers still come first.
  assert.equal(tryStep(state, MODEL, 'gemma', REQUEST_ID, at + 60, null, trial).step, 'blocked');
  // Serving one model alone stays a plain switch (a lasting fix, not a trial).
  const source = fs.readFileSync(new URL('./guardian-why.ts', import.meta.url), 'utf8');
  assert.match(source, /run: alone\s*\? \{ kind: 'switch', model: r\.tryModel \}/);
});

test('B2: the model controls keep their own words (now shared from the lib)', () => {
  const base = {
    label: 'gemma',
    current: 'qwen3.6',
    fit: '',
    stopped: false,
    sameRunning: false,
    setup: false,
    managed: true,
  };
  assert.equal(
    manualConsequence(base),
    'Darkbloom restarts with gemma instead of qwen3.6; with Darkbloom 0.9.9 or later, accepted requests finish first. The Manager keeps gemma running and won’t switch away from it until you choose Manager again.',
  );
  assert.equal(
    manualConsequence({ ...base, managed: false, fit: 'Fits with 6 GB spare' }),
    'Darkbloom restarts with gemma instead of qwen3.6; with Darkbloom 0.9.9 or later, accepted requests finish first. Fits with 6 GB spare. Automatic switching stays off.',
  );
  assert.equal(
    manualConsequence({ ...base, stopped: true }),
    'Starts Darkbloom with gemma and checks that it is loaded.',
  );
  assert.equal(
    manualConsequence({ ...base, sameRunning: true }),
    'Nothing restarts. The Manager keeps gemma running, restores it if it fails and won’t switch away from it until you choose Manager again.',
  );
  assert.equal(
    manualConsequence({ ...base, sameRunning: true, managed: false }),
    'Nothing restarts. Automatic switching turns off and gemma keeps serving.',
  );
  assert.equal(
    manualConsequence({ ...base, sameRunning: true, setup: true }),
    'Sets up pre-warming for gemma. Darkbloom restarts once and accepted requests finish first.',
  );
  const source = fs.readFileSync(
    new URL('../components/dashboard/manual-model.tsx', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(source, /becomes your pick: BloomGauge keeps it running/);
  // Why not earning?'s "Try it" is the one place that shows the consequence now.
  assert.match(
    fs.readFileSync(new URL('../lib/guardian-why.ts', import.meta.url), 'utf8'),
    /manualConsequence\(\{/,
  );
});

/** A poll's replies. D0: this device's clock at the first reply, 10 min ahead of the Mac's. */
const D0 = T0 + 600;
const answer = (value) => ({ missing: false, value });
const NOT_HERE = { missing: true, value: null };
const failure = () => new Error('Load failed');
const everything = (over = {}) => ({
  health: answer(health()),
  report: answer(report()),
  updates: NOT_HERE,
  fit: NOT_HERE,
  ...over,
});

test('S1/T1: live, paused, out of reach, stale, or not in this build', () => {
  const first = feedUpdate(emptyFeed(), everything(), D0);
  const words = (view) => feedNotice(view, fmt(view.now));
  // Before the first reply.
  const loading = feedView(emptyFeed(), D0, null);
  assert.equal(loading.state, 'loading');
  assert.equal(words(loading).notice, null); // 58 copy cut: nothing until the first reply
  // Live: the Mac's time moves on with this device's clock (a skewed clock doesn't matter).
  const live = feedView(first, D0 + 60, null);
  assert.equal(live.state, 'live');
  assert.equal(live.now, T0 + 60);
  assert.equal(macClock(first, D0 + 60), T0 + 60);
  assert.ok(live.input.health && live.input.report);
  assert.equal(live.input.healthGap, null);
  assert.deepEqual(words(live), { notice: null, asOf: null, footer: null });
  // Paused: frozen at the pause, like the rest of the page, however long it stays paused.
  const paused = feedView(first, D0 + 3600, D0 + 120);
  assert.equal(paused.state, 'paused');
  assert.equal(paused.now, T0 + 120);
  assert.ok(paused.input.health, 'the reading stays');
  assert.equal(words(paused).notice, 'Paused at @2m');
  assert.equal(
    earningChain(paused.input, fmt(paused.now)).headline,
    'Serving',
  );
  // Paused before the first reply: said.
  const early = feedView(emptyFeed(), D0, D0);
  assert.equal(early.state, 'paused');
  assert.equal(early.data, false);
  assert.equal(
    words(early).notice,
    'Paused at @10m',
  );
  // Every request fails (the Mac asleep, the network down): the last reading stays, as of its
  // time, never "this version can't run the check".
  const gone = feedUpdate(
    first,
    {
      health: failure(),
      report: failure(),
      updates: failure(),
      fit: failure(),
    },
    D0 + 60,
  );
  const unreachable = feedView(gone, D0 + 900, null);
  assert.equal(unreachable.state, 'unreachable');
  assert.equal(unreachable.now, T0);
  assert.ok(unreachable.input.health && unreachable.input.report);
  assert.deepEqual(words(unreachable), {
    notice: 'Can’t reach this Mac.',
    asOf: 'As of @0m',
    footer: null,
  });
  const lastChain = earningChain(unreachable.input, fmt(unreachable.now));
  assert.equal(lastChain.headline, 'Serving');
  assert.doesNotMatch(JSON.stringify(lastChain), /this version/i);
  // A poll that timed out as a whole says the same.
  assert.equal(
    feedView(feedFailed(first, lib.FEED_SOURCES), D0 + 900, null).state,
    'unreachable',
  );
  // Out of reach from the first request: said, with nothing to draw.
  const never = feedView(
    feedUpdate(
      emptyFeed(),
      {
        health: failure(),
        report: failure(),
        updates: failure(),
        fit: failure(),
      },
      D0,
    ),
    D0,
    null,
  );
  assert.equal(never.state, 'unreachable');
  assert.equal(never.data, false);
  assert.equal(
    reliabilityCard(never.input.health, never.input.report, fmt()).available,
    false,
  );
  // Back on the screen after a while: the last reading, as of its time, until the next reply.
  const stale = feedView(first, D0 + 400, null);
  assert.equal(stale.state, 'stale');
  assert.equal(stale.now, T0);
  assert.deepEqual(words(stale), {
    notice: null,
    asOf: 'As of @0m',
    footer: null,
  });
  // Part of it fails: the rest is current, the failed part keeps its reading for 5 minutes.
  const part = feedUpdate(
    first,
    everything({ health: failure(), report: answer(report()) }),
    D0 + 60,
  );
  const partial = feedView(part, D0 + 60, null);
  assert.equal(partial.state, 'live');
  assert.ok(partial.input.health);
  assert.equal(
    words(partial).footer,
    'Last reading shown.',
  );
  // …after which Darkbloom's earnings "can't be read right now" (not "needs a newer version").
  const later = feedUpdate(part, everything({ health: failure() }), D0 + 350);
  const blind = feedView(later, D0 + 400, null);
  assert.equal(blind.input.health, null);
  assert.equal(blind.input.healthGap, 'unavailable');
  assert.equal(
    reliabilityCard(
      blind.input.health,
      blind.input.report,
      fmt(),
      blind.input.healthGap,
    ).readyNote,
    'Earnings unavailable right now.',
  );
  assert.equal(
    earningChain(blind.input, fmt(blind.now)).summary,
    'Earnings unavailable right now.',
  );
  // Only 404s mean "not in this build": both core sources, or just the verdict.
  const none = feedUpdate(
    emptyFeed(),
    { health: NOT_HERE, report: NOT_HERE, updates: NOT_HERE, fit: NOT_HERE },
    D0,
  );
  const absent = feedView(none, D0, null);
  assert.equal(absent.state, 'absent');
  assert.equal(
    words(absent).notice,
    'Update BloomGauge to check.',
  );
  const noVerdict = feedView(
    feedUpdate(emptyFeed(), everything({ health: NOT_HERE }), D0),
    D0,
    null,
  );
  assert.equal(noVerdict.input.healthGap, 'absent');
  assert.equal(
    reliabilityCard(
      null,
      noVerdict.input.report,
      fmt(),
      noVerdict.input.healthGap,
    ).readyNote,
    'Needs a newer BloomGauge.',
  );
  // A source that answers again is no longer absent or failed.
  const back = feedUpdate(none, everything(), D0 + 30);
  assert.deepEqual([back.absent, back.failed], [['updates', 'fit'], []]);
  // The Overview asks for the core sources only: those decide.
  assert.equal(
    feedView(
      feedUpdate(emptyFeed(), { health: failure(), report: failure() }, D0),
      D0,
      null,
      ['health', 'report'],
    ).state,
    'unreachable',
  );
});

test('S3: under Darkbloom Autopilot no restart or pick from here', () => {
  const pilot = keepEarning({
    scope: 'autopilot',
    owner: 'autopilot',
    keepWarm: false,
    autopilot: true,
    detail: G1.autopilot,
  });
  const empty = (over = {}) =>
    report({
      facts: {
        ...report().facts,
        provider: { ...report().facts.provider, warm: [] },
        keepEarning: pilot,
        ...over,
      },
    });
  const noModel = health({ code: 'not_eligible', link: 'model_not_loaded' });
  // G1 says Autopilot, G10 doesn't: a model that fits but isn't loaded.
  const notLoaded = chain(noModel, empty(), T0, {
    fit: fit(
      {
        code: 'not-loaded',
        cold: true,
        title: `${MODEL} fits but isn’t loaded`,
        detail:
          'It fits. Darkbloom hasn’t loaded it since it started. Restarting Darkbloom loads it.',
      },
      {
        kind: 'switch',
        model: 'qwen3.6-35b-a3b',
        title: 'Try qwen3.6-35b-a3b',
        reasons: ['qwen fits.'],
        tryIt: { model: 'qwen3.6-35b-a3b' },
      },
    ),
  });
  assert.equal(notLoaded.action, null);
  assert.equal(link(notLoaded, 'model').next, AUTOPILOT_MODEL);
  assert.equal(link(notLoaded, 'model').note, null); // G10's "Restarting … loads it"
  assert.doesNotMatch(
    JSON.stringify(notLoaded),
    /Restart|restart|Stop and Start/,
  );
  // An idle unload in a build without Keep my model loaded: no Terminal restart.
  const idle = chain(noModel, empty({ keepLoaded: null }));
  assert.equal(idle.action, null);
  assert.equal(link(idle, 'model').next, AUTOPILOT_MODEL);
  assert.doesNotMatch(JSON.stringify(idle), /Terminal|darkbloom restart/);
  // Without Autopilot the same build still gets Darkbloom's own command, on the Mac (N15).
  const manual = chain(
    noModel,
    empty({
      keepLoaded: null,
      keepEarning: keepEarning({
        enabled: false,
        keepWarm: false,
        detail: G1.off,
      }),
    }),
  );
  assert.equal(link(manual, 'model').next, G1.off);
  const own = chain(
    noModel,
    report({
      facts: { ...empty().facts, keepEarning: null, keepLoaded: null },
    }),
  );
  assert.equal(
    own.action.detail,
    'Set Darkbloom’s idle setting to always ready.',
  );
  // Memory too full: close what holds it; never "Try" another model (G1's or G10's word).
  const full = health({
    code: 'not_eligible',
    link: 'memory_pressure',
    linkDetail: 'Memory pressure is 0.86; Darkbloom needs below 0.80.',
  });
  const pressure = {
    code: 'warm-pressure',
    title: 'Memory pressure is too high for the base reward',
    detail: 'gemma is loaded, but pressure is 0.86.',
  };
  const trySwitch = {
    kind: 'switch',
    model: 'qwen3.6-35b-a3b',
    title: 'Try qwen3.6-35b-a3b',
    reasons: ['qwen fits.'],
    tryIt: { model: 'qwen3.6-35b-a3b' },
  };
  const loaded = report({ facts: { ...report().facts, keepEarning: pilot } });
  for (const [who, r, mac] of [
    ['G1', loaded, {}],
    ['G10', report(), { autopilot: true }],
  ]) {
    const view = chain(full, r, T0, { fit: fit(pressure, trySwitch, mac) });
    assert.equal(view.action.label, 'Close memory-heavy apps', who);
    assert.equal(view.action.run, undefined, who);
  }
  // Without Autopilot the same advice offers the switch.
  assert.equal(
    chain(full, report(), T0, { fit: fit(pressure, trySwitch) }).action.label,
    'Try qwen3.6 for 1 h',
  );
});

test('S4: sleep and battery say what Darkbloom really keeps awake', () => {
  const slept = chain(
    health({ code: 'asleep', since: T0 - H, reasons: ['no_samples'] }),
    report(),
  );
  assert.equal(
    link(slept, 'power').note,
    'A closed lid, flat battery or Sleep stops earning.',
  );
  const battery = chain(
    health(),
    report({}, {}, { battery: { source: 'battery', percent: 40, hints: [] } }),
  );
  assert.deepEqual(battery.action, {
    label: 'Plug in this Mac',
    detail: '',
    screen: null,
  });
  assert.equal(
    link(battery, 'power').note,
    'Sleeps when the battery runs out.',
  );
  assert.doesNotMatch(
    JSON.stringify([slept, battery]),
    /only while it’s on power/,
  );
});

test('S5: the screen’s own words for each broken link, never Darkbloom’s internals', () => {
  const summary = (link, linkDetail, over = {}) =>
    chain(
      health({
        code: 'not_eligible',
        missedEpochs: 3,
        link,
        linkDetail,
        ...over,
      }),
      report(),
    ).summary;
  const lead = 'No base reward since @-120m. ';
  assert.equal(
    summary(
      'trust',
      'The coordinator has not authorized this Mac to serve (trust self_signed, app_attest_qualification_required).',
    ),
    `${lead}Not verified yet: no work or base reward.`,
  );
  assert.equal(
    summary('drained', 'Darkbloom is drained (timedOut): it accepts no work.'),
    `${lead}Darkbloom stopped taking work; needs a restart.`,
  );
  assert.equal(
    summary(
      'coordinator_offline',
      'Darkbloom is not connected to its coordinator (status reconnecting).',
    ),
    lead.trim(), // the headline says it ("Not earning · not connected")
  );
  assert.equal(
    summary(
      'unknown',
      'Every link BloomGauge can see holds: the coordinator may not list this Mac as runtime-verified, or it reconnected too often (90% of each epoch must be connected).',
    ),
    `${lead}Maybe not verified, or connection dropped too often.`,
  );
  assert.equal(
    summary(
      'unknown',
      'BloomGauge can’t read this Mac’s memory pressure (Darkbloom needs it below 0.80). Every other link it can see holds: the coordinator may also not list this Mac as runtime-verified, or it reconnected too often (90% of each epoch must be connected).',
    ),
    `${lead}${PRESSURE_UNREADABLE} Maybe not verified, or connection dropped too often.`,
  );
  assert.equal(linkWords('thermal'), ''); // the headline says it ("Not earning · too hot")
  // A trust level in words: "verification pending", never "self-signed".
  const pending = chain(
    health({ code: 'not_eligible', link: 'trust' }),
    report(
      {},
      {
        trustLevel: 'self_signed',
        authorization: 'none',
        authorizationReason: 'app_attest_pending',
        authorized: false,
      },
    ),
  );
  assert.equal(
    link(pending, 'verified').value,
    'Not verified: verification pending · not cleared to serve',
  );
  assert.equal(link(pending, 'verified').says, 'App Attest pending');
  // A Darkbloom-wide problem on a shared account, in the screen's words.
  const outage = chain(
    sharedHealth({
      code: 'unknown',
      reasons: ['account_shared', 'network_outage'],
      minutes: 25,
      detail:
        'This Mac has not been ready for 25 min, during a Darkbloom coordinator problem.',
    }),
    report(),
  );
  assert.equal(
    outage.summary,
    'Darkbloom-side problem. Nothing to fix here.',
  );
  // plain(): commands without backticks, "probe-only" isn't "test request-only" (N16), and a
  // safety net for internal terms in lines other modules wrote.
  assert.equal(plain('Run `darkbloom update`.'), 'Run darkbloom update.');
  assert.equal(plain('The probe-only trigger'), 'The test-only trigger');
  assert.equal(
    plain('Probe-only, two probes.'),
    'Test-only, two test requests.',
  );
  assert.equal(
    plain(
      'The coordinator has not authorized it (trust self_signed, app_attest_qualification_required).',
    ),
    'Darkbloom’s network has not authorized it (trust verification pending, App Attest qualification required).',
  );
  assert.equal(
    plain(
      'Not connected to its coordinator for 3 epochs; runtime_verified is false.',
    ),
    'Not connected to its network for 3 5-minute checks; verified is false.',
  );
  assert.equal(
    plain('gemma-4-26b-qat-4bit is loaded.'),
    'gemma-4-26b-qat-4bit is loaded.',
  );
});

test('S7: the screen is "Why not earning?" wherever these files name it', () => {
  const source = fs.readFileSync(
    new URL('../components/dashboard/guardian-why.tsx', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(
    source,
    /Why am I not earning|EARNING CHECK|Earning check/,
  );
  // Pass 2: the kit's plain card title.
  assert.match(
    source,
    /<h2 id="guardian-why-title" className="std-card-title">\s*Why not earning\?\s*<\/h2>/,
  );
  assert.match(source, /Why not earning\? <ArrowRight/); // the Reliability card's link
  assert.match(source, /See why <ArrowRight/); // the Overview button stays "See why"
});

test('S8: Macs like this one over the span the readings cover, never "7 d" on minutes', () => {
  const card = (windows, now = null) =>
    reliabilityCard(
      readGuardianHealth(health()),
      readGuardianReport(
        report({ peers: { cell: 'M5 Pro|48', now, windows } }),
      ),
      fmt(),
    );
  const w = (over) => ({
    hours: 24,
    spanHours: 24,
    snapshots: 280,
    peerMacs: 40.2,
    peersWarm: 0.61,
    selfWarm: 0.9,
    selfCoverage: 0.95,
    ...over,
  });
  // Minutes in (an older collector's payload that still sends shares): the latest reading only,
  // "right now", or nothing to compare yet.
  const minutes = {
    '24h': w({
      hours: 1,
      spanHours: 1,
      snapshots: 1,
      peerMacs: 9,
      peersWarm: 0.67,
    }),
    '7d': w({
      hours: 1,
      spanHours: 1,
      snapshots: 1,
      peerMacs: 9,
      peersWarm: 0.67,
    }),
  };
  assert.deepEqual(card(minutes, { online: 9, warm: 6 }).peers, {
    window: 'right now',
    self: null,
    peers: '67%',
    macs: 9,
    cell: 'M5 Pro 48 GB',
  });
  const thin = card(minutes);
  assert.equal(thin.peers, null);
  assert.equal('peersNote' in thin, false); // 58 copy cut: nothing shown
  // Half a day: the 24 h window, labelled by what it covers.
  const half = card({
    '24h': w({ hours: 12, spanHours: 12 }),
    '7d': w({ hours: 12, spanHours: 12, peersWarm: null }),
  });
  assert.equal(half.peers.window, 'last 12 h');
  assert.equal(half.peers.self, '90%');
  // Two and a half days: the week so far.
  assert.equal(
    card({ '24h': w(), '7d': w({ hours: 60, spanHours: 60 }) }).peers.window,
    'last 2 d 12 h',
  );
  // This Mac online in too few of the readings: the peers alone.
  const sparse = card({
    '24h': w({ selfCoverage: 0.3 }),
    '7d': w({ hours: 20, peersWarm: null }),
  });
  assert.deepEqual([sparse.peers.window, sparse.peers.self], ['24 h', null]);
  // A payload without its hours (older collectors): never a window it can't vouch for.
  const bare = card({
    '24h': { peerMacs: 40, peersWarm: 0.6 },
    '7d': { peerMacs: 40, peersWarm: 0.6 },
  });
  assert.equal(bare.peers, null);
  assert.equal(
    peerWindowLabel('7d', readGuardianReport(report()).peers.windows['7d']),
    '7 d',
  );
  assert.equal(
    peerWindowLabel('24h', { hours: 5, spanHours: 20, minHours: 6 }),
    null,
  );
  assert.equal(
    peerWindowLabel('24h', { hours: 6, spanHours: 6, minHours: 6 }),
    'last 6 h',
  );
  assert.equal(
    peerWindowLabel('7d', { hours: 47, spanHours: 90, minHours: 48 }),
    null,
  );
});

test('S11: a new install says it is getting ready, not that the Mac was asleep', () => {
  const h = health({
    code: 'asleep',
    since: null,
    minutes: null,
    reasons: ['no_samples'],
    detail: 'No readings yet.',
    lastJobAt: null,
    lastBaseAt: null,
  });
  const view = chain(h, report());
  assert.equal(view.tone, 'neutral');
  assert.equal(view.headline, 'Getting ready…');
  assert.equal(
    view.summary,
    '',
  );
  assert.deepEqual(
    [link(view, 'power').state, link(view, 'power').value],
    ['unknown', 'No readings yet'],
  );
  assert.doesNotMatch(JSON.stringify(view), /asleep/i);
  assert.equal(overviewCallout(readGuardianHealth(h), fmt()), null);
});

test('S12: "Your move" opens the card it names, scrolled into view', () => {
  assert.equal(
    actionButton({
      label: 'x',
      detail: 'y',
      screen: 'now',
      target: 'keep-earning',
    }),
    'Open Keep this Mac earning',
  );
  assert.equal(
    actionButton({
      label: 'x',
      detail: 'y',
      screen: 'now',
      target: 'keep-loaded',
    }),
    'Open Keep my model loaded',
  );
  assert.equal(
    actionButton({
      label: 'x',
      detail: 'y',
      screen: 'now',
      target: 'pause-on-battery',
    }),
    'Open Pause on battery',
  );
  assert.equal(
    actionButton({ label: 'x', detail: 'y', screen: 'now#controls' }),
    'Open Model controls',
  );
  assert.equal(actionButton({ label: 'x', detail: 'y', screen: null }), null);
  // The cards carry the ids the screen scrolls to.
  for (const [file, id] of [
    ['guardian-keep-earning', TARGETS['keep-earning']],
    ['guardian-keep-loaded', TARGETS['keep-loaded']],
    ['guardian-battery-pause', TARGETS['pause-on-battery']],
  ])
    assert.match(
      fs.readFileSync(
        new URL(`../components/dashboard/${file}.tsx`, import.meta.url),
        'utf8',
      ),
      new RegExp(`id="${id}"`),
      file,
    );
});

test('G10 can’t judge the fit: no "Try", check memory instead', () => {
  const disputed = {
    kind: 'none',
    model: null,
    title: 'Check memory before switching',
    reasons: [
      'Darkbloom’s memory figures and BloomGauge’s estimate don’t agree yet, so BloomGauge won’t suggest a model to try.',
    ],
    tryIt: null,
    uncertain: true,
  };
  const big = {
    code: 'too-big',
    cold: true,
    title: 'x is too big',
    detail: 'It needs 60 GB.',
    model: 'qwen3.5-122b',
  };
  const noModel = health({ code: 'not_eligible', link: 'model_not_loaded' });
  const view = chain(noModel, report({}, { warm: [] }), T0, {
    fit: fit(big, disputed),
  });
  assert.deepEqual(view.action, {
    label: 'Check memory',
    detail: disputed.reasons[0],
    screen: 'processes',
  });
  assert.equal(
    readGuardianFit(fit(big, disputed)).recommendation.uncertain,
    true,
  );
  assert.equal(
    readGuardianFit(fit(big, { ...disputed, uncertain: undefined }))
      .recommendation.uncertain,
    false,
  );
  // Nothing fits, and G10 is sure of it: pick one that does (the older 'none').
  assert.equal(
    chain(noModel, report({}, { warm: [] }), T0, {
      fit: fit(big, {
        ...disputed,
        uncertain: false,
        title: 'No downloaded model fits this Mac now',
      }),
    }).action.label,
    'Pick a model that fits',
  );
  // Fit unknown (G10's status while the figures disagree): the report's facts decide, no Try.
  const unknown = chain(noModel, report({}, { warm: [] }), T0, {
    fit: fit(
      {
        code: 'unknown',
        cold: true,
        detail:
          'Darkbloom’s memory figures and BloomGauge’s estimate don’t agree yet, so BloomGauge can’t tell whether gemma fits.',
      },
      disputed,
    ),
  });
  assert.equal(link(unknown, 'model').value, 'No model loaded');
  assert.equal(unknown.action?.run, undefined);
});

test('nits: N1 "Just now", N3 cause words, N4 the intro, N15 on the Mac', () => {
  const run = (endAgo) => ({
    start: T0 - endAgo - 600,
    end: T0 - endAgo,
    minutes: 10,
    asleep: false,
    ongoing: false,
    cause: 'unknown',
    confidence: 'low',
    detail: '',
  });
  const card = (runs) =>
    reliabilityCard(
      readGuardianHealth(health({}, { darkRuns: runs })),
      null,
      fmt(),
    );
  assert.deepEqual(card([run(30)]).lastIncident, {
    ongoing: false,
    value: '30s ago',
    detail: null,
  });
  assert.equal(card([run(12 * MIN)]).lastIncident.value, '12 min ago');
  assert.equal(CAUSES.user, 'Your stops and picks');
  assert.equal(CAUSES.bloomgauge, 'BloomGauge actions');
  // 58 copy cut: no causes key and no intro line.
  assert.equal('CAUSE_KEY' in lib, false);
  assert.equal('intro' in chain(health(), report()), false);
  const quarantined = chain(
    health({ code: 'base_only', minutes: 90 }),
    report({
      bloomgauge: {
        detail: 'Holding.',
        stall: null,
        budget: {
          hour: 0,
          day: 3,
          limits: {},
          retryAt: null,
          quarantine: { since: T0 - H, reason: 'Stopped restarting.' },
        },
      },
    }),
  );
  assert.equal(
    quarantined.action.detail,
    'Restarts didn’t help. Ask in Darkbloom’s Slack.',
  );
});

// Sep 30: Darkbloom updated itself to 0.9.12 at 00:02 CDT (T0 is Sep 29 07:00 CDT). The last
// base reward came at 00:01:20; none again until 05:46, while every link here held and many
// updated Macs were unroutable (LOCKOUT-2026-09-30.md).
const UPDATE = T0 + 17 * H + 2 * MIN;
const AFTER = UPDATE + 3 * H + 20 * MIN; // 03:22
const lockedOut = (verdict = {}) =>
  health(
    {
      at: AFTER,
      code: 'not_eligible',
      since: UPDATE,
      minutes: 200,
      missedEpochs: 40,
      link: 'unknown',
      linkDetail: null,
      detail: 'No base reward for 40 epochs.',
      lastJobAt: UPDATE - 5,
      lastBaseAt: UPDATE - 40,
      ...verdict,
    },
    { at: AFTER },
  );
const updated = (update = {}, over = {}) =>
  report(
    {
      at: AFTER,
      darkbloomUpdate: {
        at: UPDATE,
        version: '0.9.12',
        previous: '0.9.11',
        change: 'update',
        source: 'release guard',
        fleet: { all: { before: 1025, after: 860, drop: 0.161 } },
        othersAffected: true,
        ...update,
      },
      ...over,
    },
    { version: '0.9.12', startedAt: UPDATE },
  );

test('Sep 30: a Darkbloom self-update that other Macs lost work in too: wait', () => {
  const view = chain(lockedOut(), updated(), AFTER);
  assert.equal(view.tone, 'bad');
  assert.equal(view.headline, 'Not earning · Darkbloom side');
  assert.equal(
    view.summary,
    `Not eligible since Darkbloom 0.9.12 update (@${17 * 60 + 2}m). Many Macs affected. Nothing to fix here.`,
  );
  assert.equal(view.action, null); // nothing to do here
  assert.ok(view.links.slice(0, 5).every((l) => l.state !== 'broken'));
  // Even restarts that stopped (the budget's quarantine) ask nothing of you then.
  const quarantined = updated(
    {},
    {
      bloomgauge: {
        ...report().bloomgauge,
        budget: {
          hour: 0,
          day: 3,
          limits: {},
          retryAt: null,
          quarantine: { since: AFTER - H, reason: 'Stopped restarting.' },
        },
      },
    },
  );
  assert.equal(chain(lockedOut(), quarantined, AFTER).action, null);
});

test('a Darkbloom self-update that only this Mac is stuck after: the usual steps', () => {
  const view = chain(lockedOut(), updated({ othersAffected: false }), AFTER);
  // The menu bar's reason words; the summary names the update.
  assert.equal(view.headline, 'Not earning · not counted');
  assert.equal(
    view.summary,
    `Not eligible since Darkbloom 0.9.12 update (@${17 * 60 + 2}m).`,
  );
  const unknown = chain(lockedOut(), updated({ othersAffected: null }), AFTER);
  assert.doesNotMatch(unknown.summary, /Many Macs/);
  const quarantined = updated(
    { othersAffected: false },
    {
      bloomgauge: {
        ...report().bloomgauge,
        budget: {
          hour: 0,
          day: 3,
          limits: {},
          retryAt: null,
          quarantine: { since: AFTER - H, reason: 'Stopped restarting.' },
        },
      },
    },
  );
  assert.equal(
    chain(lockedOut(), quarantined, AFTER).action.label,
    'Check Darkbloom on the Mac',
  );
  // A shared account: this Mac's not-ready spell began at the update.
  const shared = chain(
    sharedHealth({
      at: AFTER,
      code: 'not_eligible',
      since: UPDATE + 60,
      link: 'unknown',
      lastBaseAt: AFTER - 3 * MIN,
    }),
    updated(),
    AFTER,
  );
  assert.equal(shared.headline, 'Not earning · Darkbloom side');
  assert.match(shared.summary, /^Not eligible since Darkbloom 0\.9\.12 update/);
});

test('the update is not named when it does not explain the spell', () => {
  const usual = 'Not earning · not counted';
  const notNamed = (view) => {
    assert.equal(view.headline, usual);
    assert.doesNotMatch(view.summary, /Darkbloom [\d.]+ update/);
  };
  // Over 6 hours ago.
  notNamed(chain(lockedOut(), updated(), UPDATE + 6 * H + MIN));
  // The base reward had stopped long before it, or kept coming for a while after it.
  notNamed(chain(lockedOut({ lastBaseAt: UPDATE - H }), updated(), AFTER));
  notNamed(chain(lockedOut({ lastBaseAt: UPDATE + H }), updated(), AFTER));
  // A downgrade, or no record of a change.
  notNamed(chain(lockedOut(), updated({ change: 'downgrade' }), AFTER));
  assert.equal(chain(lockedOut(), report(), AFTER).headline, usual);
  // A link broken here comes first: no model loaded after an idle unload.
  const unloaded = chain(
    lockedOut({ link: 'model_not_loaded' }),
    updated(
      {},
      {
        facts: {
          ...report().facts,
          provider: { ...report().facts.provider, warm: [] },
        },
      },
    ),
    AFTER,
  );
  assert.equal(unloaded.headline, 'Not earning · no model');
  assert.ok(unloaded.action);
  // Earning again: nothing about it.
  assert.equal(
    chain(health({ at: AFTER, lastJobAt: AFTER - MIN }), updated(), AFTER)
      .headline,
    'Serving',
  );
});

test('a gap in the readings of other Macs while BloomGauge holds: still wait', () => {
  // R2 (review of B30): the report keeps othersAffected true through the gap BloomGauge holds
  // through, so the screen keeps waiting instead of showing "Your move".
  const view = chain(
    lockedOut(),
    updated({ fleet: null, othersAffected: true, holding: true }),
    AFTER,
  );
  assert.equal(view.headline, 'Not earning · Darkbloom side');
  assert.match(view.summary, /Many Macs affected\. Nothing to fix here\.$/);
  assert.equal(view.action, null);
});

test('past 6 hours, the update is named while BloomGauge still waits for Darkbloom', () => {
  // R3 (review of B30): BloomGauge's notice holds for a night while other Macs are still down.
  const late = UPDATE + 8 * H;
  const view = chain(
    lockedOut({ at: late }),
    updated({ holding: true }, { at: late }),
    late,
  );
  assert.equal(view.headline, 'Not earning · Darkbloom side');
  assert.match(view.summary, /^Not eligible since Darkbloom 0\.9\.12 update/);
  assert.match(view.summary, /Many Macs affected\. Nothing to fix here\.$/);
  assert.equal(view.action, null);
  for (const words of [view.headline, view.summary])
    assert.doesNotMatch(words, /alarm|B30|G8|Guardian/);
  const usual = 'Not earning · not counted';
  const notNamed = (view) => {
    assert.equal(view.headline, usual);
    assert.doesNotMatch(view.summary, /Darkbloom [\d.]+ update/);
  };
  // Other Macs recovered (BloomGauge restarts as usual), or no notice: the usual 6 hours.
  for (const u of [
    { holding: true, othersAffected: false },
    { holding: true, othersAffected: null },
    { holding: false },
  ])
    notNamed(chain(lockedOut({ at: late }), updated(u, { at: late }), late));
});

test('the report reader keeps a Darkbloom update that fits', () => {
  const read = (u) => readGuardianReport(report({ darkbloomUpdate: u }));
  assert.deepEqual(read(updated().darkbloomUpdate).darkbloomUpdate, {
    at: UPDATE,
    version: '0.9.12',
    previous: '0.9.11',
    change: 'update',
    othersAffected: true,
    holding: false,
  });
  assert.equal(
    read({ ...updated().darkbloomUpdate, holding: true }).darkbloomUpdate
      .holding,
    true,
  );
  assert.equal(read(null).darkbloomUpdate, null);
  assert.equal(read({ at: 'soon', version: '0.9.12' }).darkbloomUpdate, null);
  assert.equal(read({ at: UPDATE }).darkbloomUpdate, null);
  assert.equal(
    read({ at: UPDATE, version: '0.9.12', othersAffected: 'yes' })
      .darkbloomUpdate.othersAffected,
    null,
  );
  assert.equal(readGuardianReport(report()).darkbloomUpdate, null); // an older report
});

// ---- B13: another app on Darkbloom's port, or another AI app beside it ----------------

/** The report's `ports` (native/guardian_ports.py PortCheck.check()). */
const ports = (conflicts = [], over = {}) => ({
  at: T0 - 60,
  state: conflicts.length ? 'found' : 'clear',
  conflicts,
  localPort: null,
  ...over,
});
const OLLAMA = { code: 'other_ai_app', name: 'Ollama', port: 11434 };
const withPorts = (p, over = {}, provider = {}, mac = {}) => {
  const r = report(over, provider, mac);
  return { ...r, facts: { ...r.facts, ports: p } };
};
const portWarnings = (view) =>
  view.links.flatMap((l) =>
    l.warnings.filter((w) => w.id).map((w) => [l.id, w]),
  );

test('B13: Ollama is a named cause while this Mac gets no paid jobs', () => {
  const view = chain(
    health({ code: 'base_only', minutes: 90, lastJobAt: T0 - 2 * H }),
    withPorts(ports([OLLAMA])),
  );
  const [[where, w]] = portWarnings(view);
  assert.equal(where, 'wins');
  assert.equal(w.id, 'other_ai_app');
  assert.equal(w.title, 'Another AI app is running: Ollama');
  assert.equal(
    w.text,
    'Shares memory and GPU; fewer paid jobs.',
  );
  // The screen's one action (nothing broken ranks above it here); its fix isn't repeated.
  assert.equal(view.action.label, 'Quit Ollama');
  assert.equal(view.action.screen, null);
  assert.equal(view.action.detail, 'Shares memory with Darkbloom; costs paid jobs.');
  assert.equal(w.fix, null);
  assert.match(view.summary, /Ollama also running \(shares memory\)\.$/);
  assert.match(view.headline, /^Waiting for paid jobs( \d|$)/);
});

test('B13: memory too full puts Ollama on the model link, after the memory fix', () => {
  const view = chain(
    health({
      code: 'not_eligible',
      link: 'memory_pressure',
      reasons: ['memory_pressure'],
      linkDetail: 'Memory pressure is 0.86.',
      lastBaseAt: T0 - H,
      missedEpochs: 4,
    }),
    withPorts(ports([OLLAMA]), {}, {}, { memoryPressure: 0.86 }),
  );
  const [[where, w]] = portWarnings(view);
  assert.equal(where, 'model');
  assert.equal(link(view, 'model').state, 'broken'); // never softened
  // The broken link's own fix wins; the warning keeps its own "what to do".
  assert.notEqual(view.action.label, 'Quit Ollama');
  assert.equal(
    w.fix,
    'Quit Ollama while this Mac earns.',
  );
});

test('B13: no false alarm while earning, stopped, or when the reading is old or unknown', () => {
  const quiet = [
    // Earning fine: Ollama beside it is nobody's business.
    chain(health(), withPorts(ports([OLLAMA]))),
    // Stopped on purpose.
    chain(
      health({ code: 'paused', reasons: ['user_stopped'] }),
      withPorts(ports([OLLAMA])),
    ),
    // Darkbloom isn't running: that is the cause, not Ollama.
    chain(
      health({ code: 'offline', providerOnline: false }),
      withPorts(ports([OLLAMA]), {}, { running: false }),
    ),
    // A reading older than 10 minutes.
    chain(
      health({ code: 'base_only', minutes: 90 }),
      withPorts(ports([OLLAMA], { at: T0 - 11 * MIN })),
    ),
    // lsof timed out or had no access: unknown, never a conflict.
    chain(
      health({ code: 'base_only', minutes: 90 }),
      withPorts(ports([], { state: 'unknown' })),
    ),
    // 'found' with nothing readable is no evidence either.
    chain(
      health({ code: 'base_only', minutes: 90 }),
      withPorts({ at: T0, state: 'found', conflicts: [{ code: 'bogus' }] }),
    ),
    // No port reading at all (an older BloomGauge, or not needed).
    chain(health({ code: 'base_only', minutes: 90 }), report()),
  ];
  for (const view of quiet) {
    assert.deepEqual(portWarnings(view), []);
    assert.doesNotMatch(view.summary, /Ollama/);
    assert.notEqual(view.action?.label, 'Quit Ollama');
  }
  const r = readGuardianReport(
    withPorts({ at: T0, state: 'found', conflicts: [{ code: 'bogus' }] }),
  );
  assert.equal(r.ports.state, 'unknown');
  assert.equal(readGuardianReport(report()).ports, null);
});

test('B13: another app on the local endpoint port: named, earning unaffected', () => {
  const clash = { code: 'port_in_use', name: 'nginx', port: 8000 };
  const view = chain(health(), withPorts(ports([clash], { localPort: 8000 })));
  const [[where, w]] = portWarnings(view);
  assert.equal(where, 'connected');
  assert.equal(w.id, 'port_in_use');
  assert.equal(w.title, 'nginx is using port 8000');
  assert.equal(w.text, ''); // 58 copy cut: the title says it
  assert.equal(link(view, 'connected').state, 'ok'); // earning isn't affected
  assert.equal(view.headline, 'Serving');
  assert.equal(view.action, null);
  // Unnamed (another user's app): still said plainly.
  const unnamed = lib.portWords({
    code: 'port_in_use',
    name: null,
    port: 8000,
  });
  assert.equal(unnamed.title, 'Another app is using port 8000');
  assert.equal(unnamed.fix, 'Quit that app or change its port, then restart Darkbloom.');
  assert.deepEqual([...lib.PORT_CAUSES], ['port_in_use', 'other_ai_app']);
});

test('B13: without the verdict, Ollama shows only beside a broken link', () => {
  const broken = chain(
    null,
    withPorts(ports([OLLAMA]), {
      work: { reqPerHour: 0, peerMedianReqPerHour: 20, peers: 40 },
    }),
  );
  assert.equal(link(broken, 'wins').state, 'broken');
  assert.equal(portWarnings(broken).length, 1);
  const fine = chain(null, withPorts(ports([OLLAMA])));
  assert.deepEqual(portWarnings(fine), []);
});

// Last: every view the tests above built (T2).
test('starved home: base reward only while Macs like this one get no work on the model', () => {
  const GPT = 'gpt-oss-20b';
  const classWork = (over = {}) => ({
    model: MODEL,
    zeroShare: 0.97,
    peers: 4,
    starved: true,
    other: { model: GPT, reqPerHour: 84.4, macs: 6 },
    ...over,
  });
  const starved = (cw, verdict = {}, extra = {}) =>
    chain(
      health({ code: 'base_only', minutes: 150, lastJobAt: T0 - 3 * H, ...verdict }),
      report({ work: { ...report().work, reqPerHour: 0, classWork: cw }, ...extra }),
    );
  const view = starved(classWork());
  assert.equal(
    link(view, 'wins').note,
    'Macs like yours on gemma: no work 97% of the last 2 h. gpt on Macs like yours: 84 req/h.',
  );
  assert.deepEqual(view.action, {
    label: 'Try gpt for 1 h',
    detail: 'Macs like yours get work on gpt.',
    screen: null,
    run: { kind: 'switch', model: GPT, trialHours: 1 },
  });
  // Only the share when no other model clears the bars: no Try.
  const share = starved(classWork({ other: null }));
  assert.equal(
    link(share, 'wins').note,
    'Macs like yours on gemma: no work 97% of the last 2 h.',
  );
  assert.notEqual(share.action?.run?.kind, 'switch');
  // Only the other model when the share can't be read.
  assert.equal(
    link(starved(classWork({ zeroShare: null })), 'wins').note,
    'gpt on Macs like yours: 84 req/h.',
  );
  // Macs like this one busy on the model: the stall line, not this one.
  const busy = starved(classWork(), {
    peers: { busy: true, peers: 7, peerReqPerHour: 300 },
  });
  assert.equal(link(busy, 'wins').note, null);
  assert.notEqual(busy.action?.label, 'Try gpt for 1 h');
  // Another model's figures, Autopilot, or a payload without classWork: nothing added.
  assert.equal(link(starved(classWork({ model: GPT })), 'wins').note, null);
  assert.equal(link(starved(null), 'wins').note, null);
  const pilot = chain(
    health({ code: 'base_only', minutes: 150 }),
    report({
      work: { ...report().work, classWork: classWork() },
      facts: {
        ...report().facts,
        keepEarning: keepEarning({ scope: 'autopilot', autopilot: true }),
      },
    }),
  );
  assert.notEqual(pilot.action?.label, 'Try gpt for 1 h');
  // The reader drops a malformed other model, never the whole line.
  const r = readGuardianReport(
    report({ work: { ...report().work, classWork: classWork({ other: { model: GPT } }) } }),
  );
  assert.equal(r.work.classWork.other, null);
  assert.equal(r.work.classWork.zeroShare, 0.97);
});

test('several models loaded while memory gets tight: advisory, after pressure over the limit', () => {
  const several = () =>
    chain(
      health(),
      report({}, { models: ['gpt-oss-20b', 'Qwen3.5-9B', 'ternary-bonsai-2-27b'] }),
      T0,
      {
        fit: fit(
          {
            code: 'multi-model',
            title: 'Several models are loaded at once',
            detail:
              'Several models are loaded at once. If memory gets tight, Darkbloom stops paying the base reward.',
          },
          {
            kind: 'switch',
            model: 'gpt-oss-20b',
            title: 'Serve gpt-oss-20b alone',
            reasons: ['It pays best on Macs like yours.'],
            tryIt: { model: 'gpt-oss-20b', route: '/api/model-control', action: 'select', label: 'Try gpt-oss-20b' },
          },
        ),
      },
    );
  const view = several();
  assert.equal(link(view, 'model').state, 'warn');
  assert.equal(link(view, 'model').value, 'Several models are loaded at once');
  assert.match(link(view, 'model').note, /If memory gets tight, Darkbloom stops paying/);
  assert.equal(view.action.label, 'Serve gpt alone');
  assert.deepEqual(view.action.run, { kind: 'switch', model: 'gpt-oss-20b' });
  // Pressure at 0.80 or more is shown first.
  const full = chain(
    health(),
    report({}, {}, { memoryPressure: 0.84, memoryPressureSource: 'darkbloom' }),
    T0,
    { fit: fit({ code: 'multi-model', title: 'Several models are loaded at once', detail: 'x' }) },
  );
  assert.match(link(full, 'model').value, /^Memory pressure 0\.84/);
});

test('base reward only: Restart Darkbloom through the restart budget, confirmed first', () => {
  const quietSpell = health({ code: 'base_only', minutes: 150, lastJobAt: T0 - 3 * H });
  const looked = (keep, over = {}) =>
    report({ facts: { ...report().facts, keepEarning: keep }, ...over });
  const restart = {
    label: 'Restart Darkbloom',
    detail: 'Often brings paid work back · base reward skips ~1 payment',
    screen: null,
    run: { kind: 'restart', model: MODEL },
  };
  // The Manager on, and off with Keep this Mac earning on: BloomGauge restarts it.
  for (const keep of [keepEarning({ scope: 'manager', owner: 'bloomgauge' }), keepEarning()])
    assert.deepEqual(chain(quietSpell, looked(keep)).action, restart, keep.scope);
  assert.deepEqual(lib.restartAction(MODEL), restart);
  // Not when nothing looks after the model (Manual with Keep this Mac earning off), under
  // Autopilot, while the ladder works on a stall, or when another model is worth a try (Try).
  const off = keepEarning({ enabled: false });
  assert.equal(chain(quietSpell, looked(off)).action, null);
  // Under Autopilot: BloomGauge's own `darkbloom restart` (it keeps Autopilot on), never a
  // Terminal command; not while Autopilot is moving models.
  const pilot = keepEarning({ scope: 'autopilot', autopilot: true, autopilotPhase: 'active' });
  assert.deepEqual(chain(quietSpell, looked(pilot)).action, lib.restartAction(MODEL, true));
  assert.match(lib.restartAction(MODEL, true).detail, /Autopilot stays on/);
  for (const autopilotPhase of ['transitioning', 'recovering']) {
    const moving = keepEarning({ scope: 'autopilot', autopilot: true, autopilotPhase });
    assert.equal(chain(quietSpell, looked(moving)).action, null, autopilotPhase);
  }
  const held = health({ code: 'base_only', minutes: 150, demand: { present: true, held: true } });
  assert.equal(chain(held, looked(keepEarning())).action, null);
  const other = {
    model: MODEL,
    zeroShare: 0.97,
    peers: 4,
    other: { model: 'gpt-oss-20b', reqPerHour: 84, macs: 6 },
  };
  assert.equal(
    chain(quietSpell, looked(keepEarning(), { work: { ...report().work, classWork: other } }))
      .action.label,
    'Try gpt for 1 h',
  );
  // The confirmation says what it costs. A restart you ask for is never counted in or refused
  // by the restart caps (native/guardian_budget.py decide, person=True), so it names none.
  assert.equal(
    lib.restartConfirmation('gemma'),
    'Restart Darkbloom on gemma? The base reward skips about one payment. BloomGauge waits if Darkbloom is busy, updating or having a problem on its side.',
  );
  // The reply: taken, or why not in the budget's own words.
  assert.deepEqual(lib.restartAnswer({ restart: { ok: true, reason: null } }), {
    ok: true,
    text: 'Restarting · base reward skips ~1 payment',
  });
  const capped =
    'BloomGauge already restarted Darkbloom 3 times in the last hour, its limit. It can again at 4:12 PM.';
  assert.deepEqual(lib.restartAnswer({ restart: { ok: false, reason: capped } }), {
    ok: false,
    text: capped,
  });
  assert.deepEqual(lib.restartAnswer({ error: 'A valid request ID is required.' }), {
    ok: false,
    text: 'A valid request ID is required.',
  });
  assert.equal(lib.restartAnswer(null).text, 'The restart wasn’t accepted. Try again in a minute.');
});

test('a starved-home trip under way: its line on link 7, no Try and no Restart', () => {
  const GPT = 'gpt-oss-20b';
  const trip = { model: GPT, home: MODEL, startedAt: T0 - 50 * 60, endingAt: null };
  const manager = keepEarning({ scope: 'manager', owner: 'bloomgauge' });
  // On gpt-oss, quiet for 20 min; Macs like yours get work on another model.
  const onTrip = (t) =>
    chain(
      health({ code: 'base_only', model: GPT, minutes: 20, lastJobAt: T0 - 3 * H }),
      report(
        {
          facts: { ...report().facts, keepEarning: manager },
          bloomgauge: { ...report().bloomgauge, trip: t },
          work: {
            ...report().work,
            model: GPT,
            reqPerHour: 0,
            classWork: {
              model: GPT,
              zeroShare: 0.5,
              peers: 6,
              other: { model: 'Qwen3.5-9B', reqPerHour: 90, macs: 6 },
            },
          },
        },
        { models: [GPT], warm: [GPT] },
      ),
    );
  const away = onTrip(trip);
  assert.equal(
    link(away, 'wins').note,
    'Trying gpt: Macs like yours get work there.',
  );
  assert.equal(away.action, null);
  assert.equal(lib.tripLine({ ...trip, home: null }, { model: (m) => m }),
    'Trying gpt-oss-20b: Macs like yours get work there.');
  // Without the trip the same Mac gets the class line and its Try.
  const home = onTrip(undefined);
  assert.equal(home.action.label, 'Try Qwen3.5 for 1 h');
  // No other model either: Restart without a trip, nothing during one.
  const none = (t) =>
    chain(
      health({ code: 'base_only', minutes: 150, lastJobAt: T0 - 3 * H }),
      report({
        facts: { ...report().facts, keepEarning: manager },
        bloomgauge: { ...report().bloomgauge, trip: t },
      }),
    );
  assert.equal(none(undefined).action.label, 'Restart Darkbloom');
  assert.equal(none({ ...trip, model: GPT }).action, null);
  // The reader: a trip needs its model.
  const r = (t) => readGuardianReport(report({ bloomgauge: { ...report().bloomgauge, trip: t } }));
  assert.deepEqual(r(trip).bloomgauge.trip, { model: GPT, home: MODEL, startedAt: T0 - 50 * 60 });
  assert.equal(r({ home: MODEL }).bloomgauge.trip, null);
  assert.equal(r(null).bloomgauge.trip, null);
  assert.equal(r(undefined).bloomgauge.trip, null);
});

test('a request in flight: working, not base reward only (benb, Oct 2)', () => {
  // 18 min into one long request: Darkbloom pays only when it finishes.
  const serving = {
    basis: 'exact',
    since: T0 - 18 * MIN,
    model: MODEL,
    gpuPercent: 96,
    watts: 48,
  };
  const quiet = health({
    code: 'base_only',
    minutes: 18,
    since: T0 - 18 * MIN,
    lastJobAt: T0 - 20 * MIN,
    demand: { present: true, held: true, load: 42, heldRatio: 0.9 },
    peers: { busy: true, peers: 41, peerReqPerHour: 14.2 },
  });
  const keep = report({
    facts: {
      ...report().facts,
      keepEarning: keepEarning({ scope: 'manager', owner: 'bloomgauge' }),
    },
  });
  const before = chain(quiet, keep);
  assert.match(before.headline, /^Waiting for paid jobs( \d|$)/);
  assert.equal(link(before, 'measured').state, 'broken');
  const view = chain(quiet, keep, T0, { serving });
  assert.equal(view.tone, 'good');
  assert.equal(view.headline, 'Serving · request running');
  assert.equal(view.summary, ''); // 58 copy cut: the headline and links 6-8 say it
  const s = states(view);
  assert.deepEqual([s.measured, s.wins, s.paid], ['ok', 'ok', 'unknown']);
  assert.equal(link(view, 'measured').value, 'Working on a request now');
  assert.equal(link(view, 'wins').value, 'Running one for 18 min');
  assert.equal(
    link(view, 'paid').value,
    'Paid when it finishes · last paid job @-20m (20 min ago)',
  );
  assert.equal(view.action, null); // never a restart: it would cut the request off
  // The Manager's restart offer on a quiet spell is withheld while a request runs.
  const spell = health({
    code: 'base_only',
    minutes: 150,
    lastJobAt: T0 - 3 * H,
  });
  assert.equal(chain(spell, keep).action.run.kind, 'restart');
  assert.equal(chain(spell, keep, T0, { serving }).action, null);
  // Only the GPU says so: likely, with how busy it is.
  const proxy = chain(
    health({ code: 'unknown', reasons: ['waiting'] }),
    report(),
    T0,
    {
      serving: { ...serving, basis: 'proxy', since: T0 - 2 * MIN },
    },
  );
  assert.equal(proxy.headline, 'Serving · request running');
  assert.equal(proxy.summary, '');
  assert.equal(link(proxy, 'measured').value, 'Likely working on a request now');
  assert.equal(link(proxy, 'wins').value, 'Running one for 2 min');
  // A broken link still comes first: the request doesn't hide it.
  const full = chain(
    health({ code: 'not_eligible', link: 'memory_pressure' }),
    report(),
    T0,
    { serving },
  );
  assert.equal(full.headline, 'Not earning · memory full');
  // Earning already says it.
  assert.equal(
    chain(health(), report(), T0, { serving }).headline,
    'Serving',
  );
});

test('the Overview callout gives way to the working line', () => {
  const serving = {
    basis: 'exact',
    since: T0 - 18 * MIN,
    model: MODEL,
    gpuPercent: null,
    watts: null,
  };
  const base = readGuardianHealth(health({ code: 'base_only', minutes: 18 }));
  assert.equal(
    overviewCallout(base, fmt()).title,
    'Waiting for paid jobs 18 min',
  );
  assert.equal(overviewCallout(base, fmt(), serving), null);
  const down = readGuardianHealth(
    health({ code: 'offline', since: T0 - 5 * MIN }),
  );
  assert.equal(overviewCallout(down, fmt(), serving).tone, 'bad');
});

test('1.64: while no requests are won, link 7 says Darkbloom’s label for the model and how busy its machines were', () => {
  const day = (over = {}) => ({
    model: MODEL,
    label: 'crowded',
    turnedAway: 0.001,
    reason: 'no_free_machine',
    machines: 300,
    busy: 0.04,
    short: { hours: 0, of: 12 },
    ...over,
  });
  const quiet = health({ code: 'base_only', minutes: 25 });
  // Crowded: few of its machines were busy, so the quiet is the network's.
  const crowded = chain(quiet, report({ network: [day()] }));
  assert.equal(
    link(crowded, 'wins').says,
    'gemma, last 24 h: Crowded · 4% of its machines busy',
  );
  // Needs machines: the work is there. Requests turned away are named from 2%.
  const short = chain(
    quiet,
    report({
      network: [
        day({ label: 'needs_machines', busy: 0.72, turnedAway: 0.036 }),
      ],
    }),
  );
  assert.equal(
    link(short, 'wins').says,
    'gemma, last 24 h: Needs machines · 72% of its machines busy · 4% of requests turned away (no free machine)',
  );
  // Nothing else on the screen changes.
  const without = chain(quiet, report());
  assert.equal(link(without, 'wins').says, null);
  assert.deepEqual({ ...link(short, 'wins'), says: null }, link(without, 'wins'));
  assert.deepEqual(
    [short.headline, short.summary, short.action, short.tone],
    [without.headline, without.summary, without.action, without.tone],
  );
  // Earning: nothing said. Too little data, another model, or no reading: nothing either.
  assert.equal(
    link(chain(health(), report({ network: [day()] })), 'wins').says,
    null,
  );
  for (const network of [
    [day({ label: 'insufficient_data' })],
    [day({ label: null })],
    [day({ model: 'gpt-oss-20b' })],
    [{ label: 'crowded', busy: 0.04 }],
    'crowded',
    null,
  ])
    assert.equal(link(chain(quiet, report({ network })), 'wins').says, null);
  assert.equal(readGuardianReport(report({ network: 'crowded' })).network, null);
  assert.deepEqual(readGuardianReport(report({ network: [day(), 'x'] })).network, [
    { ...day(), requests: null, prompt: null, completion: null, completionUsual: null, classWave: null },
  ]);
  // Without Darkbloom's verdict: said while this Mac wins no requests, on its one model.
  const idle = report({
    work: { ...report().work, reqPerHour: 0, peerMedianReqPerHour: 14.2 },
    network: [day()],
  });
  assert.equal(
    link(chain(null, idle), 'wins').says,
    'gemma, last 24 h: Crowded · 4% of its machines busy',
  );
  assert.equal(
    link(chain(null, report({ network: [day()] })), 'wins').says,
    null,
  );
});

test('T2: no internal terms in anything these views say, over every fixture', () => {
  const INTERNAL = new Set([
    'tone',
    'id',
    'state',
    'level',
    'screen',
    'target',
    'key',
    'who',
    'run',
    'request',
    'step',
  ]);
  const said = [];
  const walk = (value, where) => {
    if (typeof value === 'string') said.push([where, value]);
    else if (Array.isArray(value))
      value.forEach((v, i) => walk(v, `${where}[${i}]`));
    else if (value && typeof value === 'object')
      for (const [k, v] of Object.entries(value))
        if (!INTERNAL.has(k)) walk(v, `${where}.${k}`);
  };
  for (const [name, out] of built) walk(out, name);
  assert.ok(built.length > 150, `only ${built.length} views were built`);
  const JARGON = [
    /`/,
    /\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/i, // snake_case
    /coordinator/i,
    /epoch/i,
    /verdict/i,
    /\bSLI\b/,
    /probe/i,
    /launch agent/i,
    /self_signed/,
    /runtime_verified/,
  ];
  const found = said.filter(([, text]) => JARGON.some((j) => j.test(text)));
  assert.deepEqual(found, []);
});

test('Darkbloom’s models taking turns: named on the model link, with the setting as the move', () => {
  const turns = report();
  turns.facts.modelSlots = { slots: 3, selected: 4 };
  const view = chain(health(), turns);
  const model = link(view, 'model');
  assert.equal(model.state, 'ok');
  assert.equal(model.value, 'gemma · memory pressure 0.62');
  assert.equal(
    model.note,
    null, // 58 copy cut: the move's detail says it
  );
  assert.equal(
    view.action.detail,
    '3 of your 4 models stay loaded at a time, so they take turns; each swap costs a few minutes of warm-up.',
  );
  assert.equal(view.action.label, 'Change models held at once');
  assert.equal(view.action.screen, 'now#controls');
  assert.equal(actionButton(view.action), 'Open Model controls');
  // Darkbloom Autopilot plans its own turns: nothing said.
  const pilot = report();
  pilot.facts.modelSlots = { slots: 3, selected: 4 };
  pilot.facts.keepEarning = keepEarning({ autopilot: true });
  assert.equal(link(chain(health(), pilot), 'model').note, null);
  // A reading that doesn't fit is no rotation.
  for (const bad of [
    { slots: 4, selected: 4 },
    { slots: 2.5, selected: 4 },
    { slots: 3 },
    'three',
  ]) {
    const odd = report();
    odd.facts.modelSlots = bad;
    assert.equal(readGuardianReport(odd).modelSlots, null);
    assert.equal(link(chain(health(), odd), 'model').note, null);
  }
});

test('glossary (Andrew, Oct 6): Overview callout titles use the state words, never quiet/paused', async () => {
  const { MAC_STATES } = await import('./glossary.ts');
  const callout = (verdict) =>
    overviewCallout(readGuardianHealth(health(verdict)), fmt());
  for (const verdict of [
    { code: 'paused', since: T0 - H, reasons: ['user_stopped'] },
    { code: 'paused', reasons: ['guardian_scope_stopped'] },
    { code: 'offline', since: T0 - H },
    { code: 'not_eligible', link: 'model_not_loaded', since: T0 - H },
  ]) {
    const title = callout(verdict)?.title ?? '';
    assert.ok(
      MAC_STATES.some((w) => title === w || title.startsWith(`${w} · `)),
      title,
    );
  }
  // A pause on purpose is the one exception (Andrew, Oct 27: "paused for power"): Paused, then why.
  for (const [reason, title] of [
    ['guardian_paused_battery', 'Paused for power'],
    ['guardian_paused_user', 'Paused by you'],
    ['guardian_paused_addon', 'Paused by an add-on'],
  ]) {
    assert.equal(callout({ code: 'paused', reasons: [reason] })?.title, title);
  }
  const src = fs.readFileSync(new URL('./guardian-why.ts', import.meta.url), 'utf8');
  assert.doesNotMatch(src, /title: 'Paused'|`Quiet for |'Between paid jobs'|'Ready, between paid jobs\.'|stays quiet|quiet spells|a quiet Mac|Network demand for this model/);
});
