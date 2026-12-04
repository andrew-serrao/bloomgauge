// The spot price (Jason Gavris; Andrew, Oct 6): Charts → Price reads /api/spot-price; a price the
// list doesn't carry is "—", never $0. (The Pulse card's one price line left in Oct 7, deleted in 58.)
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const read = (file) => fs.readFileSync(new URL(file, import.meta.url), 'utf8');
const { axisDigits, priceInfo, priceText, readSpotPrice, SPOT_PRICE_HOURS } =
  await import('./spot-price.ts');

const answer = (current, history = []) => ({
  model: 'gemma-4-26b-qat-4bit',
  current: {
    inputUSDPerMillion: 0.042,
    outputUSDPerMillion: 0.22,
    at: 100,
    fresh: true,
    status: 'current',
    ...current,
  },
  fields: ['at', 'inputUSDPerMillion', 'outputUSDPerMillion'],
  history,
  since: 0,
  until: 86400,
});

test('price text keeps three decimals under ten cents, two above; no price is a dash', () => {
  assert.equal(priceText(0.042), '$0.042');
  assert.equal(priceText(0.05), '$0.050');
  assert.equal(priceText(0.22), '$0.22');
  assert.equal(priceText(2.2), '$2.20');
  assert.equal(priceText(0), '$0');
  assert.equal(priceText(null), '—');
  assert.equal(priceText(undefined), '—');
  assert.equal(priceText(NaN), '—');
  // An axis: every tick with the same decimals, zero included.
  assert.equal(priceText(0, 2), '$0.00');
  assert.equal(priceText(0.125, 2), '$0.13');
  assert.equal(priceText(0.042, 3), '$0.042');
  assert.equal(axisDigits(0.25), 2);
  assert.equal(axisDigits(0.05), 3);
});

test('the reader keeps only well-formed answers and sorts the day', () => {
  assert.equal(readSpotPrice(null), null);
  assert.equal(readSpotPrice({}), null);
  assert.equal(readSpotPrice({ model: 5 }), null);
  const r = readSpotPrice(
    answer({}, [
      [600, 0.04, 0.2],
      [0, 0.042, 0.22],
      [300, null, 0.21],
      ['x', 1, 1],
      [900, -1, 'y'],
    ]),
  );
  assert.deepEqual(r.history, [
    { at: 0, input: 0.042, output: 0.22 },
    { at: 300, input: null, output: 0.21 },
    { at: 600, input: 0.04, output: 0.2 },
    { at: 900, input: null, output: null },
  ]);
  assert.equal(r.current.status, 'current');
  assert.equal(
    readSpotPrice(answer({ status: 'odd' })).current.status,
    'unlisted',
  );
  assert.equal(SPOT_PRICE_HOURS, 168);
});

test('behind the ⓘ: the source, and why there is no price', () => {
  assert.match(
    priceInfo('Gemma 4 26B', readSpotPrice(answer({})).current),
    /^What Darkbloom pays per token for Gemma 4 26B right now, from the public price list; OpenRouter prices prompt and completion tokens differently\.$/,
  );
  assert.match(priceInfo('X', null), /doesn't carry a price for X yet/);
  assert.match(priceInfo(null, null), /the model this Mac serves/);
  assert.match(priceInfo('X', { status: 'invalid' }), /couldn't be read/);
  assert.match(priceInfo('X', { status: 'stale' }), /hasn't refreshed/);
  for (const text of [priceInfo('X', null)])
    assert.doesNotMatch(text, /Optimizer|Terminal/);
});

test('placement: no price line on the Pulse card (Andrew, Oct 7); a model’s week opens from Analysis › Network › What each model pays (1.63)', () => {
  const hero = read('../components/dashboard/earnings-pulse.tsx');
  assert.equal(hero.indexOf('<HeroPriceLine'), -1);
  const prices = read('../components/dashboard/analysis-demand.tsx');
  const panel = prices.slice(prices.indexOf('export function ModelPrices'));
  // Folded on Network (pass 3): the fold row carries #price, the card only when it stands alone.
  assert.match(panel, /id=\{bare \? undefined : 'price'\}/);
  assert.match(
    read('../components/dashboard/network-tab.tsx'),
    /<LazyFold\s+id="price"\s+label="What each model pays"/,
  );
  assert.match(
    panel,
    /\{open === m\.model && \(\s*<SpotPriceChart\s+model=\{m\.model\}/,
  );
  const chart = read('../components/dashboard/spot-price-chart.tsx');
  // One #price on the page: What each model pays carries it.
  assert.doesNotMatch(chart, /id="price"/);
  assert.match(chart, /hours=\$\{SPOT_PRICE_HOURS\}/);
  assert.match(chart, /priceText\(t\.v, chart\.digits\)/);
  // Two series on one axis, a legend, a hover readout and a table.
  assert.match(chart, /spot-price-legend/);
  assert.match(chart, /As a table/);
  assert.match(chart, /onMouseMove=\{onMove\}/);
  assert.doesNotMatch(chart, /Optimizer|Terminal/);
  // The collector serves the endpoint to the phone too (no remote_view refusal).
  const collector = read('../native/collector.py');
  const route = collector.slice(
    collector.indexOf("if path == '/api/spot-price':"),
  );
  assert.doesNotMatch(
    route.slice(0, route.indexOf('self.respond_json(data)')),
    /remote_view/,
  );
  assert.match(read('../native/bundle-resources.txt'), /^spot_price\.py$/m);
});
