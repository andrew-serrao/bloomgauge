// The Pulse's money ruler (beta 57; Andrew, Oct 7 ~17:45): one money scale for the whole Mac on
// the ¢/h meter and the hour graph, Model demand's own words and levels, time of day as words
// only ("2.3× normal for 5 PM"). Rendered with React on the server; no app, no network.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import ts from 'typescript';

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

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const {
  clockHourText,
  normalLine,
  pulseRuler,
  pulseZone,
  pulseBandColor,
  pulseZoneChip,
  readPulseRuler,
  rulerBands,
  PULSE_COLOR,
  rulerAbout,
  rulerDial,
  FALLBACK_TOP_STEPS,
} = await import('./pulse-ruler.ts');
const { cardYardstick, referenceTypical, zoneLabel } = await import('./pay-zones.ts');
const { PAY_ZONE_TABLE } = await import('./pay-zone-table.ts');
const { niceMoneyCeiling } = await import('./hero-pace.ts');

// Andrew's Mac, Oct 7 (native/collector.py mac_reference, read-only on his database): 168 warm
// hours over 7 days, 6 models.
const andrew = (over = {}) => ({
  hours: 168,
  models: 6,
  p50: 0.0665,
  p75: 0.1146,
  p90: 0.1516,
  p99Hour: 0.1992,
  avg: 0.0776,
  p99Minute: 0.2522,
  normal: { hour: 17, ratePerHour: 0.0573, hours: 36.4, days: 13 },
  gemma: null,
  cell: 'M5 Pro|48',
  ...over,
});
const cents = (usd) => `${Math.round(usd * 10000) / 100}¢`;

test("the meter's Fair / Good / Great are Model demand's own levels: one code path (cardYardstick)", () => {
  const raw = andrew();
  const ruler = pulseRuler(raw);
  const card = cardYardstick(
    { hours: raw.hours, p50: raw.p50, p75: raw.p75, p90: raw.p90 },
    referenceTypical({ reference: null, cell: raw.cell, managerBar: null }),
  );
  assert.equal(ruler.source, 'mac');
  assert.deepEqual(ruler.levels, card.levels);
  assert.deepEqual(ruler.levels, { fair: 0.0665, good: 0.1146, great: 0.1516 });
  assert.equal(ruler.fire, 0.1992);
  assert.equal(ruler.avg, 0.0776);
  // 0 → the 1-minute p99, rounded up: 25.2¢ → 30¢, for every model and hour.
  assert.equal(ruler.top, 0.3);
  // The words are the card's (lib/pay-zones.ts zoneLabel), plus On fire above the top hour.
  assert.equal(pulseZone(0.05, ruler), 'quiet');
  assert.equal(zoneLabel.quiet, 'Quiet');
  const lib = read('./pulse-ruler.ts');
  assert.match(lib, /const y = cardYardstick\(mac, gemma, data\?\.levels\);/);
  // No second copy of the levels in the meter: no quantile maths or 0.75 / 0.9 here.
  assert.doesNotMatch(lib, /0\.75|0\.9\b|quantile/);
});

test('the owner’s levels are the meter’s words; with none set it has none', () => {
  const mine = { fair: 0.05, good: 0.1, great: 0.15 };
  const own = pulseRuler(andrew({ levels: { mine } }));
  assert.equal(own.source, 'mine');
  assert.deepEqual(own.levels, mine);
  // On fire and avg stay this Mac's own hours.
  assert.equal(own.fire, 0.1992);
  assert.equal(own.avg, 0.0776);
  assert.equal(pulseZone(0.12, own), 'good');
  assert.match(rulerAbout(own, cents), /^The meter uses your own levels/);
  const unset = pulseRuler(andrew({ levels: { mine: null } }));
  assert.equal(unset.source, 'unset');
  assert.equal(unset.levels, null);
  assert.equal(pulseZone(0.12, unset), null);
  assert.match(rulerAbout(unset, cents), /^The meter has no words until you set your Fair, Good and Great/);
  // A new Mac: the words at once, with no fire or avg of its own.
  const fresh = pulseRuler({ hours: 3, p99Hour: 0.5, avg: 0.04, cell: 'M5 Pro|48', levels: { mine } });
  assert.equal(fresh.source, 'mine');
  assert.equal(fresh.fire, null);
  assert.equal(fresh.avg, null);
  assert.ok(fresh.top >= 0.15);
  // An older collector (no levels): this Mac's own hours as before.
  assert.equal(pulseRuler(andrew()).source, 'mac');
});

