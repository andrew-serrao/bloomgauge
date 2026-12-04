// Control → Manager Switching Rules, the page's side (lib/switch-rules.ts): reading the API defensively,
// pay curves from the loaded-only network estimates, the round-trip cost (the same sum as
// excursions.switch_cost), warnings, the 7-day replay and the Manager's approximation, and where
// the page is wired in (navigation, feature counts). No network: fixtures only.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../', import.meta.url);
// The bundler's resolution: extensionless .ts imports between lib files.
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

const S = await import('./switch-rules.ts');
const { featureActions, featureScreens } = await import('./feature-events.ts');
const read = (path) => fs.readFileSync(new URL(path, root), 'utf8');

const GEMMA = 'gemma-4-26b-qat-4bit';
const QWEN38 = 'EigenLabs/Qwen3.8-27B-4bit-mtp';
const QWEN36 = 'qwen3.6-35b-a3b-vl-mtp-mxfp8';
const GPTOSS = 'gpt-oss-20b';
const QWEN35 = 'qwen3.5-35b-a3b';

// What GET /api/switch-rules is expected to send on an M5 Pro 48 GB Mac at home on Gemma with
// one rule saved (the plan's contract; Oct 3 figures from Andrew's Mac where known).
const FIXTURE = {
  available: true,
  reason: null,
  mode: 'custom',
  home: null,
  managerHome: GEMMA,
  revision: 3,
  savedAt: 1791030000,
  source: 'mac',
  canManage: true,
  remote: false,
  rules: {
    [QWEN38]: { allowed: true, switchAt: 1.4, backBelow: 1, holdMinutes: 20 },
    [QWEN36]: {
      allowed: false,
      switchAt: 0.75,
      backBelow: 0.5,
      holdMinutes: 30,
    },
  },
  models: [
    {
      id: GEMMA,
      name: 'Gemma 4 26B',
      downloaded: true,
      available: true,
      why: null,
      inHomePair: true,
      why: 'home',
      whyText: 'it is the home model',
      pressureNow: 0.9,
      pressureAt: 1791036000,
      usual: 0.42,
      usualScope: 'daytype_hour',
      state: null,
      managerPoint: null,
      cost: { firstJobSeconds: 115, firstJobSource: 'own', firstJobCount: 41 },
    },
    {
      id: QWEN38,
      name: 'Qwen 3.8 27B',
      downloaded: true,
      available: true,
      why: null,
      inHomePair: false,
      pressureNow: 1.2,
      pressureAt: 1791036000,
      usual: 0.3,
      usualScope: 'daytype_hour',
      why: 'building',
      whyText: 'demand is at or over the switch point; waiting out the hold',
      state: 'building',
      stateText: 'Demand 1.6 for 10 of 20 min',
      managerPoint: { switchAt: 2, backBelow: 1.4, active: true },
      cost: {
        firstJobSeconds: 300,
        firstJobSource: 'default',
        firstJobCount: 1,
        rampMinutes: 5,
        failureChance: 0.047,
        failureWhy: null,
      },
    },
    {
      id: QWEN36,
      name: 'Qwen 3.6 35B A3B VL',
      downloaded: true,
      available: true,
      inHomePair: false,
      pressureNow: 0.09,
      usual: 0.07,
      managerPoint: null,
      cost: {
        firstJobSeconds: 732,
        firstJobSource: 'own',
        firstJobCount: 4,
        rampMinutes: 5,
        failureChance: 0.25,
        failureWhy: 'large for this Mac',
      },
    },
    {
      id: GPTOSS,
      name: 'GPT-OSS 20B',
      downloaded: false,
      available: false,
      why: 'not downloaded',
      whyText: 'it isn’t downloaded on this Mac',
      pressureNow: 1.9,
      usual: 0.6,
      cost: { firstJobSeconds: 212, rampMinutes: 5, failureChance: 0.01 },
    },
  ],
  costInputs: {
    tails: { busy: 225, quiet: 375 },
    tailsSource: 'this Mac, 158 switches',
    busyFrom: 0.5,
    homeFirstJobSeconds: 115,
    homeRampMinutes: 5,
    homeFailureChance: 0.01,
    floorUsdPerMonth: 16,
    epochsLost: 1,
    darkMinutes: 9,
    switchCount: 158,
    since: 1788883200,
  },
  budget: { voluntaryPerDay: 4, perHour: 3, usedToday: 1 },
  policy: { minRunMinutes: 30, maxSwitchesPerDay: 12, confirmationMinutes: 5 },
  trip: null,
  holds: { [QWEN36]: 1791039600 },
  managerLanes: { spike: true, starved: true },
  at: 1791036000,
};
// The network view the curves read (status ok, this Mac's class): the poll snapshot and static
// table then give Macs like yours with each model loaded.
const VIEW = { status: 'ok', cell: 'M5 Pro|48', models: [] };
// The Sep 30–Oct 8 table, kept as a fixture: the Oct 16 table has no M5 rows (too few windows
// since Darkbloom 0.9.22), and these examples need Qwen3.8's M5 Pro 48 GB class row.
const OCT8 = JSON.parse(
  fs.readFileSync(new URL('native/pay_zone_table_sep30_oct8_fixture.json', root)),
).classes;
const qwenCurve = (view = VIEW) =>
  S.curveFor(QWEN38, view, undefined, undefined, OCT8);

test('reads the API reply, with safe fallbacks for anything missing or malformed', () => {
  const v = S.readSwitchRules(FIXTURE);
  assert.ok(v);
  assert.equal(v.available, true);
  assert.equal(v.mode, 'custom');
  // An older Mac: 'both' with rules and 'mine' are Custom rules; 'both' without any is off
  // (Andrew's Autopilot pivot, Oct 8: switching off by default).
  assert.equal(S.readSwitchRules({ ...FIXTURE, mode: 'both' }).mode, 'custom');
  assert.equal(S.readSwitchRules({ ...FIXTURE, mode: 'mine' }).mode, 'custom');
  assert.equal(S.readSwitchRules({ ...FIXTURE, mode: 'both', rules: {} }).mode, 'off');
  assert.equal(S.readSwitchRules({ ...FIXTURE, mode: 'off' }).mode, 'off');
  assert.equal(S.readSwitchRules({ ...FIXTURE, mode: 'manager' }).mode, 'off'); // Standard, gone in 1.66
  assert.deepEqual(S.readSwitchRules({ ...FIXTURE, defaults: { [QWEN38]: { allowed: true, switchAt: 0.6, backBelow: 0.4, holdMinutes: 20 } } }).defaults, { [QWEN38]: { allowed: true, switchAt: 0.6, backBelow: 0.4, holdMinutes: 20 } });
  assert.equal(v.managerHome, GEMMA);
  assert.equal(v.revision, 3);
  assert.deepEqual(v.rules[QWEN38], {
    allowed: true,
    switchAt: 1.4,
    backBelow: 1,
    holdMinutes: 20,
  });
  assert.equal(v.models.length, 4);
  const q = v.models.find((m) => m.id === QWEN38);
  assert.deepEqual(q.managerPoint, {
    switchAt: 2,
    backBelow: 1.4,
    active: true,
  });
  assert.equal(q.state, 'building');
  assert.equal(q.cost.firstJobSeconds, 300);
  // A model with no cost parts gets the engine's defaults (5 min first job, 4.7% failure).
  assert.equal(v.models[0].cost.failureChance, 0.047);
  assert.equal(v.models[0].cost.firstJobSeconds, 115);
  assert.equal(v.costInputs.switchCount, 158);
  assert.equal(v.holds[QWEN36], 1791039600);
  assert.equal(v.policy.minRunMinutes, 30);

  // Not a switch-rules reply (an older backend's 404 body, HTML, nothing).
  for (const bad of [
    null,
    'x',
    [],
    { error: 'Not found' },
    { available: 'yes' },
  ])
    assert.equal(S.readSwitchRules(bad), null);
  // The bare minimum: every field falls back.
  const bare = S.readSwitchRules({ available: false, reason: 'weird' });
  assert.equal(bare.reason, null);
  assert.equal(bare.mode, 'off');
  assert.deepEqual(bare.defaults, {});
  assert.equal(bare.revision, 0);
  assert.deepEqual(bare.rules, {});
  assert.deepEqual(bare.models, []);
  assert.deepEqual(bare.costInputs, S.DEFAULT_COST_INPUTS);
  assert.equal(bare.budget.voluntaryPerDay, 4);
  assert.equal(bare.policy.confirmationMinutes, 5);
  assert.equal(bare.canManage, true);
  // snake_case, models keyed by id, rules snapped to the grid, back <= switch, bad holds → 20.
  const snake = S.readSwitchRules({
    available: true,
    reason: 'autopilot',
    mode: 'custom',
    home: GEMMA,
    rules: {
      a: { allowed: true, switch_at: 1.33, back_below: 3, hold_minutes: 7 },
      b: { allowed: true, switchAt: 'x' },
      'bad id with spaces': { allowed: true, switchAt: 1 },
    },
    models: { a: { name: 'A', manager_point: { switch_at: 1.9 } }, b: 'junk' },
    cost: { tails: { busy: 100, quiet: 200 }, floor_usd_per_month: 22 },
  });
  assert.equal(snake.reason, 'autopilot');
  assert.equal(snake.mode, 'custom');
  assert.deepEqual(snake.rules, {
    a: { allowed: true, switchAt: 1.4, backBelow: 1.4, holdMinutes: 20 },
  });
  assert.deepEqual(
    snake.models.map((m) => m.id),
    ['a'],
  );
  assert.deepEqual(snake.models[0].managerPoint, {
    switchAt: 1.8,
    backBelow: 1.4,
    active: null,
  });
  assert.deepEqual(snake.costInputs.tails, { busy: 100, quiet: 200 });
  assert.equal(snake.costInputs.floorUsdPerMonth, 22);
});

