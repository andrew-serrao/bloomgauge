import assert from 'node:assert/strict';
import fs, { readFileSync } from 'node:fs';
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

const { candidateLines, leftText, skippedLines, watchCard, weighedLines } = await import(
  './manager-watch.ts'
);
const { readManagerRules, readRecommended, clock } = await import('./optimizer-manager.ts');

const label = (id) => ({ q: 'Qwen 3.8 27B', g: 'Gemma 4 26B' })[id] ?? id;
const NOW = 1_800_000_000;
const base = {
  model: 'q',
  state: 'watching',
  since: NOW - 10 * 60,
  armsAt: NOW + 5 * 60,
  holdMinutes: 15,
  fast: false,
  passing: 4,
  needed: 5,
  gain: 0.0034,
  need: 0.0022,
  needParts: { cost: 0.001, floor: 0.0002, margin: 0.001 },
  marginShare: null,
  marginBasis: null,
  whyText: null,
  until: null,
  reset: null,
};

test('a watch counts down to the end of the hold plus the 5 min final check', () => {
  const c = watchCard(base, 'g', NOW, label);
  assert.equal(c.pill, 'Weighing a switch');
  assert.equal(c.title, 'Watching Qwen 3.8 27B against Gemma 4 26B');
  assert.equal(c.left, 10 * 60);
  assert.ok(Math.abs(c.progress - 10 / 20) < 1e-9);
  assert.match(c.started, /^Started watching /);
  assert.match(c.switches, /^Switches about /);
  assert.equal(c.lead, '+0.3¢/h');
  assert.equal(c.bar, '0.2¢/h');
  assert.match(c.note, /for 15 min \(up to 10% under still counts\), then a 5 min final check/);
  assert.doesNotMatch(c.note, /plus/);
});

test('the clock never goes below zero and the bar never past full', () => {
  const c = watchCard(base, 'g', NOW + 3600, label);
  assert.equal(c.left, 0);
  assert.equal(c.progress, 1);
});

test('a met hold is the final check', () => {
  const c = watchCard(
    { ...base, state: 'final', passing: 5, armsAt: NOW - 30 },
    'g',
    NOW,
    label,
  );
  assert.equal(c.pill, 'Final check');
  assert.equal(c.title, 'Qwen 3.8 27B held for 15 min');
  assert.equal(c.left, 270);
});

test('ahead but under the bar runs no clock and says why it is not counting', () => {
  const c = watchCard(
    {
      ...base,
      state: 'under',
      since: null,
      armsAt: null,
      passing: 0,
      gain: 0.0012,
      need: 0.0031,
    },
    'g',
    NOW,
    label,
  );
  assert.equal(c.pill, 'Ahead, but not enough');
  assert.equal(c.tone, 'quiet'); // an ordinary wait: no warning colour or icon
  assert.equal(c.left, null);
  assert.equal(c.progress, null);
  assert.equal(c.lead, '+0.1¢/h');
  assert.equal(c.bar, '0.3¢/h');
  assert.match(c.note, /clock starts when the lead gets within 10% of the bar/);
});

test('a fall back under the bar says when and how long it had held', () => {
  const reset = { at: NOW - 60, heldMinutes: 14 };
  const under = watchCard(
    { ...base, state: 'under', since: null, armsAt: null, passing: 0, reset },
    'g',
    NOW,
    label,
  );
  assert.match(under.note, /fell under the bar at .* after 14 min/);
  const gone = watchCard(
    {
      ...base,
      state: 'reset',
      since: null,
      armsAt: null,
      passing: 0,
      gain: null,
      need: null,
      reset,
    },
    'g',
    NOW,
    label,
  );
  assert.equal(gone.pill, 'Clock reset');
  assert.equal(gone.tone, 'quiet');
  assert.equal(gone.lead, null);
  assert.match(gone.note, /held 14 min/);
});

test('a gate in the way is held back, in the Manager’s words', () => {
  const c = watchCard(
    {
      ...base,
      state: 'held',
      whyText: 'the last switch was too recent',
      until: NOW + 600,
    },
    'g',
    NOW,
    label,
  );
  assert.equal(c.pill, 'Held back');
  assert.equal(
    c.title,
    'Qwen 3.8 27B is ahead, but the last switch was too recent',
  );
  assert.match(c.note, /^Waits until /);
  assert.equal(c.left, null);
});

test('with nothing ahead the card still says the Manager is looking, with no clock', () => {
  const c = watchCard(
    {
      ...base,
      state: 'idle',
      model: null,
      since: null,
      armsAt: null,
      passing: 0,
      gain: null,
      need: null,
    },
    'g',
    NOW,
    label,
  );
  assert.equal(c.pill, 'Not weighing a switch');
  assert.equal(c.title, 'No model pays more than Gemma 4 26B right now');
  assert.equal(c.left, null);
  assert.equal(c.lead, null);
  const r = readManagerRules({
    mode: 'manager',
    watch: { state: 'idle', model: null, passing: 0 },
  });
  assert.equal(r.watch.state, 'idle');
  assert.equal(r.watch.model, null);
});