test('each word from its own level up, whatever the hour: Quiet · Fair · Good · Great · On fire', () => {
  const ruler = pulseRuler(andrew());
  const cases = [
    [0, 'quiet'],
    [0.0664, 'quiet'],
    [0.0665, 'fair'],
    [0.1145, 'fair'],
    [0.1146, 'good'],
    // The mock-up's reading, Wed 4:18–5:18 PM: 14.35¢ is Good (beta 56 said "4.27× On fire").
    [0.1435, 'good'],
    [0.1516, 'great'],
    [0.1991, 'great'],
    [0.1992, 'fire'],
    [4.39, 'fire'],
  ];
  for (const [usd, zone] of cases) assert.equal(pulseZone(usd, ruler), zone, String(usd));
  assert.equal(pulseZone(null, ruler), null);
  assert.equal(pulseZone(Number.NaN, ruler), null);
  // Labels, and Model demand's chip for each (On fire in Great's chip with its own word).
  assert.equal(rulerDial(0.1435, ruler).label, 'Good');
  assert.equal(rulerDial(0.1435, ruler).chip, 'good');
  assert.equal(rulerDial(0.25, ruler).label, 'On fire');
  assert.equal(rulerDial(0.25, ruler).chip, 'great');
  assert.deepEqual(pulseZoneChip, {
    quiet: 'quiet',
    fair: 'fair',
    good: 'good',
    great: 'great',
    fire: 'great',
  });
  // One color for the needle and the number at every value: the graph's ¢ line green.
  assert.equal(PULSE_COLOR, 'var(--c-82efb5)');
  for (const usd of [null, 0, 0.05, 0.1, 0.13, 0.17, 0.25, 4])
    assert.equal(rulerDial(usd, ruler).color, PULSE_COLOR);
  // A window that hasn't settled: the needle shows the number, no word, no chip.
  const early = rulerDial(0.25, ruler, false);
  assert.equal(early.label, null);
  assert.equal(early.chip, null);
  assert.ok(Math.abs(early.fraction - 0.25 / 0.3) < 1e-12);
});

test('the needle and word never depend on time of day, the model or the window: only the ¢/h', () => {
  const at = (hour, rate) =>
    rulerDial(
      0.17,
      pulseRuler(andrew({ normal: { hour, ratePerHour: rate, hours: 20, days: 10 } })),
    );
  const all = [at(13, 0.078), at(2, 0.062), at(9, 0.13), at(22, 0.018)];
  for (const d of all) assert.deepEqual(d, all[0]);
  assert.equal(all[0].label, 'Great');
  // The 'avg' mark: 7.76¢ on a 30¢ scale.
  assert.ok(Math.abs(all[0].avg - 0.0776 / 0.3) < 1e-12);
  // The meter's source never reads the snapshot's model baseline (beta 56's scale).
  const component = read('../components/dashboard/earnings-pulse.tsx');
  assert.match(component, /const liveRuler = pulseRuler\(pulse\?\.ruler\);/);
  assert.doesNotMatch(component, /historyLabel|seasonal|weekday & time|same day & time/);
});