test('reads the week: 10-minute medians per model, malformed rows left out', () => {
  assert.equal(S.readSwitchRulesWeek(null), null);
  assert.equal(S.readSwitchRulesWeek({ models: {} }), null);
  const w = S.readSwitchRulesWeek({
    from: 100,
    step: 600,
    models: { [GEMMA]: [0.1, null, -1, 'x', 2], bad: 'x', 'no spaces ok': [1] },
  });
  assert.deepEqual(w, {
    from: 100,
    step: 600,
    models: { [GEMMA]: [0.1, null, null, null, 2] },
    own: {},
  });
  // This Mac's own hours: [hour, paid USD, warm hours]; bad rows and models left out.
  const o = S.readSwitchRulesWeek({
    from: 100,
    models: {},
    own: { [GEMMA]: [[3600, 0.02, 1], [7200, -1, 1], [10800, 0.01, 0], 'x'], bad: 'x' },
  });
  assert.deepEqual(o.own, { [GEMMA]: [[3600, 0.02, 1]] });
});

test('editing: the grid, back below never above the switch point, the save body', () => {
  assert.equal(S.STEPS.length, 20);
  assert.deepEqual([...S.HOLDS], [10, 15, 20, 30, 60]);
  assert.equal(S.DEFAULT_HOLD, 20);
  const r = S.editRule(
    { allowed: true, switchAt: 1.4, backBelow: 1, holdMinutes: 20 },
    { switchAt: 0.75 },
  );
  assert.equal(r.backBelow, 0.75);
  assert.equal(S.editRule(r, { holdMinutes: 5 }).holdMinutes, 20);
  assert.deepEqual(
    S.defaultRule({ managerPoint: { switchAt: 2, backBelow: 1.4 } }),
    {
      allowed: false,
      switchAt: 2,
      backBelow: 1.4,
      holdMinutes: 20,
    },
  );
  assert.deepEqual(S.defaultRule(null, 0.62), {
    allowed: false,
    switchAt: 0.75,
    backBelow: 0.6,
    holdMinutes: 20,
  });
  const view = S.readSwitchRules(FIXTURE);
  const draft = S.draftOf(view);
  assert.equal(S.draftChanged(view, draft), false);
  // An untouched default for a model with no rule isn't a change.
  draft.rules[QWEN35] = S.defaultRule(null);
  assert.equal(S.draftChanged(view, draft), false);
  draft.rules[QWEN35] = { ...draft.rules[QWEN35], allowed: true };
  assert.equal(S.draftChanged(view, draft), true);
  const body = S.saveRequest(view, { ...draft, mode: 'manager', home: GEMMA });
  assert.equal(body.action, 'save');
  assert.equal(body.expectedRevision, 3);
  assert.equal(body.mode, 'manager');
  assert.equal(body.home, undefined); // the Manager's home; no rules home since beta 58
  assert.deepEqual(Object.keys(body.rules), [QWEN38, QWEN35, QWEN36]);
  // Never more than 16; allowed rules first.
  const many = Object.fromEntries(
    Array.from({ length: 20 }, (_, i) => [
      `m${i}`,
      { allowed: i >= 15, switchAt: 1, backBelow: 0.75, holdMinutes: 20 },
    ]),
  );
  const capped = S.saveRequest(view, { mode: 'custom', home: null, rules: many });
  assert.equal(Object.keys(capped.rules).length, 16);
  assert.equal(Object.values(capped.rules).filter((x) => x.allowed).length, 5);
  assert.equal('home' in capped, false);
  // "Use the Manager's points": only models with a point, allowed, held 20 min.
  const points = S.managerPoints(view.models, view.rules);
  assert.deepEqual(points[QWEN38], {
    allowed: true,
    switchAt: 2,
    backBelow: 1.4,
    holdMinutes: 20,
  });
  assert.equal(points[QWEN36].allowed, false);
  assert.equal(S.ruleBlocker(view.models[0], GEMMA), 'The Manager runs this model.');
  assert.equal(
    S.ruleBlocker(view.models[3], GEMMA),
    'Not downloaded on this Mac.',
  );
  assert.equal(S.ruleBlocker(view.models[1], GEMMA), null);
});