test('while another model serves, the card says it is not weighing and why', () => {
  const c = watchCard(
    {
      ...base,
      state: 'away',
      model: null,
      since: null,
      armsAt: null,
      passing: 0,
      gain: null,
      need: null,
    },
    'g',
    NOW,
    label,
  );
  assert.equal(c.pill, 'Not weighing a switch');
  assert.equal(c.title, 'Gemma 4 26B is not serving right now');
  assert.match(c.note, /while Gemma 4 26B, the model it runs, is serving/);
  assert.equal(
    readManagerRules({ mode: 'manager', watch: { state: 'away', model: null } })
      .watch.state,
    'away',
  );
});

test('leftText writes minutes and seconds, and hours when long', () => {
  assert.equal(leftText(0), '0:00');
  assert.equal(leftText(9), '0:09');
  assert.equal(leftText(305), '5:05');
  assert.equal(leftText(3729), '1:02:09');
  assert.equal(leftText(-4), '0:00');
});

test('the Manager view carries the watch, read defensively', () => {
  const rules = readManagerRules({
    mode: 'manager',
    allowed: 2,
    watch: { ...base },
  });
  assert.equal(rules.watch.model, 'q');
  assert.equal(rules.watch.passing, 4);
  assert.equal(
    readManagerRules({ mode: 'manager', allowed: 2 }).watch ?? null,
    null,
  );
  assert.equal(
    readManagerRules({ mode: 'manager', watch: { ...base, state: 'nope' } })
      .watch,
    null,
  );
  assert.equal(
    readManagerRules({ mode: 'manager', watch: { state: 'watching' } }).watch,
    null,
  );
  assert.equal(
    readManagerRules({
      mode: 'manager',
      watch: { ...base, reset: { at: 'x' } },
    }).watch.reset,
    null,
  );
});