test('time of day is the line underneath: this clock hour, all days, hidden without enough data', () => {
  const raw = andrew();
  // Wed 5:18 PM: 14.35¢ against this Mac's normal at 5 PM (5.73¢ over 13 dates).
  assert.equal(normalLine(0.1435, raw), '2.5× normal for 5 PM (all days)');
  assert.equal(normalLine(0.1435, raw, true), '2.5× normal for 5 PM');
  assert.equal(normalLine(0, raw, true), '0.0× normal for 5 PM');
  assert.equal(normalLine(0.001, raw, true), '<0.1× normal for 5 PM');
  // Too little history at this hour (the collector sends none), or no reading: no line.
  assert.equal(normalLine(0.1435, andrew({ normal: null })), null);
  assert.equal(normalLine(null, raw), null);
  // Fable, Oct 8: a tiny normal made a huge ratio; past 10× it reads 'over 10×'.
  assert.equal(normalLine(2, raw, true), 'over 10× normal for 5 PM');
  assert.equal(normalLine(0.1, null), null);
  assert.equal(normalLine(0.1, andrew({ normal: { hour: 25, ratePerHour: 0.05 } })), null);
  assert.equal(normalLine(0.1, andrew({ normal: { hour: 3, ratePerHour: 0 } })), null);
  assert.deepEqual(
    [0, 1, 11, 12, 13, 23].map(clockHourText),
    ['12 AM', '1 AM', '11 AM', '12 PM', '1 PM', '11 PM'],
  );
});