test('the loaded-share discount is said wherever a discounted figure shows', () => {
  // The Demand tab shows loaded Macs' figures as they are; Switch rules discounts "switch to X
  // pays $Y" by the class's loaded share (BK Strategy Lab), and says so in plain words.
  const share = (x) =>
    S.curveFor(QWEN38, {
      ...VIEW,
      loaded: { firstHour: null, share: { 'M5 Pro|48': x } },
    }).share;
  assert.equal(
    S.loadedNote([share(0.35)]),
    'Adjusted for how often Macs like yours have it loaded (35% of the time)',
  );
  // Missing share: the existing label, as a sentence.
  const none = S.curveFor(QWEN38, VIEW).share;
  assert.equal(S.loadedNote([none]), 'Not yet adjusted for time unloaded');
  // Several curves (the curves view, the week summary): each model, the range of shares.
  assert.equal(
    S.loadedNote([share(0.35), share(0.35), null]),
    'Adjusted for how often Macs like yours have each model loaded (35% of the time)',
  );
  assert.equal(
    S.loadedNote([share(0.2), share(0.354)]),
    'Adjusted for how often Macs like yours have each model loaded (20–35% of the time)',
  );
  assert.equal(
    S.loadedNote([share(0.35), none]),
    'Adjusted for how often Macs like yours have each model loaded (35% of the time); others not yet adjusted for time unloaded',
  );
  assert.equal(S.loadedNote([share(0.004)]).includes('(1% of the time)'), true);
  assert.equal(S.loadedNote([null, undefined]), null);
  // Shown in the calculator, the curves view and the summary, beside the discounted figures.
  assert.match(
    read('components/dashboard/switch-rules-row.tsx'),
    /loadedNote\(\[curve\.share\]\)/,
  );
  assert.match(
    read('components/dashboard/switch-rules-curves.tsx'),
    /loadedNote\(all\.map\(\(id\) => curves\[id\]\?\.share\)\)/,
  );
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(page, /const shareNote = loadedNote\(/);
  assert.match(page, /switch-rules-share">\{shareNote\}\./);
});

test('pay curves: loaded-only network bins, the line stops where data stops, the loaded share', () => {
  const c = qwenCurve();
  assert.ok(c);
  assert.equal(c.who, 'like');
  // The card's class row (here the Sep 30–Oct 8 table) comes before the poll's bins (1.61).
  assert.equal(c.from, 'table');
  // Bins [0, 0.1) up to [1, 1.5) with data: the line ends at 1.5.
  assert.equal(c.top, 1.5);
  assert.equal(S.payAt(c, 2), null);
  assert.equal(S.payAt(c, 1.6), null);
  assert.ok(S.payAt(c, 1.25) > 0.16);
  assert.equal(S.payAtClamped(c, 3), S.payAt(c, 1.5));
  assert.deepEqual(c.share, { share: 1, adjusted: false, label: S.UNADJUSTED });
  // A class share (b52-loaded-only-pay's view.loaded.share) scales every figure.
  const half = qwenCurve({
    ...VIEW,
    loaded: { firstHour: null, share: { 'M5 Pro|48': 0.5 } },
  });
  assert.deepEqual(half.share, { share: 0.5, adjusted: true, label: null });
  assert.ok(Math.abs(S.payAt(half, 1.25) - S.payAt(c, 1.25) / 2) < 1e-12);
  // Other spellings: per model, or one number.
  assert.equal(
    S.loadedShareFor(
      { ...VIEW, models: [{ id: QWEN38, loaded_share: 0.8 }] },
      QWEN38,
    ).share,
    0.8,
  );
  assert.equal(
    S.loadedShareFor({ ...VIEW, loadedShare: 0.7 }, QWEN38).share,
    0.7,
  );
  assert.equal(
    S.loadedShareFor({ ...VIEW, loadedShare: 1.7 }, QWEN38).adjusted,
    false,
  );
  // A model with no network data at all: no curve, no guesses.
  assert.equal(S.curveFor('no-such-model', VIEW), null);
  // A model no class row has is rough: Bonsai 27B has no row in the Oct 25–Oct 26 table (no pay data
  // since the tiny-request flood stopped), so it reads the poll's all-Macs figure.
  const q9 = S.curveFor('ternary-bonsai-2-27b', VIEW);
  assert.deepEqual([q9.who, q9.cls, q9.rough], ['all', null, true]);
});

test('crossing, zones on the pay zones’ one yardstick, and payback against home’s usual pay', () => {
  const c = qwenCurve();
  const T = 0.0845;
  const cross = S.crossing(c, T);
  assert.ok(cross > 0.3 && cross < 0.6, String(cross));
  assert.ok(S.payAt(c, cross) >= T);
  assert.ok(S.payAt(c, cross - 0.01) < T);
  assert.equal(S.crossing(c, 1), null); // never pays $1/h
  // Zones read Model demand's levels (lib/pay-zones.ts yardstickLevels), never home's usual.
  const L = { fair: T / 2, good: T, great: 2 * T };
  const z = S.curveZones(c, L);
  assert.equal(z.kind, 'zones');
  assert.equal(z.fair, S.crossing(c, L.fair));
  assert.equal(z.good, cross);
  assert.equal(z.great, S.crossing(c, L.great));
  assert.equal(z.top, 1.5);
  assert.equal(S.curveZones(null, L).kind, 'none');
  assert.equal(S.curveZones(c, null).kind, 'none'); // no yardstick yet: no zones
  assert.equal(S.zoneNow(c, L, 1.25), 'good'); // $0.1669/h: just under great (2 x $0.0845)
  assert.equal(S.zoneNow(c, L, 0.05), 'quiet');
  assert.equal(S.zoneNow(c, null, 1.25), null);
  // Other levels, other zones: this Mac's own hours (p50 / p75 / p90) move the edges.
  const own = { fair: 0.065268, good: 0.111975, great: 0.146507 };
  assert.equal(S.curveZones(c, own).good, S.crossing(c, own.good));
  assert.notEqual(S.curveZones(c, own).good, z.good);
  assert.equal(S.paybackMinutes(0.06, 0.06), 60);
  assert.equal(S.paybackMinutes(0.06, 0), null);
  // Home's usual: its curve over the week, else at its usual demand, else the class typical.
  const g = S.curveFor(GEMMA, VIEW);
  const week = Array.from({ length: 1008 }, (_, i) => (i % 2 ? 0.3 : 0.6));
  const u = S.homeUsual(g, week, null, VIEW, GEMMA);
  assert.equal(u.basis, 'week');
  assert.ok(
    Math.abs(u.usd - (S.payAtClamped(g, 0.3) + S.payAtClamped(g, 0.6)) / 2) <
      1e-12,
  );
  assert.equal(S.homeUsual(g, null, 0.42, VIEW, GEMMA).basis, 'hour');
  const typical = S.homeUsual(null, null, null, VIEW, GEMMA);
  assert.equal(typical.basis, 'typical');
  assert.ok(typical.usd > 0.002 && typical.usd < 0.02); // M5 Pro 48 GB Gemma typical: $0.0058/h (Oct 25–Oct 26)
  assert.equal(S.homeUsual(null, null, null, VIEW, QWEN38), null);
});

// Generated from native/excursions.switch_cost (beta51 ced7def) with these inputs:
//   switch_cost(model, pay, homePay, cost.failureChance, memory, home, dead={model: firstJob,
//   home: homeFirstJob}, p_home=0.01, tail={model: cost.tails.busy, home: inputs.tails.busy})
const COST_CASES = [
  [
    QWEN38,
    0.1901,
    0.0845,
    [300, 5, 0.047, 225],
    [115, 5, 0.01, 16, 225],
    0.0632029843,
  ],
  [
    QWEN36,
    0.0703,
    0.0845,
    [732, 5, 0.25, 375],
    [115, 5, 0.01, 16, 375],
    0.0538845093,
  ],
  [
    GPTOSS,
    0.0324,
    0.0845,
    [212, 5, 0.01, 225],
    [115, 5, 0.01, 16, 375],
    0.0291999259,
  ],
  [
    QWEN35,
    0.1855,
    0.12,
    [300, 5, 0.047, 375],
    [300, 5, 0.01, 18, 225],
    0.083146,
  ],
  [
    'nvidia-nemotron-3.5-lightning',
    0,
    0.05,
    [300, 5, 0.047, 375],
    [90, 5, 0.01, 10, 375],
    0.0134860648,
  ],
];

test('the round-trip cost is the engine’s: excursions.switch_cost for the same inputs', () => {
  for (const [model, pay, homePay, c, h, total] of COST_CASES) {
    const cost = {
      ...S.DEFAULT_COST,
      firstJobSeconds: c[0],
      rampMinutes: c[1],
      failureChance: c[2],
      tails: { busy: c[3], quiet: c[3] },
    };
    const inputs = {
      ...S.DEFAULT_COST_INPUTS,
      homeFirstJobSeconds: h[0],
      homeRampMinutes: h[1],
      homeFailureChance: h[2],
      floorUsdPerMonth: h[3],
      tails: { busy: h[4], quiet: h[4] },
    };
    const b = S.costFor(cost, inputs, {
      pay,
      homePay,
      pressure: 1,
      homePressure: 1,
    });
    assert.ok(
      Math.abs(b.total - total) < 1e-9,
      `${model}: ${b.total} vs ${total}`,
    );
    assert.ok(Math.abs(b.go + b.back + b.base + b.fail - b.total) < 1e-12);
  }
  // The demand band picks the tail: busy from 0.5.
  const quiet = S.costFor(S.DEFAULT_COST, S.DEFAULT_COST_INPUTS, {
    pay: 0.1,
    homePay: 0.08,
    pressure: 0.3,
    homePressure: 0.3,
  });
  const busy = S.costFor(S.DEFAULT_COST, S.DEFAULT_COST_INPUTS, {
    pay: 0.1,
    homePay: 0.08,
    pressure: 0.6,
    homePressure: 0.6,
  });
  assert.equal(quiet.band, 'quiet');
  assert.equal(busy.band, 'busy');
  assert.equal(quiet.goMinutes, (300 + 375) / 60 + 5);
  assert.equal(busy.goMinutes, (300 + 225) / 60 + 5);
  // The engine's shared fixture (switch_cost_parts), once the engine branch is merged.
  const shared = new URL('native/switch_rules_cost_fixture.json', root);
  assert.ok(fs.existsSync(shared), 'native/switch_rules_cost_fixture.json');
  const fixture = JSON.parse(fs.readFileSync(shared, 'utf8'));
  const cases = Array.isArray(fixture) ? fixture : (fixture.cases ?? []);
  assert.ok(cases.length > 0);
  for (const c of cases) {
    const b = S.costFor(
      { ...S.DEFAULT_COST, ...c.cost },
      { ...S.DEFAULT_COST_INPUTS, ...c.costInputs },
      c.at,
    );
    const keys = Object.keys(c.expected);
    assert.ok(keys.includes('total'), c.name);
    for (const k of keys)
      if (typeof c.expected[k] === 'number')
        assert.ok(
          Math.abs(b[k] - c.expected[k]) < 1e-9,
          `${c.name}: ${k} ${b[k]} vs ${c.expected[k]}`,
        );
      else assert.equal(b[k], c.expected[k], `${c.name}: ${k}`);
  }
});

/** A deterministic week like the mockup's: a daily swing, drift and bursts. */
function series(usual, seed, burst = 0.02) {
  let s = seed * 7919;
  const r = () => {
    s = (s * 1664525 + 1013904223) % 4294967296;
    return s / 4294967296;
  };
  const out = [];
  let drift = 0,
    left = 0,
    mult = 1;
  for (let i = 0; i < 1008; i++) {
    const h = (i / 6) % 24;
    const daily = 1 + 0.6 * Math.sin((2 * Math.PI * (h - 9)) / 24);
    drift = drift * 0.9 + (r() - 0.5) * 0.35;
    if (left > 0) left--;
    else if (r() < burst) {
      left = 2 + Math.floor(r() * 9);
      mult = 2.5 + r() * 5;
    }
    out.push(usual * daily * Math.exp(drift) * (left > 0 ? mult : 1));
  }
  return out;
}
const UTC_HOUR = (at) => new Date(at * 1000).getUTCHours();
const UTC_DAY = (at) => new Date(at * 1000).toISOString().slice(0, 10);
const FROM = 1790380800; // a Saturday, 00:00 UTC

function context({ models, curves, policy, budget, managerModels = [], cost }) {
  return S.replayContext({
    home: GEMMA,
    week: { from: FROM, step: 600, models },
    curves,
    cost: cost ?? (() => 0.05),
    policy: policy ?? {
      minRunMinutes: 30,
      maxSwitchesPerDay: 12,
      confirmationMinutes: 5,
    },
    budget: budget ?? { voluntaryPerDay: 4, perHour: 3, usedToday: 0 },
    managerModels,
    hourOf: UTC_HOUR,
    dayKey: UTC_DAY,
  });
}
/** A flat curve: pay = usd at any demand up to 4. */
const flat = (model, usd) => ({
  model,
  points: [
    [0, usd],
    [4, usd],
  ],
  ranges: [null, null],
  top: 4,
  who: 'like',
  cls: 'M5 Pro|48',
  from: 'poll',
  rough: false,
  share: { share: 1, adjusted: false, label: S.UNADJUSTED },
});
const constant = (v) => Array.from({ length: 1008 }, () => v);

test('replay: the hold plus the final check, the way back, costs taken off', () => {
  // Qwen demand jumps to 2 for 6 windows (an hour) at window 100, then drops to 0.2.
  const q = constant(0.2);
  for (let i = 100; i < 106; i++) q[i] = 2;
  const ctx = context({
    models: { [GEMMA]: constant(0.5), [QWEN38]: q },
    curves: { [GEMMA]: flat(GEMMA, 0.06), [QWEN38]: flat(QWEN38, 0.3) },
  });
  const stay = S.replay(ctx, []);
  assert.equal(stay.trips, 0);
  assert.ok(Math.abs(stay.total - (1008 * 0.06) / 6) < 1e-9);
  // Hold 20 min = 2 windows: armed at the end of window 101, moved from 102 (the 5-minute
  // check), back when demand is under 1 from 10 min after the move: window 106.
  const r = S.replay(ctx, [
    { model: QWEN38, switchAt: 1.4, backBelow: 1, holdMinutes: 20 },
  ]);
  assert.equal(r.trips, 1);
  assert.equal(r.ruleTrips, 1);
  assert.equal(r.switched[101], 1);
  assert.equal(r.label[101], GEMMA);
  assert.equal(r.label[102], QWEN38);
  assert.equal(r.label[106], QWEN38);
  assert.equal(r.label[107], GEMMA);
  assert.equal(r.awayWindows, 5);
  assert.deepEqual(r.stays, [50]);
  assert.ok(Math.abs(r.cost - 0.05) < 1e-12);
  assert.ok(
    Math.abs(r.total - (stay.total + (5 * (0.3 - 0.06)) / 6 - 0.05)) < 1e-9,
  );
  assert.ok(Math.abs(r.byDay.reduce((a, b) => a + b, 0) - r.total) < 1e-9);
  // A 60-minute hold needs all six windows: armed at 105, moved at 106, back at 107.
  const long = S.replay(ctx, [
    { model: QWEN38, switchAt: 1.4, backBelow: 1, holdMinutes: 60 },
  ]);
  assert.equal(long.trips, 1);
  assert.equal(long.label[105], GEMMA);
  assert.equal(long.label[106], QWEN38);
  // Never reaches 2.5: never moves.
  assert.equal(
    S.replay(ctx, [
      { model: QWEN38, switchAt: 2.5, backBelow: 1, holdMinutes: 10 },
    ]).trips,
    0,
  );
  // simulateRule: the same trip against staying home.
  const sim = S.simulateRule(ctx, {
    model: QWEN38,
    switchAt: 1.4,
    backBelow: 1,
    holdMinutes: 20,
  });
  assert.equal(sim.trips, 1);
  assert.ok(Math.abs(sim.net - (r.total - stay.total)) < 1e-12);
  assert.equal(sim.avgStayMinutes, 50);
});

test('replay: the daily trip budget and the minimum run between switches', () => {
  // Demand flips every 3 windows all week: a rule with a close back point would thrash.
  const q = Array.from({ length: 1008 }, (_, i) =>
    Math.floor(i / 3) % 2 ? 2 : 0.2,
  );
  const ctx = context({
    models: { [GEMMA]: constant(0.5), [QWEN38]: q },
    curves: { [GEMMA]: flat(GEMMA, 0.06), [QWEN38]: flat(QWEN38, 0.3) },
  });
  const r = S.replay(ctx, [
    { model: QWEN38, switchAt: 1.4, backBelow: 1.2, holdMinutes: 10 },
  ]);
  assert.ok(r.tripsByDay.every((t) => t <= 4));
  assert.equal(r.trips, 4 * 7);
  assert.ok(r.refusedByDay.some((x) => x > 0));
  // A tighter switch limit: 12 switches a day is 6 round trips, but the restart budget says 4;
  // 4 switches a day is 2.
  const two = context({
    models: { [GEMMA]: constant(0.5), [QWEN38]: q },
    curves: { [GEMMA]: flat(GEMMA, 0.06), [QWEN38]: flat(QWEN38, 0.3) },
    policy: { minRunMinutes: 30, maxSwitchesPerDay: 4, confirmationMinutes: 5 },
  });
  assert.equal(two.tripsPerDay, 2);
  // Minimum run: no new trip within 30 min (3 windows) of the last switch.
  const r2 = S.replay(ctx, [
    { model: QWEN38, switchAt: 1.4, backBelow: 1.2, holdMinutes: 10 },
  ]);
  const starts = [...r2.switched.keys()].filter((i) => r2.switched[i]);
  const backs = [];
  for (let i = 1; i < 1008; i++)
    if (r2.label[i] === GEMMA && r2.label[i - 1] === QWEN38) backs.push(i - 1);
  for (const s of starts) {
    const lastBack = backs.filter((b) => b < s).at(-1);
    if (lastBack != null)
      assert.ok(s - lastBack >= 3, `${s} after ${lastBack}`);
  }
  const sim = S.simulateRule(ctx, {
    model: QWEN38,
    switchAt: 1.4,
    backBelow: 1.2,
    holdMinutes: 10,
  });
  assert.ok(sim.wantedMax > 4);
});

test('replay: the Manager’s spike-lane approximation, and lane order with rules first', () => {
  // Qwen usually 0.2; a spike to 1.5 (7.5x usual) for 8 windows at 300. Pay 0.3 vs home 0.06.
  const q = constant(0.2);
  for (let i = 300; i < 308; i++) q[i] = 1.5;
  const models = { [GEMMA]: constant(0.5), [QWEN38]: q };
  const curves = { [GEMMA]: flat(GEMMA, 0.06), [QWEN38]: flat(QWEN38, 0.3) };
  const ctx = context({ models, curves, managerModels: [QWEN38] });
  const m = S.replay(ctx, [], true);
  // Two windows of spike (300, 301), moved at 302; it stays at least 30 min (3 windows) and goes
  // home once demand is under 0.4: window 308.
  assert.equal(m.managerTrips, 1);
  assert.equal(m.label[301], GEMMA);
  assert.equal(m.label[302], QWEN38);
  assert.equal(m.label[308], QWEN38);
  assert.equal(m.label[309], GEMMA);
  // Pay only 1.5x home: the Manager doesn't move.
  const cheap = context({
    models,
    curves: { [GEMMA]: flat(GEMMA, 0.2), [QWEN38]: flat(QWEN38, 0.3) },
    managerModels: [QWEN38],
  });
  assert.equal(S.replay(cheap, [], true).trips, 0);
  // Both lanes armed: the rule goes first (Manager + my rules).
  const both = S.replay(
    ctx,
    [{ model: QWEN38, switchAt: 1, backBelow: 0.75, holdMinutes: 10 }],
    true,
  );
  assert.equal(both.ruleTrips, 1);
  assert.equal(both.managerTrips, 0);
  assert.equal(both.label[301], QWEN38); // armed at 300 (10-min hold), moved at 301
  // The strip: setup, Manager alone, staying home.
  const sum = S.summary(
    ctx,
    [{ model: QWEN38, switchAt: 1, backBelow: 0.75, holdMinutes: 10 }],
    'custom',
    'Gemma 4',
  );
  assert.ok(
    Math.abs(sum.setupNet - (sum.setup.total - sum.stay.total)) < 1e-12,
  );
  assert.ok(
    Math.abs(sum.managerNet - (sum.manager.total - sum.stay.total)) < 1e-12,
  );
  assert.equal(sum.manager.managerTrips, 1);
  // A setup that loses to staying home says so.
  const losing = S.summary(
    context({
      models,
      curves: { [GEMMA]: flat(GEMMA, 0.06), [QWEN38]: flat(QWEN38, 0.01) },
    }),
    [{ model: QWEN38, switchAt: 1, backBelow: 0.75, holdMinutes: 10 }],
    'custom',
    'Gemma 4',
    false,
  );
  assert.match(losing.warning, /less than staying on Gemma 4 last week\.$/);
});

test('every warning: plain sentences with real numbers, at most one fix, never blocking', () => {
  const T = 0.0845;
  const c = qwenCurve();
  const base = {
    name: 'Qwen 3.8',
    home: 'Gemma 4',
    curve: c,
    homeUsd: T,
    cost: 0.063,
    sim: {
      trips: 2,
      awayHours: 3,
      avgStayMinutes: 90,
      net: 0.05,
      wantedMax: 2,
    },
    managerPoint: { switchAt: 2, backBelow: 1.4 },
    failureChance: 0.047,
    tripsPerDay: 4,
  };
  const rule = (switchAt, backBelow = 0.5, holdMinutes = 20) => ({
    allowed: true,
    switchAt,
    backBelow,
    holdMinutes,
  });
  const codes = (w) => w.map((x) => x.code).sort();
  // At 0.25 it pays less than Gemma; the fix is where it starts beating it.
  let w = S.warningsFor({ ...base, rule: rule(0.25, 0.2) });
  const less = w.find((x) => x.code === 'pays-less');
  assert.match(
    less.text,
    // Redesign pass 2: Control's rates read in cents per hour.
    /^At Load 0\.25 Qwen 3\.8 earns about \d+(?:\.\d)?¢\/h, less than Gemma 4’s usual 8\.5¢\/h/,
  );
  assert.match(less.fix.label, /^Use 0\.\d+$/);
  assert.ok(less.fix.patch.switchAt > 0.25);
  // Never beats home: Turn off.
  w = S.warningsFor({ ...base, rule: rule(1), homeUsd: 1 });
  assert.deepEqual(w.find((x) => x.code === 'pays-less').fix, {
    label: 'Turn off',
    patch: { allowed: false },
  });
  // Beyond the data: no figure, no guess.
  w = S.warningsFor({ ...base, rule: rule(2.5) });
  // One line, the explanation behind ⓘ (BK Onboarding review, Oct 6).
  assert.equal(
    w.find((x) => x.code === 'beyond-data').text,
    'No pay data above 1.5 yet',
  );
  assert.match(
    w.find((x) => x.code === 'beyond-data').info,
    /^No pay data for Qwen 3\.8 above 1\.5 yet, so BloomGauge can’t say what it earns at Load 2\.5/,
  );
  // Slow payback: a small gain over a big cost.
  w = S.warningsFor({ ...base, rule: rule(0.6), cost: 0.2 });
  assert.match(
    w.find((x) => x.code === 'slow-payback').text,
    /to earn back its \$0\.20 cost/,
  );
  // Short stays: last week's trips ended before paying back; hold 20 min is the fix.
  w = S.warningsFor({
    ...base,
    rule: rule(1.4, 1, 10),
    sim: { ...base.sim, avgStayMinutes: 12 },
    cost: 0.2,
  });
  const short = w.find((x) => x.code === 'short-stays');
  assert.deepEqual(short.fix, {
    label: 'Hold 20 min',
    patch: { holdMinutes: 20 },
  });
  // Back point a step under the switch point, 8+ trips: back below 3 steps lower.
  w = S.warningsFor({
    ...base,
    rule: rule(1.4, 1.2),
    sim: { ...base.sim, trips: 9 },
  });
  assert.deepEqual(w.find((x) => x.code === 'close-back').fix, {
    label: 'Back below 0.9',
    patch: { backBelow: 0.9 },
  });
  // Replay net negative.
  w = S.warningsFor({
    ...base,
    rule: rule(1.4, 1),
    sim: { ...base.sim, net: -0.04 },
  });
  assert.match(
    w.find((x) => x.code === 'replay-loses').text,
    /^Replaying last week, this rule would have earned \$0\.040 less than staying on Gemma 4\.$/,
  );
  // Restart limit, few Macs, below the Manager's bar, a large first load.
  w = S.warningsFor({
    ...base,
    rule: rule(1.4, 1),
    curve: { ...c, rough: true, who: 'all' },
    sim: { ...base.sim, wantedMax: 6 },
    failureChance: 0.25,
  });
  assert.deepEqual(codes(w), [
    'below-manager',
    'few-macs',
    'large-first-load',
    'restart-limit',
  ]);
  assert.match(
    w.find((x) => x.code === 'below-manager').text,
    /^The Manager only leaves Gemma 4 for Qwen 3\.8 when it pays 2\.0× what runs, from Load 2 today\./,
  );
  assert.match(
    w.find((x) => x.code === 'large-first-load').text,
    /fails about 25% of the time/,
  );
  // Every warning at most one fix; no Terminal, no commands.
  for (const x of [...w, less, short]) {
    assert.ok(!/Terminal|darkbloom /.test(x.text));
    assert.ok(!x.fix || typeof x.fix.label === 'string');
  }
});

test('words: money, levels, short names, lock reasons', () => {
  assert.equal(S.usd(0.13), '$0.13');
  assert.equal(S.usd(0.0632), '$0.063');
  assert.equal(S.usd(0.0042), '$0.0042');
  assert.equal(S.signed(-0.05), '−$0.050');
  assert.equal(S.level(1.4), '1.4');
  assert.equal(S.level(0.25), '0.25');
  assert.equal(S.shortName('Gemma 4 26B'), 'Gemma 4');
  assert.equal(S.shortName('Qwen 3.8 27B'), 'Qwen 3.8');
  assert.equal(S.shortName('GPT-OSS 20B'), 'GPT-OSS');
  assert.equal(S.shortName('Qwen 3.6 35B A3B VL MTP'), 'Qwen 3.6');
  const l = S.labels([
    { id: 'a', name: 'Qwen 3.5 35B A3B' },
    { id: 'b', name: 'Qwen 3.5 9B' },
    { id: QWEN38, name: null },
  ]);
  // One name per model (glossary): the size stays, so the two Qwen 3.5s never look alike.
  assert.equal(l.short('a'), 'Qwen 3.5 35B A3B');
  assert.equal(l.short('b'), 'Qwen 3.5 9B');
  assert.equal(l.short(QWEN38), l.full(QWEN38));
  assert.match(l.short(QWEN38), /^Qwen 3\.8 27B/);
  const spaced = S.labels([
    { id: 'Qwen3.5-9B', name: 'Qwen 3.5 9B' },
    { id: 'qwen3.5-35b-a3b', name: 'Qwen3.5 35B A3B' },
  ]);
  assert.notEqual(
    spaced.short('Qwen3.5-9B').replace(/\s/g, ''),
    spaced.short('qwen3.5-35b-a3b').replace(/\s/g, ''),
  );
  for (const reason of [
    'off',
    'autopilot',
    'many-models',
    'legacy',
    'pinned',
    'trial',
    'setup-preview',
  ]) {
    const t = S.lockText(reason, 'Gemma 4');
    assert.ok(t.length > 20 && !/Terminal|darkbloom /.test(t), reason);
  }
  assert.equal(S.lockText(null, 'Gemma 4'), '');
  // Any Autopilot phase: "on", never "choosing" (in Darkbloom's test it moves no models).
  assert.match(S.lockText('autopilot', 'Gemma 4'), /^Darkbloom Autopilot is on for this Mac, so your rules wait\./);
  assert.equal(S.MODE_TEXT, undefined); // beta 58: the buttons' names are the modes' names
});

test('the rules picker reads Off, Custom rules; an older Standard save reads as Off', () => {
  // 1.62 polish 19 (Andrew) named the Manager's default rules Standard; Standard went with the
  // home model in 1.66 (native/switch_rules.py repaired reads 'manager' as 'off').
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(page, /\['off', 'Off'\],\s*\['custom', 'Custom rules'\],/);
  assert.doesNotMatch(page, /\['manager', '(Manager|Standard)'\]|Use the Manager\b|Use standard rules/);
  assert.equal(S.readSwitchRules({ ...FIXTURE, mode: 'manager' }).mode, 'off');
  for (const file of ['lib/guide-content.ts', 'lib/tour-content.ts', 'components/dashboard/tour-screens.tsx'])
    assert.doesNotMatch(read(file), /Manager uses its defaults|Manager: the app’s|Choosing Manager or Custom|>\s*Manager\s*<\/span>/, file);
  assert.match(read('native/switch_rules.py'), /'Choose Off or Custom rules\.'/);
});

test('the week replays fast enough to follow a slider (16 models x 1008 windows)', () => {
  const ids = Array.from({ length: 16 }, (_, i) => `model-${i}`);
  const models = { [GEMMA]: series(0.42, 5, 0.01) };
  const curves = { [GEMMA]: S.curveFor(GEMMA, VIEW) };
  ids.forEach((id, i) => {
    models[id] = series(0.1 + i * 0.05, 11 + i);
    curves[id] = flat(id, 0.05 + i * 0.01);
  });
  const ctx = context({ models, curves, managerModels: ids });
  const rules = ids.map((model, i) => ({
    model,
    switchAt: S.STEPS[8 + (i % 8)],
    backBelow: S.STEPS[5 + (i % 5)],
    holdMinutes: 20,
  }));
  const t0 = performance.now();
  S.summary(ctx, rules, 'both', 'Gemma 4');
  const stay = S.replay(ctx, []);
  S.simulateRule(ctx, rules[3], stay);
  const ms = performance.now() - t0;
  // One slider move recomputes the strip (3 replays) and that row's own replay.
  assert.ok(ms < 50, `${ms.toFixed(1)} ms`);
});

test('wired in: navigation, feature counts, the Manager card and the API paths', () => {
  const nav = read('components/dashboard/app-navigation.tsx');
  // Beta 56: Control › Manager Switching Rules (the old Switch rules + Manage).
  assert.match(nav, /\['rule', 'Manager Switching Rules'\]/);
  assert.match(
    nav,
    /\['now', 'Now'\],\s*\['rule', 'Manager Switching Rules'\],/,
  );
  assert.equal(featureScreens.rule, 'screen.models.rule');
  assert.ok(featureActions.includes('action.switch_rules_saved'));
  assert.ok(featureActions.includes('action.switch_rules_mode'));
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(page, /countFeature\('action\.switch_rules_saved'\)/);
  assert.match(page, /countFeature\('action\.switch_rules_mode'\)/);
  assert.match(page, /'X-Bloom-Action': SWITCH_RULES_ACTION/);
  assert.equal(S.SWITCH_RULES_ACTION, 'switch-rules');
  assert.equal(S.SWITCH_RULES_PATH, '/api/switch-rules');
  assert.equal(S.SWITCH_RULES_WEEK_PATH, '/api/switch-rules/week');
  const tab = read('components/dashboard/optimizer-tab.tsx');
  assert.match(tab, /<AppScreen name="rule">/);
  // The demand card and the rules page draw the same bar.
  assert.match(
    read('components/dashboard/demand-glance.tsx'),
    /from '\.\/pay-zone-bar'/,
  );
  assert.match(
    page + read('components/dashboard/switch-rules-row.tsx'),
    /from '\.\/pay-zone-bar'/,
  );
});

test('the Manager card: a rule trip’s title, End trip, and who decides', async () => {
  const M = await import('./optimizer-manager.ts');
  const { endExcursionRequest } = await import('./optimizer-control.ts');
  const label = (id) =>
    id === QWEN38 ? 'Qwen 3.8' : id === GEMMA ? 'Gemma 4' : id;
  const raw = {
    strategy: 'manager',
    active: true,
    home: { model: GEMMA, source: 'history' },
    excursion: {
      target: QWEN38,
      from: GEMMA,
      kind: 'rule',
      startedAt: 1791036000,
      evidence: { switchAt: 1.4, backBelow: 1, holdMinutes: 20, windows: 4 },
    },
    rules: {
      mode: 'both',
      rules: { [QWEN38]: { allowed: true }, [QWEN36]: { allowed: false } },
    },
  };
  const view = M.readManager(raw);
  assert.deepEqual(view.excursion.rule, {
    switchAt: 1.4,
    backBelow: 1,
    holdMinutes: 20,
  });
  assert.equal(
    M.ruleTitle(view.excursion, label),
    'Your rule: Qwen 3.8 at 1.4, back below 1',
  );
  assert.deepEqual(M.ruleBanner(view, QWEN38, label), {
    title: 'Your rule: Qwen 3.8 at 1.4, back below 1',
    target: QWEN38,
    home: GEMMA,
    ending: false,
  });
  assert.equal(
    M.managerHeadline(view, QWEN38, label).title,
    'Your rule: Qwen 3.8 at 1.4, back below 1',
  );
  // Not a rule trip, or another model serving: no banner.
  assert.equal(
    M.ruleBanner(
      { ...view, excursion: { ...view.excursion, kind: 'spike' } },
      QWEN38,
    ),
    null,
  );
  assert.equal(M.ruleBanner(view, GEMMA), null);
  // An older backend: no rule numbers, still a plain title.
  assert.equal(
    M.ruleTitle({ ...view.excursion, rule: null }, label),
    'Your rule: Qwen 3.8',
  );
  // Once the trip is being ended the title says so (it kept reading as a running rule).
  const ended = { ...view.excursion, endReason: 'you ended it' };
  assert.equal(
    M.ruleTitle(ended, label),
    'Ending your rule’s trip to Qwen 3.8 · back to Gemma 4',
  );
  assert.equal(
    M.ruleTitle({ ...ended, from: null }, label),
    'Ending your rule’s trip to Qwen 3.8 · then back',
  );
  assert.equal(
    M.ruleBanner({ ...view, excursion: ended }, QWEN38, label).ending,
    true,
  );
  // The 3-second summary keeps the rule from the full view.
  const merged = M.withSummary(
    view,
    M.readManagerSummary({
      at: 1791036100,
      active: true,
      home: GEMMA,
      excursion: { target: QWEN38, kind: 'rule', startedAt: 1791036000 },
      rules: { mode: 'mine', allowed: 2 },
    }),
  );
  assert.deepEqual(merged.excursion.rule, view.excursion.rule);
  assert.deepEqual(merged.rules, { mode: 'mine', allowed: 2 });
  // Who decides, in the Optimizer card's words.
  assert.deepEqual(view.rules, { mode: 'both', allowed: 1 });
  assert.equal(
    M.rulesModeText(view.rules, 'Gemma 4'),
    'It also switches when your switch rule is met.',
  );
  assert.equal(
    M.rulesModeText({ mode: 'both', allowed: 3 }, 'Gemma 4'),
    'It also switches when one of your 3 switch rules is met.',
  );
  assert.equal(M.rulesModeText({ mode: 'both', allowed: 0 }, 'Gemma 4'), '');
  assert.match(
    M.rulesModeText({ mode: 'mine', allowed: 1 }, 'Gemma 4'),
    /^Only your switch rules move this Mac/,
  );
  assert.equal(M.rulesModeText(null, 'Gemma 4'), '');
  assert.equal(M.rulesModeText({ mode: 'manager', allowed: 7 }, 'Gemma 4'), '');
  assert.equal(M.rulesModeText({ mode: 'off', allowed: 0 }, 'Gemma 4'), '');
  assert.equal(M.readManager({ ...raw, rules: { mode: 'off', rules: 0, allowed: 0 } }).rules.mode, 'off');
  assert.equal(M.readManager({ ...raw, rules: undefined }).rules, null);
  // "End trip" is the control endpoint's end-excursion, a request ID and nothing else.
  const body = endExcursionRequest('7d2c2a9e-0d1f-4a35-9a5c-3f3e8d1f2b10');
  assert.deepEqual(Object.keys(body).sort(), ['action', 'requestId']);
  assert.equal(body.action, 'end-excursion');
  const control = read('components/dashboard/optimizer-control.tsx');
  assert.match(control, /endExcursionRequest\(crypto\.randomUUID\(\)\)/);
  assert.match(
    control,
    /The rule then waits 60 min\./,
  );
});

test('the demand-spike lane off in this build: no Manager trips, no Manager’s point, no 2× note', () => {
  // What a release build sends (the spike lane: deleted in 58).
  const off = S.readSwitchRules({
    ...FIXTURE,
    managerLanes: { spike: false, starved: true },
    models: FIXTURE.models.map((m) =>
      m.managerPoint
        ? { ...m, managerPoint: { ...m.managerPoint, active: false } }
        : m,
    ),
  });
  assert.deepEqual(off.managerLanes, { spike: false, starved: true });
  assert.equal(
    off.models.find((m) => m.id === QWEN38).managerPoint.active,
    false,
  );
  assert.equal(S.spikeLane(off), false);
  assert.equal(S.spikeLane(S.readSwitchRules(FIXTURE)), true);
  // Not said at all (an older engine): off, so nothing is invented.
  assert.equal(S.spikeLane(S.readSwitchRules({ available: true })), false);
  // …but a point that says it's active counts when the lanes aren't sent.
  assert.equal(
    S.spikeLane(S.readSwitchRules({ ...FIXTURE, managerLanes: undefined })),
    true,
  );
  // "Use the Manager's points" uses only active points.
  assert.deepEqual(S.managerPoints(off.models, off.rules), off.rules);
  // The replay: a spike the Manager would take with the lane on, none with it off.
  const q = constant(0.2);
  for (let i = 300; i < 308; i++) q[i] = 1.5;
  const ctx = context({
    models: { [GEMMA]: constant(0.5), [QWEN38]: q },
    curves: { [GEMMA]: flat(GEMMA, 0.06), [QWEN38]: flat(QWEN38, 0.3) },
    managerModels: [QWEN38],
  });
  const on = S.summary(ctx, [], 'both', 'Gemma 4', true);
  assert.equal(on.manager.managerTrips, 1);
  assert.equal(on.setup.managerTrips, 1);
  const none = S.summary(ctx, [], 'both', 'Gemma 4', false);
  assert.equal(none.manager.trips, 0);
  assert.equal(none.managerNet, 0);
  assert.equal(none.setup.managerTrips, 0); // nothing added to your own figure in 'both'
  const rule = { model: QWEN38, switchAt: 1, backBelow: 0.75, holdMinutes: 10 };
  const mine = S.summary(ctx, [rule], 'both', 'Gemma 4', false);
  assert.equal(mine.setup.ruleTrips, 1);
  assert.equal(mine.setup.managerTrips, 0);
  // The 2× note only when the lane runs.
  const base = {
    rule: { allowed: true, switchAt: 1.4, backBelow: 1, holdMinutes: 20 },
    name: 'Qwen 3.8',
    home: 'Gemma 4',
    curve: S.curveFor(QWEN38, VIEW),
    homeUsd: 0.0845,
    cost: 0.06,
    sim: null,
    mode: 'both',
    failureChance: 0.047,
    tripsPerDay: 4,
  };
  const has = (w) => w.some((x) => x.code === 'below-manager');
  assert.ok(
    has(
      S.warningsFor({
        ...base,
        managerPoint: { switchAt: 2, backBelow: 1.4, active: true },
      }),
    ),
  );
  assert.ok(
    !has(
      S.warningsFor({
        ...base,
        managerPoint: { switchAt: 2, backBelow: 1.4, active: false },
      }),
    ),
  );
  assert.ok(!has(S.warningsFor({ ...base, managerPoint: null })));
  // The page: with the lane off, no "Manager alone" row or week plan (it equals staying home);
  // it passes the lane to the replay, rows and points button.
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(
    page,
    /const managerLabel = spike \? 'Manager alone \(approximation\)' : null;/,
  );
  assert.match(page, /\{managerLabel && \(/);
  assert.doesNotMatch(page, /no demand-spike trips in this build/);
  assert.match(
    read('components/dashboard/switch-rules-week.tsx'),
    /\.\.\.\(managerLabel\s+\?/,
  );
  assert.match(page, /summary\(ctx, replayRules, mode, homeName, spike\)/);
  assert.match(page, /managerModels: spike/);
  // No points to use while the lane is off: the button is gone (polish 1.62).
  assert.doesNotMatch(page, /Use the Manager’s points|hasPoints/);
  assert.match(
    read('components/dashboard/switch-rules-row.tsx'),
    /managerPoint: spike \? model\.managerPoint : null/,
  );
});

test('why a model waits: the engine’s code and its words (whyText)', () => {
  const v = S.readSwitchRules(FIXTURE);
  const gpt = v.models.find((m) => m.id === GPTOSS);
  assert.equal(gpt.why, 'it isn’t downloaded on this Mac');
  assert.equal(gpt.whyCode, 'not downloaded');
  assert.equal(v.models[0].whyCode, 'home');
  // No whyText (an older engine): the code itself.
  const bare = S.readSwitchRules({
    available: true,
    models: [{ id: 'm', available: false, why: 'memory' }],
  });
  assert.equal(bare.models[0].why, 'memory');
  // A model that can't run says the engine's words as a sentence.
  const busy = S.readSwitchRules({
    available: true,
    models: [
      {
        id: 'm',
        downloaded: true,
        available: false,
        why: 'not available',
        whyText: 'it isn’t available to run now',
      },
    ],
  });
  assert.equal(
    S.ruleBlocker(busy.models[0], GEMMA),
    'It isn’t available to run now.',
  );
  assert.equal(S.sentence('done.'), 'Done.');
});

test('switch rules that couldn’t start, and the view-only note only on a phone that can’t change them', () => {
  // switch_rules.unavailable(): no costs, budget or policy; canManage false.
  const v = S.readSwitchRules({
    available: false,
    reason: 'unavailable',
    reasonText: null,
    saved: false,
    mode: 'both',
    rules: {},
    models: [],
    costInputs: null,
    budget: null,
    policy: null,
    trip: null,
    holds: {},
    managerLanes: null,
    canManage: false,
    remote: false,
    at: 1791036000,
  });
  assert.equal(v.reason, 'unavailable');
  assert.equal(v.canManage, false);
  assert.deepEqual(v.costInputs, S.DEFAULT_COST_INPUTS);
  assert.equal(
    S.lockText('unavailable', 'Gemma 4'),
    'Manager Switching Rules couldn’t start in BloomGauge on this Mac. Restart BloomGauge to try again.',
  );
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(page, /\{view\.remote && !view\.canManage && \(/);
  assert.match(page, /intervalMs: 30000,/);
});

test('a rule trip already on its way home has no End trip', () => {
  const live = S.readSwitchRules({
    ...FIXTURE,
    trip: {
      model: QWEN38,
      from: GEMMA,
      startedAt: 1791036000,
      switchAt: 1.4,
      backBelow: 1,
      holdMinutes: 20,
      endReason: null,
      endCode: null,
    },
  });
  assert.equal(live.trip.home, GEMMA);
  assert.equal(S.tripEnding(live.trip), false);
  const ending = S.readSwitchRules({
    ...FIXTURE,
    trip: {
      model: QWEN38,
      home: GEMMA,
      startedAt: 1791036000,
      endReason: 'Demand stayed below 1 for 10 min.',
      endCode: 'rule-back',
    },
  });
  assert.equal(S.tripEnding(ending.trip), true);
  assert.equal(ending.trip.endCode, 'rule-back');
  assert.equal(S.tripEnding(null), false);
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(page, /\{tripEnding\(trip\) \? null : goBack === 'ask' \? \(/);
  assert.match(page, /On its way back to \$\{homeName\}/);
});

test('saving keeps a rule for the model the Manager’s home moved onto, and says which rules don’t fit', () => {
  const view = S.readSwitchRules(FIXTURE);
  // The Manager's home moved onto Qwen 3.8 (Manager + my rules): its saved rule stays.
  const draft = S.draftOf(view);
  const body = S.saveRequest(view, draft, QWEN38);
  assert.deepEqual(body.rules[QWEN38], view.rules[QWEN38]);
  assert.equal('home' in body, false);
  // Past 16: allowed rules first, and the rest named.
  const rules = Object.fromEntries(
    Array.from({ length: 18 }, (_, i) => [
      `m${String(i).padStart(2, '0')}`,
      { allowed: i < 3, switchAt: 1, backBelow: 0.75, holdMinutes: 20 },
    ]),
  );
  const { kept, cut } = S.rulesToSave({ mode: 'both', home: null, rules });
  assert.equal(kept.length, 16);
  assert.deepEqual(
    kept.slice(0, 3).map(([id]) => id),
    ['m00', 'm01', 'm02'],
  );
  assert.deepEqual(cut, ['m16', 'm17']);
  assert.deepEqual(
    Object.keys(
      S.saveRequest(view, { mode: 'both', home: null, rules }, null).rules,
    ),
    kept.map(([id]) => id),
  );
  assert.deepEqual(S.rulesToSave(draft).cut, []);
  assert.match(
    read('components/dashboard/switch-rules.tsx'),
    /BloomGauge keeps at most \{MAX_RULES\} rules/,
  );
});

test('copy: a failed load’s minutes and home’s first job come from this Mac’s figures', () => {
  const w = S.warningsFor({
    rule: { allowed: true, switchAt: 0.25, backBelow: 0.2, holdMinutes: 20 },
    name: 'Qwen 3.6',
    home: 'Gemma 4',
    curve: S.curveFor(QWEN36, VIEW),
    homeUsd: 0.0845,
    cost: 0.05,
    sim: null,
    mode: 'mine',
    managerPoint: null,
    failureChance: 0.25,
    tripsPerDay: 4,
    darkMinutes: 12,
  });
  assert.match(
    w.find((x) => x.code === 'large-first-load').text,
    /without work for about 12 minutes before Gemma 4 is back\.$/,
  );
  assert.equal(
    S.readSwitchRules({
      available: true,
      costInputs: { homeFirstJobSource: 'own' },
    }).costInputs.homeFirstJobSource,
    'own',
  );
  assert.match(
    read('components/dashboard/switch-rules-row.tsx'),
    /costInputs\.homeFirstJobSource === 'own' \? 'here' : 'typical'/,
  );
});

test('Switch rules bars say their marks in words (Andrew, Oct 4; glossary Oct 6: Load, ×usual)', () => {
  assert.equal(
    S.markValues(0.12, 0.3, { switchAt: 0.5, backBelow: 0.25, manager: null }),
    'Load 0.12 · 0.4× usual · switch at 0.5 · back below 0.25',
  );
  assert.equal(S.markValues(null, null), 'no reading now');
  assert.equal(
    S.markValues(1.5, null, { manager: 2 }),
    'Load 1.5 · Manager’s point 2',
  );
  assert.doesNotMatch(S.markValues(0.5, 0.5, { switchAt: 1 }), /\$/);
  // Load against usual is a number, never a pay-zone or busy/quiet word.
  assert.match(S.markValues(0.6, 0.3), /2\.0× usual/);
  assert.doesNotMatch(S.markValues(0.6, 0.3), /fair|good|great|busy|quiet/i);
});

test('1.62 redesign: Rules opens with one answer sentence, from what this build’s rules do', () => {
  const rule = { allowed: true, switchAt: 1, backBelow: 0.5, holdMinutes: 20 };
  const view = (over) => ({
    mode: 'custom',
    available: true,
    reason: null,
    rules: { [QWEN38]: rule },
    ...over,
  });
  assert.equal(
    S.rulesAnswer(view({ mode: 'off' }), 'Gemma 4 26B'),
    'Switching by rule is off: no rule moves this Mac off Gemma 4 26B.',
  );
  assert.equal(
    S.rulesAnswer(view({ mode: 'off' }), null),
    'Switching by rule is off: no rule moves this Mac off the model it runs.',
  );
  // Rules arm on Load alone (native/switch_rules.py): no pay-now rule here.
  assert.equal(
    S.rulesAnswer(view({}), 'Gemma 4 26B', GEMMA),
    'Your rules are on for 1 model: the Manager leaves Gemma 4 26B when a model’s Load stays at your switch point, and comes back when it drops.',
  );
  // The home model's own rule never runs, so it isn't counted.
  assert.equal(
    S.rulesAnswer(
      view({ rules: { [GEMMA]: rule, [QWEN38]: { ...rule, allowed: false } } }),
      'Gemma 4 26B',
      GEMMA,
    ),
    'No model is set to Allowed yet, so nothing switches by rule.',
  );
  // While rules wait, the answer is why (the same words as before, now the first line).
  assert.equal(
    S.rulesAnswer(view({ available: false, reason: 'off' }), 'Gemma 4 26B'),
    S.lockText('off', 'Gemma 4 26B'),
  );
  for (const answer of [S.rulesAnswer(view({}), 'Gemma 4 26B')])
    assert.doesNotMatch(answer, /pays? (more|now)|\$|¢/);
  // The page: title, then the answer, then the picker; a waiting rule set is a neutral note,
  // shown only when it isn't already the answer; "Pay by load", not "Payoff curves".
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(
    page,
    /<h2 id="switch-rules-title" className="std-card-title">\s*Rules\s*<\/h2>\s*<p className="switch-rules-answer" role="status">\s*\{linked\(answer\)\}\s*<\/p>\s*<div className="switch-rules-head">/,
  );
  assert.match(
    page,
    /\{lock && lock !== answer && live.reason !== 'trial' && \([\s\S]{0,200}<p className="switch-rules-note" role="status">/,
  );
  assert.doesNotMatch(page, /notice switch-rules-lock|Payoff curves/);
  assert.match(page, /\['curves', 'Pay by load'\]/);
});

test('pass 3: whether rules wait for the Manager follows its live mode, and says what it does', () => {
  const view = (over) => ({
    mode: 'off',
    available: true,
    reason: null,
    rules: {},
    ...over,
  });
  // A stale 'off' while the Manager is on: rules don't wait for it.
  assert.deepEqual(
    S.liveRulesView(view({ available: false, reason: 'off' }), true),
    view({ available: true, reason: null }),
  );
  // The Manager is off but the view hasn't caught up: rules wait for it.
  assert.deepEqual(
    S.liveRulesView(view({}), false),
    view({ available: false, reason: 'off' }),
  );
  // Unknown mode, or any other reason: the view's own.
  const autopilot = view({ available: false, reason: 'autopilot' });
  assert.equal(S.liveRulesView(autopilot, true), autopilot);
  assert.equal(S.liveRulesView(autopilot, false), autopilot);
  const stale = view({ available: false, reason: 'off' });
  assert.equal(S.liveRulesView(stale, null), stale);
  // The Manager on with rules off: Recommended alone moves the Mac (1.66).
  for (const on of [true, false])
    assert.equal(
      S.rulesAnswer(view({}), 'Gemma 4 26B', null, on),
      'Rules are off. The Manager runs the recommended model, and moves only when another model clearly pays more here.',
    );
  // Without the evidence switch (or with the Manager off), the old line.
  assert.equal(
    S.rulesAnswer(view({}), 'Gemma 4 26B'),
    'Switching by rule is off: no rule moves this Mac off Gemma 4 26B.',
  );
  assert.equal(
    S.rulesAnswer(
      view({ available: false, reason: 'off' }),
      'Gemma 4 26B',
      null,
      true,
    ),
    'Switching by rule is off: no rule moves this Mac off Gemma 4 26B.',
  );
  // The live mode is the control status's: actualMode is the state mode the engine's
  // pause_reason reads ('demand' = the Manager is on), with its evidence switch.
  assert.deepEqual(
    S.managerMode({
      actualMode: 'demand',
      demandPolicy: { managerExcursions: 1 },
    }),
    { on: true, evidence: true },
  );
  assert.deepEqual(
    S.managerMode({
      actualMode: 'observe',
      demandPolicy: { managerExcursions: 0 },
    }),
    { on: false, evidence: false },
  );
  assert.deepEqual(S.managerMode({ actualMode: 'demand', demandPolicy: {} }), {
    on: true,
    evidence: null,
  });
  assert.equal(S.managerMode({ error: 'x' }), null);
  assert.equal(S.managerMode(null), null);
  assert.equal(S.MANAGER_CONTROL_PATH, '/api/optimizer/control');
  // The page reads it while on screen, and "Control › Now" in a line is a link to it.
  const page = read('components/dashboard/switch-rules.tsx');
  assert.match(
    page,
    /managerMode\(await sharedGet\(MANAGER_CONTROL_PATH, 2500, signal\)\)/,
  );
  assert.match(
    page,
    /const live = liveRulesView\(view, manager\?\.on \?\? null\)/,
  );
  assert.match(page, /onClick=\{\(\) => navigate\('now'\)\}/);
  assert.match(page, /className="switch-rules-who app-result-toggle"/);
});

test('own scale: a curve matched to what this Mac was paid in its own hours', () => {
  // A rising curve: $0.10/h at demand 0, $0.50/h at 4.
  const rising = {
    ...flat(GEMMA, 0),
    points: [
      [0, 0.1],
      [4, 0.5],
    ],
  };
  const g = constant(1); // $0.20/h on the curve
  const own = {
    [GEMMA]: [
      [FROM, 0.1, 1], // paid half the curve's $0.20 in a full hour
      [FROM + 3600, 0.05, 0.5], // and half again in a half hour
    ],
  };
  const week = { from: FROM, step: 600, models: { [GEMMA]: g, [QWEN38]: g }, own };
  const curves = { [GEMMA]: rising, [QWEN38]: flat(QWEN38, 0.3) };
  // Under 3 own hours: no scale.
  assert.deepEqual(S.ownScales(week, curves), {});
  own[GEMMA].push([FROM + 7200, 0.1, 1]);
  const k = S.ownScales(week, curves);
  assert.deepEqual(Object.keys(k), [GEMMA]); // Qwen: no own hours, its curve as it is
  assert.equal(k[GEMMA].hours, 3);
  assert.ok(Math.abs(k[GEMMA].scale - 0.5) < 1e-9);
  // Hours outside the week's readings don't count.
  own[GEMMA].push([FROM - 3600, 9, 1]);
  assert.ok(Math.abs(S.ownScales(week, curves)[GEMMA].scale - 0.5) < 1e-9);
  // Clamped to 0.05-20.
  assert.equal(
    S.ownScales({ ...week, own: { [GEMMA]: own[GEMMA].slice(0, 3).map(([a]) => [a, 0, 1]) } }, curves)[GEMMA].scale,
    0.05,
  );
  // The replay prices home at the scaled curve; Qwen stays on its own.
  const ctx = S.replayContext({
    home: GEMMA,
    week,
    curves,
    cost: () => 0,
    policy: { minRunMinutes: 30, maxSwitchesPerDay: 12, confirmationMinutes: 5 },
    budget: { voluntaryPerDay: 4, perHour: 3, usedToday: 0 },
    scales: k,
    hourOf: UTC_HOUR,
    dayKey: UTC_DAY,
  });
  assert.ok(Math.abs(ctx.pay[GEMMA][10] - 0.1) < 1e-9);
  assert.ok(Math.abs(ctx.pay[QWEN38][10] - 0.3) < 1e-9);
});
