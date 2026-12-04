// The hero's dollars-per-hour line beside the ¢/h gauge (Andrew, Oct 6 round 3; 1.63, JMe Oct 22:
// each dial left of its own plot): the last hour of the 60 s pace across every session, on the
// tokens graph's own time scale, drawn by the same graph; the balance moved to the card's corner.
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

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const { loadPaceSeed, niceMoneyCeiling, paceNow, pacePoints, paceScale, HERO_PACE_WINDOW } =
  await import('./hero-pace.ts');
const { SPARKLINE_SECONDS } = await import('./hero-traffic.ts');

const live = (ratePerHour, status = 'live') => ({
  at: 1000,
  status,
  sessionId: 7,
  models: ['gemma'],
  windows: { 60: { ratePerHour, microUsd: 0, seconds: 60, end: 1000 } },
});

test('the reading is the 60 s pace, dollars per hour, only while live and connected', () => {
  assert.equal(HERO_PACE_WINDOW, '60');
  assert.equal(paceNow(live(0.11352), true), 0.11352);
  assert.equal(paceNow(live(0), true), 0);
  assert.equal(paceNow(live(null), true), null);
  assert.equal(paceNow(live(0.2, 'warming'), true), null);
  assert.equal(paceNow(live(0.2), false), null);
  assert.equal(paceNow(undefined, true), null);
  assert.equal(paceNow(live(-1), true), null);
  assert.equal(paceNow(live(Number.NaN), true), null);
});

test('history samples read as graph points in dollars per hour (no ×60), sorted, holes kept, models from the session list', () => {
  const points = pacePoints({
    scope: 'models',
    sessions: [
      { id: 1, models: ['gemma'] },
      { id: 2, models: ['qwen'] },
    ],
    samples: [
      { at: 30, rate60: 0.2, sessionId: 2 },
      { at: 10, rate60: 0.1, sessionId: 1 },
      { at: 20, rate60: null, sessionId: 1 },
      { at: 'x', rate60: 1 },
      { at: 40, rate60: -3, sessionId: 2 },
    ],
  });
  assert.deepEqual(points, [
    { at: 10, rate: 0.1, models: ['gemma'] },
    { at: 20, rate: null, models: ['gemma'] },
    { at: 30, rate: 0.2, models: ['qwen'] },
    { at: 40, rate: null, models: ['qwen'] },
  ]);
  assert.deepEqual(pacePoints(null), []);
  assert.deepEqual(pacePoints({ samples: 'no' }), []);
});

test('the seed asks the collector for this Mac’s sessions over the same hour as the tokens line; a failure is null, never a throw', async () => {
  const calls = [];
  const answer = async (url, init) => {
    calls.push({ url, signal: init?.signal });
    return { ok: true, json: async () => ({ samples: [{ at: 5, rate60: 0.05 }] }) };
  };
  const signal = new AbortController().signal;
  assert.deepEqual(await loadPaceSeed(answer, 4000, signal), [{ at: 5, rate: 0.05 }]);
  assert.equal(calls[0].url, `/api/pulse-history?scope=models&from=${4000 - SPARKLINE_SECONDS}&to=4000`);
  assert.equal(calls[0].signal, signal);
  assert.doesNotMatch(calls[0].url, /&session=/);
  assert.equal(await loadPaceSeed(async () => ({ ok: false, json: async () => ({}) }), 4000), null);
  assert.equal(await loadPaceSeed(async () => { throw new Error('offline'); }, 4000), null);
});