test("the arc is Model demand's zone bar, curved: its segment colors, On fire in Great's", () => {
  // The same tokens as app/globals.css .pay-zone-segment, read from the stylesheet.
  const css = read('../app/globals.css');
  const segment = (zone) =>
    css.match(new RegExp(`\\.pay-zone-segment\\[data-zone='${zone}'\\][^{]*\\{\\s*background: (var\\(--c-[0-9a-f]+\\))`))[1];
  for (const zone of ['quiet', 'fair', 'good', 'great'])
    assert.equal(pulseBandColor[zone], segment(zone), zone);
  assert.equal(pulseBandColor.fire, pulseBandColor.great);
  // Andrew's ruler on a 30¢ top: each band from its level, left to right, to the end.
  const ruler = pulseRuler(andrew());
  const bands = rulerBands(ruler);
  assert.deepEqual(
    bands.map((b) => b.zone),
    ['quiet', 'fair', 'good', 'great', 'fire'],
  );
  const near = (a, b) => Math.abs(a - b) < 1e-12;
  assert.equal(bands[0].from, 0);
  assert.ok(near(bands[1].from, 0.0665 / 0.3));
  assert.ok(near(bands[2].from, 0.1146 / 0.3));
  assert.ok(near(bands[3].from, 0.1516 / 0.3));
  assert.ok(near(bands[4].from, 0.1992 / 0.3));
  assert.equal(bands[4].to, 1);
  for (let i = 1; i < bands.length; i++) assert.equal(bands[i].from, bands[i - 1].to);
  assert.deepEqual(rulerDial(0.1, ruler).bands, bands);
  // No band past the top; no On fire band on Model demand's fallback; none while learning.
  assert.deepEqual(
    rulerBands(ruler, 0.12).map((b) => b.zone),
    ['quiet', 'fair', 'good'],
  );
  const fallback = pulseRuler({ hours: 3, cell: 'M5 Pro|48' });
  assert.deepEqual(
    rulerBands(fallback).map((b) => b.zone),
    ['quiet', 'fair', 'good', 'great'],
  );
  assert.deepEqual(rulerBands(pulseRuler(null)), []);
  assert.deepEqual(rulerBands(pulseRuler(null), 0.4), []);
  // Only tokens in the meter's colors: no yellow, orange, pink or blue band left.
  const lib = read('./pulse-ruler.ts');
  assert.doesNotMatch(lib, /c-87b9ff|c-ffd079|c-ff9b64|c-f68cce|pulseZoneColor/);
  assert.doesNotMatch(lib, /#[0-9a-fA-F]{3,8}\b/);
});

test('the top always holds the words: never below On fire or Great', () => {
  // A steady Mac whose minutes vary less than its hours (unusual): the top still covers On fire.
  const ruler = pulseRuler(andrew({ p99Minute: 0.12 }));
  assert.equal(ruler.top, 0.2);
  assert.ok(ruler.top >= ruler.fire);
  // A p99 hour at or below Great isn't a separate word.
  const flat = pulseRuler(andrew({ p99Hour: 0.15 }));
  assert.equal(flat.fire, null);
  assert.equal(pulseZone(0.5, flat), 'great');
});

test("too few warm hours: Model demand's fallback (Gemma's usual, else the class's), else learning", () => {
  // 23 warm hours: not enough for its own scale. Gemma's own usual on this Mac (72 h median).
  const own = pulseRuler(
    andrew({
      hours: 23,
      p50: null,
      p75: null,
      p90: null,
      p99Hour: null,
      avg: null,
      p99Minute: null,
      gemma: { hours: 30, usdPerHour: 0.0637, p25: 0.03, p75: 0.1 },
    }),
  );
  assert.equal(own.source, 'gemma');
  assert.deepEqual(own.levels, { fair: 0.0637 * 0.5, good: 0.0637, great: 0.0637 * 2 });
  assert.equal(own.fire, null);
  assert.equal(own.avg, null);
  assert.equal(own.top, 0.3); // 4 × 6.37¢ = 25.5¢ → 30¢
  assert.equal(FALLBACK_TOP_STEPS, 4);
  // No own Gemma either: the hardware class's typical Gemma pay (the static table).
  const typical = PAY_ZONE_TABLE['M5 Pro|48'].typical;
  const cls = pulseRuler({ hours: 3, models: 1, gemma: null, cell: 'M5 Pro|48' });
  assert.equal(cls.source, 'class');
  assert.equal(cls.levels.good, typical);
  assert.equal(pulseZone(typical * 1.99, cls), 'good');
  assert.equal(pulseZone(typical * 2, cls), 'great');
  assert.equal(pulseZone(typical * 50, cls), 'great'); // no On fire without own hours
  // The network's typical for the class once it has 48 h of windows, as Model demand's zoneTable
  // (nightly check Oct 9: the Pulse read only the static table); fewer windows: the table's.
  const live = (typicalWindows) =>
    pulseRuler({
      hours: 3,
      models: 1,
      gemma: null,
      cell: 'M5 Pro|48',
      classTypicals: {
        'M5 Pro|48': { typical: typical * 1.3, typicalWindows },
      },
    });
  assert.equal(live(400).levels.good, typical * 1.3);
  assert.equal(live(400).top, niceMoneyCeiling(4 * typical * 1.3));
  assert.equal(live(287).levels.good, typical);
  assert.equal(readPulseRuler({ hours: 1, classTypicals: 'x' }).classTypicals, null);
  // Nothing at all: learning, no words, no top (the graph runs to the hour's peak).
  for (const value of [
    undefined,
    null,
    'x',
    { hours: -1 },
    { hours: 2, cell: 'Unknown chip|8' },
  ]) {
    const r = pulseRuler(value);
    assert.equal(r.source, 'learning', JSON.stringify(value));
    assert.equal(r.levels, null);
    assert.equal(r.top, null);
    assert.equal(rulerDial(0.2, r).label, null);
  }
  // The meter then shares the graph's top: the needle still moves, with no word.
  const learning = rulerDial(0.2, { ...pulseRuler(null), top: 0.4 });
  assert.equal(learning.fraction, 0.5);
  assert.equal(learning.label, null);
});

test('pulse.ruler is read defensively', () => {
  assert.equal(readPulseRuler(null), null);
  assert.equal(readPulseRuler({ hours: 'a' }), null);
  const r = readPulseRuler({
    hours: 168,
    p50: -1,
    p75: 'x',
    p90: 0.1,
    normal: { hour: 17.6, ratePerHour: 0.05 },
    gemma: { usdPerHour: 0.06 },
    cell: '',
  });
  assert.equal(r.p50, null);
  assert.equal(r.p75, null);
  assert.equal(r.p90, 0.1);
  assert.deepEqual(r.normal, { hour: 17, ratePerHour: 0.05, hours: 0, days: 0 });
  assert.equal(r.gemma, null);
  assert.equal(r.cell, null);
});

test('the ⓘ says what the scale is, what each word means in ¢ here, and the line underneath', () => {
  const mac = rulerAbout(pulseRuler(andrew()), cents);
  assert.equal(
    mac,
    'The meter is your Mac’s own scale, the same for every model and hour: its last 7 days, all models, 0 to 30¢. ' +
      'Quiet below 6.65¢ (a typical hour), Fair from 6.65¢, Good from 11.46¢ (a top-quarter hour), Great from 15.16¢ (a top-tenth hour), On fire from 19.92¢ (above its best hours). ' +
      'avg 7.76¢ is its average warm hour. Model demand uses the same words. ' +
      'The line under it compares that ¢/h with this Mac’s normal at this hour, every day alike (last 14 days).',
  );
  assert.match(
    rulerAbout(pulseRuler({ hours: 3, cell: 'M5 Pro|48' }), cents),
    /^Until your Mac has 24 warm hours, the meter’s scale is Gemma’s usual pay on Macs like yours \(0\.58¢\), as on Model demand:/,
  );
  assert.match(rulerAbout(pulseRuler(null), cents), /^The meter gets your Mac’s own scale after 24 warm hours;/);
  for (const text of [mac, rulerAbout(pulseRuler(null), cents)])
    assert.doesNotMatch(text, /[Oo]ptimi[sz]er|Terminal|darkbloom /);
});

test('on the card: the ¢ scale, the word, the time-of-day line and the avg mark; no × model average', async () => {
  const React = await import('react');
  const { renderToStaticMarkup } = await import('react-dom/server');
  const { EarningsPulse } = await import(
    pathToFileURL(project + 'components/dashboard/earnings-pulse.tsx').href
  );
  const { AppNavigationProvider } = await import(
    pathToFileURL(project + 'components/dashboard/app-navigation.tsx').href
  );
  const at = 1791403200;
  const win = (rate, seconds) => ({ ratePerHour: rate, microUsd: 1, seconds, end: at });
  const pulse = (ruler, baseline) => ({
    at,
    streamId: 's',
    sessionId: 1,
    status: 'live',
    models: ['gemma-4-26b-qat-4bit'],
    updatedAt: at,
    pollSeconds: 1,
    cacheSeconds: 20,
    windows: { 60: win(0.15, 60), 300: win(0.14, 300), 1800: win(0.1435, 1800), 3600: win(0.13, 3600) },
    // Beta 56's thin Wednesday reference: 14.35¢ was "4.27× On fire" against it.
    baseline: baseline ?? {
      ratePerHour: 0.0309,
      hours: 3,
      days: 3,
      models: ['gemma-4-26b-qat-4bit'],
      scope: 'weekday_hour',
    },
    sessionMicroUsd: 1000,
    events: [],
    ruler,
  });
  const render = (p) =>
    renderToStaticMarkup(
      React.createElement(
        AppNavigationProvider,
        null,
        React.createElement(EarningsPulse, { pulse: p, paused: false, connected: true, at }),
      ),
    );
  const html = render(pulse(andrew()));
  // Model demand's chip, the needle and number in the ¢ line's green, the arc in bands.
  assert.match(
    html,
    /<p class="pulse-intensity"><span class="pay-zone-chip" data-zone="good" data-pulse-zone="good">Good<\/span><\/p>/,
  );
  assert.match(html, /class="pulse-instrument" style="--pulse-color:var\(--c-82efb5\)"/);
  for (const [zone, color] of [
    ['quiet', 'var\\(--c-1c2430\\)'],
    ['fair', 'var\\(--c-275c43\\)'],
    ['good', 'var\\(--c-309c6e\\)'],
    ['great', 'var\\(--c-5fdda3\\)'],
    ['fire', 'var\\(--c-5fdda3\\)'],
  ])
    assert.match(
      html,
      new RegExp(`class="pulse-zone-band" data-zone="${zone}" d="M [^"]+" style="stroke:${color}"`),
    );
  // No value fill on the ¢ arc (the tokens gauge beside it keeps its own).
  const gauge = html.slice(html.indexOf('<svg class="pulse-gauge"'), html.indexOf('</svg>', html.indexOf('<svg class="pulse-gauge"')));
  assert.doesNotMatch(gauge, /pulse-arc-value|pulse-arc-track/);
  assert.match(html, />2\.5× normal for 5 PM \(all days\)</);
  assert.match(html, />2\.5× normal for 5 PM</);
  assert.match(html, /class="pulse-reference-mark">15¢</);
  assert.match(html, />30¢<\/text>/);
  assert.match(html, /class="pulse-avg-mark">avg</);
  // The ⓘ names On fire's level; the meter's word is Good, never beta 56's "4.27× On fire".
  assert.doesNotMatch(html, /model average|historical average|time-adjusted|4\.27|data-pulse-zone="fire"/);
  // In ¢/h's one format, two decimals (paceCents), as Model demand's key writes the same levels.
  assert.match(html, /On fire from 19\.92¢ \(above its best hours\)/);
  assert.match(html, /Good from 11\.46¢ \(a top-quarter hour\)/);
  // The same reading against a very different model baseline reads the same.
  const other = render(
    pulse(andrew(), { ratePerHour: 0.2, hours: 90, days: 20, models: ['x'], scope: 'hour' }),
  );
  const meter = (h) => h.slice(h.indexOf('<svg class="pulse-gauge"'), h.indexOf('pulse-window'));
  assert.equal(meter(other), meter(html));
  // An older collector (no ruler) and no class: no words yet, never an error.
  const old = render(pulse(undefined));
  assert.match(old, /<p class="pulse-intensity is-state">Learning your Mac’s scale<\/p>/);
  assert.doesNotMatch(old, /normal for|pulse-zone-band|pay-zone-chip/);
  assert.match(old, /class="pulse-arc-track"/);
  assert.match(old, /--pulse-color:var\(--c-82efb5\)/);
  // On fire: Great's chip with its own word, the same green needle.
  const fire = render({ ...pulse(andrew()), windows: { ...pulse(andrew()).windows, 1800: win(0.25, 1800) } });
  assert.match(
    fire,
    /<span class="pay-zone-chip" data-zone="great" data-pulse-zone="fire">On fire<\/span>/,
  );
  assert.match(fire, /--pulse-color:var\(--c-82efb5\)/);
});

test('a typed reference or comparison mode never moves the dial’s or the graph’s ¢ top (nightly check Oct 8)', () => {
  // Beta 56 held the hour graph's top per session and model (hero-pace.tsx held.current) while
  // the dial took 4× the reference on every render, so a Custom reference of $0.50 → $0.05 left
  // the graph at $2/h and the dial at $0.20/h. Here both read the money ruler's one top.
  const card = read('../components/dashboard/earnings-pulse.tsx');
  const graph = read('../components/dashboard/hero-pace.tsx');
  // The graph's top: the ruler's (held per session and day, never per reference or mode).
  assert.match(
    card,
    /const paceLine = useHeroPace\(\s*pulse,\s*paused,\s*viewActive && visible,\s*connected,\s*ruler\.top,\s*ruler\.avg,\s*\);/,
  );
  assert.match(graph, /const scale = paceTop\(rulerTop, points, rate, end\);/);
  assert.doesNotMatch(graph, /held\.current|useRef<number/);
  // The dial's top: the graph's own scale.
  assert.match(card, /const dial = rulerDial\(rate, \{ \.\.\.ruler, top: paceLine\.scale \}, settled\);/);
  // The held top's key has nothing from the reference; the reference only feeds the × line.
  const key = /const topKey = (`[^`]+`)/.exec(card)?.[1] ?? '';
  assert.ok(key, 'topKey');
  assert.doesNotMatch(key, /comparison|reference|basis/i);
  assert.doesNotMatch(
    card.slice(card.indexOf('const paceLine = useHeroPace('), card.indexOf('const dial = rulerDial(')),
    /reference|basis|comparison/,
  );
  // The ruler itself takes no reference: the same top whatever was typed.
  assert.equal(pulseRuler(andrew()).top, 0.3);
});

// User enablement, Oct 16: say where the word comes from and when it becomes this Mac's own.
const { pulseLearning, ratingMinutes, scaleHours } =
  await import('./pulse-learning.ts');
const { PULSE_SETTLE_SECONDS, pulseSettled } =
  await import('./earnings-pulse.ts');

test('the rating count is what is left of the 10 warm minutes, the scale count what is left of the 24 warm hours', () => {
  assert.equal(ratingMinutes(0) * 60, PULSE_SETTLE_SECONDS);
  assert.deepEqual(
    [0, 60, 61, 120, 540, 599].map(ratingMinutes),
    [10, 9, 9, 8, 1, 1],
  );
  for (const bad of [null, undefined, Number.NaN, -5])
    assert.equal(ratingMinutes(bad), 10);
  // It counts only while the window is unsettled, and never to zero.
  assert.equal(pulseSettled('1800', 599), false);
  assert.equal(pulseSettled('1800', 600), true);
  assert.equal(pulseSettled('300', 0), true);
  assert.deepEqual([0, 3, 23, 23.9, 24, 168].map(scaleHours), [
    24,
    21,
    1,
    1,
    null,
    null,
  ]);
  for (const bad of [null, undefined, Number.NaN])
    assert.equal(scaleHours(bad), null);
  // The count ends where the ruler turns to this Mac's own hours (cardYardstick's 24).
  assert.equal(pulseRuler(andrew({ hours: 23 })).source, 'class');
  assert.equal(scaleHours(23), 1);
  assert.equal(pulseRuler(andrew({ hours: 24 })).source, 'mac');
  assert.equal(scaleHours(24), null);
});

test('chips show only while the Mac is learning: a new Mac, a Mac with no class, a Mac on its own scale', () => {
  const chips = (over = {}) =>
    pulseLearning({
      ruler: { source: 'class', hours: 3 },
      known: true,
      live: true,
      settled: true,
      warmSeconds: 1800,
      rated: true,
      ...over,
    });
  const text = (over) => chips(over).map((chip) => chip.text);
  // Minute 1: no word yet, so the count to it and the count to the Mac's own scale.
  assert.deepEqual(
    text({
      settled: false,
      warmSeconds: 60,
      rated: false,
      ruler: { source: 'class', hours: 0 },
    }),
    ['Rating in 9 min', 'Your scale in 24 warm h'],
  );
  // Rated on Macs like yours with 3 warm hours: where it comes from, and when it is yours.
  assert.deepEqual(text(), ['Macs like yours', 'Your scale in 21 warm h']);
  assert.deepEqual(
    chips().map((chip) => chip.kind),
    ['borrowed', 'count'],
  );
  // No class for this Mac: no word, only the count.
  assert.deepEqual(
    text({ rated: false, ruler: { source: 'learning', hours: 3 } }),
    ['Your scale in 21 warm h'],
  );
  // Gemma on this Mac needs its own 24 hours: "Your Mac", and nothing left to count.
  assert.deepEqual(text({ ruler: { source: 'gemma', hours: 24 } }), [
    'Your Mac',
  ]);
  // 24 warm hours that paid too little to rate stay on the class, with no count.
  assert.deepEqual(text({ ruler: { source: 'class', hours: 30 } }), [
    'Macs like yours',
  ]);
  // Its own scale: none, even right after a restart, except the count to the next rating.
  assert.deepEqual(text({ ruler: { source: 'mac', hours: 30 } }), []);
  // The owner's levels, or none set yet, are not learned: no chips.
  assert.deepEqual(text({ ruler: { source: 'mine', hours: 3 } }), []);
  assert.deepEqual(text({ ruler: { source: 'unset', hours: 0 } }), []);
  assert.deepEqual(
    text({
      ruler: { source: 'mac', hours: 30 },
      settled: false,
      warmSeconds: 120,
      rated: false,
    }),
    ['Rating in 8 min'],
  );
  // Nothing while waiting or while a request runs; no scale chips before the collector has
  // read the ruler (its first snapshot after a launch holds zero hours).
  assert.deepEqual(text({ live: false }), []);
  assert.deepEqual(text({ known: false }), []);
  assert.deepEqual(
    text({ known: false, settled: false, warmSeconds: 0, rated: false }),
    ['Rating in 10 min'],
  );
});

test('the card puts the chips between the word and the time-of-day line, and says the rest of "settling in" only there', async () => {
  const React = await import('react');
  const { renderToStaticMarkup } = await import('react-dom/server');
  const { EarningsPulse } = await import(
    pathToFileURL(project + 'components/dashboard/earnings-pulse.tsx').href
  );
  const { AppNavigationProvider } = await import(
    pathToFileURL(project + 'components/dashboard/app-navigation.tsx').href
  );
  const at = 1791403200;
  const win = (rate, seconds) => ({
    ratePerHour: rate,
    microUsd: 1,
    seconds,
    end: at,
  });
  const pulse = (ruler, warm = 1800) => ({
    at,
    streamId: 's',
    sessionId: 1,
    status: 'live',
    models: ['gemma-4-26b-qat-4bit'],
    updatedAt: at,
    pollSeconds: 1,
    cacheSeconds: 20,
    windows: {
      60: win(0.15, 60),
      300: win(0.14, 300),
      1800: win(0.1435, warm),
      3600: win(0.13, warm),
    },
    baseline: null,
    sessionMicroUsd: 1000,
    events: [],
    ruler,
  });
  const render = (p) =>
    renderToStaticMarkup(
      React.createElement(
        AppNavigationProvider,
        null,
        React.createElement(EarningsPulse, {
          pulse: p,
          paused: false,
          connected: true,
          at,
        }),
      ),
    );
  const young = andrew({
    hours: 3,
    models: 1,
    p50: null,
    p75: null,
    p90: null,
    p99Hour: null,
    avg: null,
    p99Minute: null,
    normal: null,
    gemma: { hours: 0, usdPerHour: null, p25: null, p75: null },
  });
  // Rated on Macs like yours with 3 warm hours.
  assert.match(
    render(pulse(young)),
    /<p class="pulse-intensity"><span class="pay-zone-chip"[^>]*>[A-Za-z ]+<\/span><\/p><div class="pulse-scale-chips"><span class="pulse-scale-chip" data-kind="borrowed">Macs like yours<\/span><span class="pulse-scale-chip" data-kind="count">Your scale in 21 warm h<\/span><\/div><div class="pulse-comparison pulse-comparison-meter">/,
  );
  // Minute 1: the short word, with the count to the rating.
  const early = render(pulse(young, 60));
  assert.match(
    early,
    /<p class="pulse-intensity is-state">Settling in<\/p><div class="pulse-scale-chips"><span class="pulse-scale-chip" data-kind="count">Rating in 9 min<\/span><span class="pulse-scale-chip" data-kind="count">Your scale in 21 warm h<\/span><\/div>/,
  );
  assert.doesNotMatch(early, /rating after 10 warm minutes/);
  // A Mac on its own scale, and an older collector's reading, show no scale chips.
  const own = andrew({
    gemma: { hours: 120, usdPerHour: 0.07, p25: 0.05, p75: 0.09 },
  });
  assert.doesNotMatch(render(pulse(own)), /pulse-scale-chip/);
  assert.doesNotMatch(render(pulse(undefined)), /pulse-scale-chip/);
  // The card reads the raw ruler for "the collector has read it", and nothing else for chips.
  const card = read('../components/dashboard/earnings-pulse.tsx');
  assert.match(
    card,
    /known: readPulseRuler\(pulse\?\.ruler\)\?\.gemma != null,/,
  );
  assert.doesNotMatch(card, /rating after 10 warm minutes/);
});