test('the Manager status card no longer shows Standard\'s watch (gone with the home model, 1.66)', () => {
  const src = readFileSync(
    new URL('../components/dashboard/manager-status.tsx', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(src, /<ManagerWatchCard|view\.rules\?\.mode === 'manager'/);
});

test('the card lists the three parts the bar is made of', () => {
  const parts = { cost: 0.0204, floor: 0.01, margin: 0.0304 };
  const c = watchCard(
    { ...base, need: 0.0608, needParts: parts },
    'g',
    NOW,
    label,
  );
  assert.equal(c.bar, '6.1¢/h');
  assert.deepEqual(
    c.parts?.map((p) => p.value),
    ['2.0¢/h', '1.0¢/h', '3.0¢/h'],
  );
  assert.match(c.parts[2].label, /Gemma 4 26B/);
  assert.doesNotMatch(c.parts[2].label, /%|measured/);
  assert.equal(
    watchCard({ ...base, needParts: null }, 'g', NOW, label).parts,
    null,
  );
});

test('the margin line says the share, and that this Mac measured it', () => {
  const parts = { cost: 0.0204, floor: 0.01, margin: 0.0304 };
  const card = (extra) =>
    watchCard({ ...base, needParts: parts, ...extra }, 'g', NOW, label)
      .parts[2].label;
  assert.equal(
    card({ marginShare: 0.4, marginBasis: 'default' }),
    'Margin for estimate error (40% of Gemma 4 26B’s pay)',
  );
  assert.equal(
    card({ marginShare: 0.263, marginBasis: 'measured' }),
    'Margin for estimate error (26% of Gemma 4 26B’s pay, measured on this Mac)',
  );
});

test('the card lists every model weighed against home, best first, in cents an hour', () => {
  const cand = (model, state, usd, gain, need, passing = 0) => ({
    model,
    state,
    usdPerHour: usd,
    homeUsdPerHour: 0.012,
    gain,
    need,
    passing,
    needed: 3,
    basis: 'class',
    whyText: null,
  });
  const w = {
    ...base,
    state: 'idle',
    model: null,
    candidates: [
      cand('q', 'watching', 0.04, 0.028, 0.02, 2),
      cand('x', 'under', 0.02, 0.008, 0.02),
      cand('g', 'behind', 0.005, -0.007, 0.02),
    ],
  };
  const out = candidateLines(w, label);
  assert.equal(out.homePay, '1.2¢/h');
  assert.deepEqual(
    out.lines.map((l) => [l.name, l.pay, l.status, l.tone]),
    [
      ['Qwen 3.8 27B', '4.0¢/h', 'Watching 2 of 3', 'watching'],
      ['x', '2.0¢/h', 'Under the bar', 'quiet'],
      ['Gemma 4 26B', '0.5¢/h', 'Pays less', 'quiet'],
    ],
  );
  assert.equal(out.lines[0].lead, '+2.8¢/h · needs 2.0¢/h');
  assert.equal(out.lines[2].lead, '−0.7¢/h · needs 2.0¢/h');
  assert.equal(candidateLines({ ...base, candidates: [] }, label), null);
  // An older backend sends no candidates.
  assert.equal(candidateLines({ ...base }, label), null);
});

test('a lead of twice the bar says the hold is short, and why', () => {
  const c = watchCard({ ...base, fast: true, holdMinutes: 5, passing: 1, needed: 1 }, 'g', NOW, label);
  assert.equal(c.note, 'Far ahead, so a short hold.');
  assert.match(c.noteTip, /At least 2× the 0\.2¢\/h it needs, so 5 min ahead and a 5 min final check, instead of 15 \+ 5/);
  assert.equal(watchCard(base, 'g', NOW, label).noteTip, null);
});

test('the final check of a short hold says so, in one line with the detail behind it', () => {
  const c = watchCard({ ...base, state: 'final', fast: true, holdMinutes: 5, passing: 1, needed: 1 }, 'g', NOW, label);
  assert.equal(c.pill, 'Final check');
  assert.equal(c.note, 'Far ahead, so a short hold.');
  assert.match(c.noteTip, /5 min ahead and a 5 min final check, instead of 15 \+ 5/);
  const plain = watchCard({ ...base, state: 'final' }, 'g', NOW, label);
  assert.equal(plain.note, 'Checking the last 5 min before it switches.');
  assert.equal(plain.noteTip, null);
});

test('Models weighed: every model Recommended weighs against the one on the Mac, and its next move', () => {
  const rec = readRecommended({
    model: 'g',
    usdPerHour: 0.14,
    low: 0.046,
    high: 0.41,
    label: 'Your recent pay',
    ranked: [
      {
        model: 'g',
        usdPerHour: 0.14,
        low: 0.046,
        high: 0.41,
        label: 'Your recent pay',
        serving: true,
      },
      {
        model: 'q',
        usdPerHour: 0.2,
        low: 0.067,
        high: 0.6,
        label: 'Macs like yours',
      },
      { model: 'x', usdPerHour: 0.05, label: 'Your recent pay' },
      { model: 'bad', usdPerHour: null },
      'junk',
    ],
  });
  assert.equal(rec.ranked.length, 3); // no estimate, no row
  assert.deepEqual(
    weighedLines(rec, null, label).lines.map((l) => Math.round(l.share * 100)),
    [100, 25], // against the best-paid, the one on the Mac included
  );
  const none = weighedLines(rec, null, label);
  assert.equal(none.serving, 'Gemma 4 26B');
  assert.deepEqual(
    none.lines.map((l) => [l.name, l.pay, l.basis, l.status, l.tone]),
    [
      [
        'Qwen 3.8 27B',
        '≈20¢/h',
        'Macs like yours, 6.7–60¢/h',
        'Not enough ahead',
        'quiet',
      ],
      ['x', '≈5.0¢/h', 'Your recent pay', 'Pays less', 'quiet'],
    ],
  );
  const until = NOW + 600;
  const moving = weighedLines(
    rec,
    { lead: { model: 'q', until, waiting: null } },
    label,
  );
  assert.deepEqual(moving.lines[0].status, `Moves ${clock(until)}`);
  assert.equal(moving.lines[0].tone, 'watching');
  const waits = weighedLines(
    rec,
    { lead: { model: 'q', until, waiting: 'limit' } },
    label,
  );
  assert.deepEqual(
    [waits.lines[0].status, waits.lines[0].tone],
    ['Leads, waiting', 'warn'],
  );
  // Recommended's own pick, not on the Mac and no move counting down: named, not "not enough ahead".
  const picked = weighedLines({ ...rec, model: 'q' }, { lead: null }, label);
  assert.deepEqual([picked.lines[0].status, picked.lines[0].tone], ['Recommended', 'quiet']);
  // Older backends send no list: no card.
  assert.equal(
    weighedLines(readRecommended({ model: 'g', usdPerHour: 0.1 }), null, label),
    null,
  );
  assert.equal(weighedLines(null, null, label), null);
});

test('models paying more but not weighed say why (Oct 30: Qwen 3.5 35B at 15¢/h Rough)', () => {
  const rec = readRecommended({
    model: 'g',
    usdPerHour: 0.002,
    tier: 'own',
    ranked: [{ model: 'g', usdPerHour: 0.002, tier: 'own', serving: true }],
    skipped: [
      { model: 'q', usdPerHour: 0.15, tier: 'network', label: 'Rough estimate', why: 'rough' },
      { model: 'x', usdPerHour: 0.03, tier: 'own', why: 'download' },
      { model: 'odd', usdPerHour: 0.5, why: 'mystery' }, // an unknown reason is dropped
      { model: 'bad', usdPerHour: null, why: 'rough' },
    ],
  });
  assert.deepEqual(
    skippedLines(rec, label).map((s) => [s.name, s.pay, s.step?.tier, s.why]),
    [
      ['Qwen 3.8 27B', '≈15¢/h', 'network', 'Rough estimate only, never a reason to switch'],
      ['x', '≈3.0¢/h', 'own', 'not downloaded'],
    ],
  );
  assert.deepEqual(skippedLines(readRecommended({ model: 'g', usdPerHour: 0.1 }), label), []);
});