test('the line’s top is the hour’s peak rounded to a nice money step, never under 1¢', () => {
  assert.equal(niceMoneyCeiling(0), 0.01);
  assert.equal(niceMoneyCeiling(0.004), 0.01);
  assert.equal(niceMoneyCeiling(0.0583), 0.06);
  assert.equal(niceMoneyCeiling(0.11352), 0.15);
  assert.equal(niceMoneyCeiling(0.2), 0.2);
  assert.equal(niceMoneyCeiling(0.3), 0.3);
  assert.equal(niceMoneyCeiling(0.9), 1);
  assert.equal(niceMoneyCeiling(1.7), 2);
  const points = [
    { at: 100, rate: 0.05 },
    { at: 200, rate: 0.31 },
    { at: 3000, rate: 9 }, // outside the hour ending at 1000
  ];
  assert.equal(paceScale(points, null, 1000), 0.4);
  assert.equal(paceScale(points, 0.45, 1000), 0.5);
  assert.equal(paceScale([], null, 1000), 0.01);
});

test('placement: each dial sits left of its own plot (¢/h, then tokens), the same 60 minutes', () => {
  const hero = read('../components/dashboard/earnings-pulse.tsx');
  // 1.63 (JMe Oct 22): the ¢/h dial, its plot, the tokens dial, its plot, then the details; the
  // same order at every width, the card's own width deciding the arrangement.
  const meter = hero.indexOf('<div className="pulse-meter">');
  const pace = hero.indexOf('<HeroPaceGraph');
  const side = hero.indexOf('<div className="pulse-side">');
  const tokens = hero.indexOf('<HeroTokensGraph');
  const details = hero.indexOf('<div className="pulse-instrument-details">');
  assert.ok(meter > 0 && meter < pace && pace < side && side < tokens && tokens < details);
  // The one overlaid hour graph (Andrew, Oct 6 round 3) gave way to a plot per dial.
  assert.equal(hero.indexOf('<HeroHourGraph'), -1);
  // No price line on the Pulse card (Andrew, Oct 7): the Charts price panel has it.
  assert.equal(hero.indexOf('<HeroPriceLine'), -1);
  // Both lines' readings are kept by the Pulse card, so the gauges and the graphs agree.
  assert.match(hero, /const trafficMeter = useHeroTraffic\(traffic, paused, viewActive && visible, connected\);/);
  // Beta 57: the $/h line's top is the money ruler's (the ¢/h meter's own end), and its 'avg'
  // line the ruler's average; no model reference goes in any more.
  assert.match(
    hero,
    /const paceLine = useHeroPace\(\s*pulse,\s*paused,\s*viewActive && visible,\s*connected,\s*ruler\.top,\s*ruler\.avg,\s*\);/,
  );
  assert.match(hero, /<HeroTrafficMeter meter=\{trafficMeter\} \/>/);
  assert.match(
    hero,
    /<HeroPaceGraph\s+traffic=\{trafficMeter\}\s+pace=\{paceLine\}\s+format=\{paceTick\}\s+caption=\{paceUnit === 'cents' \? '¢ per hour' : '\$ per hour'\}/,
  );
  assert.match(hero, /<HeroTokensGraph traffic=\{trafficMeter\} \/>/);
  assert.match(hero, /const paceTick = \(n: number\) =>\s*paceUnit === 'cents'/);
  const component = read('../components/dashboard/hero-pace.tsx');
  assert.match(component, /paceNow\(pulse, connected\)/);
  assert.match(component, /loadPaceSeed\(fetch, Math\.floor\(nowSeconds\), signal\)/);
  assert.match(component, /seededAt\.current = seedRetry\(session, nowSeconds\);/);
  // Beta 57: the ¢/h plot also carries its ▲ runs and the faint 'avg' line; the tokens plot,
  // on its own scale, has neither, and names a model switch only on the ¢/h plot above it.
  assert.match(component, /unit="per hour"\s+tone="pace"\s+overflow/);
  assert.match(component, /label: 'avg'/);
  assert.match(component, /unit="tokens \/ hour"\s+tone="tokens"\s+labels=\{false\}/);
  // The same hour for both lines: one `end` (the tokens meter's), the lib's SPARKLINE_SECONDS for each path.
  assert.match(component, /const \{ end \} = traffic;/);
  const meters = read('../components/dashboard/hero-meters.tsx');
  // The ¢/h line may leave the plot above its top (`overflow`, clipped to the plot) instead of
  // running flat along the edge (beta 57).
  assert.match(
    meters,
    /sparklinePath\(\s*points,\s*PLOT_W,\s*PLOT_H,\s*end,\s*SPARKLINE_SECONDS,\s*scale,\s*overflow,\s*\)/,
  );
  assert.match(meters, /className=\{`pulse-traffic-graph is-\$\{tone\}`\}/);
  assert.match(meters, /className="pulse-traffic-line"/);
  assert.match(meters, /<span>-60 m<\/span>\s*<span>-30 m<\/span>\s*<span>now<\/span>/);
  assert.doesNotMatch(meters, /is-second|has-second/);
  const css = read('../app/globals.css');
  // Wide: dial | plot per row, the details under both.
  assert.match(
    css,
    /grid-template-areas:\s*'now now'\s*'meter pace'\s*'side tokens'\s*'details details';/,
  );
  assert.match(css, /\.earnings-pulse-panel \.pulse-instrument > \.pulse-graph\.is-pace \{\s*grid-area: pace;/);
  assert.match(css, /\.earnings-pulse-panel \.pulse-instrument > \.pulse-graph\.is-tokens \{\s*grid-area: tokens;/);
  // The two dials are one size, and each plot wears its dial's colour.
  assert.match(css, /\.earnings-pulse-panel \.pulse-instrument \.pulse-gauge \{\s*width: min\(100%, var\(--pulse-dial\)\);/);
  assert.match(css, /\.pulse-traffic-graph\.is-pace \.pulse-traffic-line \{\s*stroke: var\(--c-82efb5\);/);
});

test('the × sits on the meter again, under the rate and its rating (Andrew, Oct 7)', () => {
  const hero = read('../components/dashboard/earnings-pulse.tsx');
  // Beta 57: the word's line carries Model demand's chip (className has an is-state variant).
  const intensity = hero.indexOf('<p className={`pulse-intensity');
  const ratio = hero.indexOf('<div className="pulse-comparison pulse-comparison-meter">');
  const details = hero.indexOf('<div className="pulse-instrument-details">');
  const side = hero.indexOf('<div className="pulse-side">');
  assert.ok(intensity > 0 && intensity < ratio && ratio < side && side < details);
  // One copy only, and its ⓘ goes with it.
  assert.equal(hero.split('className="pulse-comparison').length, 2);
  assert.ok(hero.indexOf('<InfoTip label="About Now ¢/h"') > ratio);
  assert.ok(hero.indexOf('<InfoTip label="About Now ¢/h"') < side);
});

test('graphTop: the hour graph grows to fit a big model, never shrinks below the fixed top (Andrew, Oct 10)', async () => {
  const { graphTop } = await import('./hero-pace.ts');
  const end = 10_000;
  const pts = (rates) => rates.map((rate, i) => ({ at: end - 60 * (rates.length - i), rate }));
  // A small model under the fixed top: the fixed top stays.
  assert.equal(graphTop(0.25, pts([0.05, 0.1, 0.2]), 0.1, end), 0.25);
  // A big model above it: the graph grows to the hour's peak, rounded up (1·1.5·2·2.5·3·4·5·6·8).
  assert.equal(graphTop(0.25, pts([0.1, 0.33, 0.2]), 0.1, end), 0.4);
  // Tokens per minute work the same way (20k/min top, a 34k/min peak → 40k).
  assert.equal(graphTop(20_000, pts([5_000, 34_000]), 12_000, end), 40_000);
  // Points older than the hour don't count.
  assert.equal(graphTop(0.25, [{ at: end - 7200, rate: 9 }], 0.1, end), 0.25);
  // No fixed top: the peak.
  assert.equal(graphTop(0, pts([0.07]), null, end), 0.08);
});
