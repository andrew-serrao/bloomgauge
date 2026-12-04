import test from 'node:test';
import assert from 'node:assert/strict';
import { registerHooks } from 'node:module';

// Node's test runner needs the bundler's extensionless TS resolution.
registerHooks({
  resolve(specifier, context, next) {
    return next(
      /^\.\/[\w-]+$/.test(specifier) ? `${specifier}.ts` : specifier,
      context,
    );
  },
});
const { verdictLine } = await import('./verdict-line.ts');
const { readManager } = await import('./optimizer-manager.ts');

const G = 'gemma-4-26b-qat-4bit', Q = 'Qwen3.5-9B', H = 'Qwen3.6-35B-A3B';
const name = (id) => ({ [G]: 'Gemma 4 26B', [Q]: 'Qwen 3.5 9B', [H]: 'Qwen 3.6 35B A3B' })[id] ?? id;
const row = (model, usd, serving, label = 'Your recent pay') => ({ model, usdPerHour: usd, low: usd * 0.6, high: usd * 1.6, label, serving });
const arow = (model, usd, serving) => ({ model, usdPerHour: usd, low: usd * 0.6, high: usd * 1.6, tier: 'own', serving });
// The advisor's call (native/advice.py verdict) as the backend sends it.
const SWITCH = { kind: 'switch', model: arow(Q, 0.06), other: arow(G, 0.03, true), gainUsdPerHour: 0.0285, costUsd: 0.003, chance: 0.72, label: 'likely', basis: 'bands', n: 3, held: false };
const STAY = { kind: 'stay', model: arow(G, 0.03, true), other: arow(Q, 0.02), gainUsdPerHour: -0.01, costUsd: 0.003, chance: 0.8, label: 'likely', basis: 'bands', n: 3, held: false };
function view({ active = true, source = 'recommended', pinned = false, best = Q, lead = null, advice = best === Q ? SWITCH : STAY } = {}) {
  return {
    strategy: 'manager',
    active,
    pinned,
    home: { model: G, source },
    recommended: {
      ...row(best, best === Q ? 0.06 : 0.03, false),
      agrees: best === G,
      home: null,
      ranked: [row(Q, 0.06, false), row(G, 0.03, true, 'Your last hour')],
      ...(advice ? { advice } : {}),
    },
    following: { on: source === 'recommended', target: G, since: 1, lead, moves: 0 },
  };
}
const v = (raw, autopilot) => verdictLine(readManager(raw), name, autopilot);

test('Manual: a card to switch, from the advisor\'s call', () => {
  const out = v(view({ active: false, source: 'pick' }));
  assert.equal(out.mode, 'manual');
  assert.equal(out.kind, 'switch');
  assert.equal(`${out.title} ${out.model} · ${out.gain}`, 'Switch to Qwen 3.5 9B · +2.9¢/h');
  assert.equal(out.action, 'Switch now');
  assert.equal(`${out.best.pay} vs ${out.serving.pay}`, '6.0¢/h vs 3.0¢/h');
  assert.equal(out.advice.chance, 0.72);
});

test('Your pick: advice only, never a home model', () => {
  const out = v(view({ source: 'pick', pinned: true }));
  assert.equal(out.mode, 'pick');
  assert.equal(out.title, 'Recommended would run');
  assert.equal(out.action, 'Use Recommended');
  assert.doesNotMatch(JSON.stringify({ ...out, advice: null }), /home/i);
});

test('Stay when the advisor says stay, even if Recommended names another model', () => {
  // Oct 30 test build: Recommended named Qwen 3.6 35B A3B while the Manager held it back after a
  // failed load; the card offered it while Control's advisor said Stay.
  const out = v(view({ active: false, source: 'pick', best: H, advice: STAY }));
  assert.equal(out.kind, 'stay');
  assert.equal(out.model, 'Gemma 4 26B');
  assert.equal(out.action, null);
});

test('No advisor call, no card', () => {
  assert.equal(v(view({ active: false, source: 'pick', advice: null })), null);
});

test('Recommended: one quiet line, staying or switching at a time', () => {
  const stay = v(view());
  assert.equal(stay.mode, 'recommended');
  assert.equal(stay.text, 'staying on Gemma 4 26B · 3.0¢/h');
  const until = 1800000000;
  const go = v(view({ lead: { model: Q, since: 1, until, waiting: null } }));
  assert.equal(go.kind, 'switch');
  assert.match(go.text, /^switching to Qwen 3\.5 9B at .+ · \+2\.9¢\/h$/);
  const wait = v(view({ lead: { model: Q, since: 1, until, waiting: 'limit' } }));
  assert.equal(wait.kind, 'waiting');
  assert.match(wait.text, /moved twice this hour/);
});

test('Autopilot and no recommendation say nothing', () => {
  assert.equal(v(view(), true), null);
  assert.equal(verdictLine(null, name), null);
  const raw = view({ active: false });
  raw.recommended.ranked = raw.recommended.ranked.map((r) => ({ ...r, serving: false }));
  assert.equal(v(raw), null);
});

test('A toss-up switch stays a switch, as the advisor gives it (Andrew, option A)', () => {
  const low = { ...SWITCH, chance: 0.41, label: 'tossup' };
  const out = v(view({ active: false, source: 'pick', advice: low }));
  assert.equal(`${out.kind} ${out.title} ${out.model}`, 'switch Switch to Qwen 3.5 9B');
  assert.equal(out.advice.chance, 0.41);
});

test('Recommended: a switch reads the advisor\'s gain after the switch cost, as Control does', () => {
  const lead = { model: Q, since: 1, until: 1800000000, waiting: null };
  const go = v(view({ lead, advice: { ...SWITCH, gainUsdPerHour: 0.008 } }));
  assert.match(go.text, / · \+0\.8¢\/h$/);
});
