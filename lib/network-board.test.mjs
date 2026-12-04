// Analysis › Network (1.63): every model's price per token, and the network's day.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const {
  busyHourUSD,
  networkLabels,
  priceHeadline,
  readNetworkBoard,
  shortCount,
  timesText,
  weekMove,
} = await import('./network-board.ts');
const { distinctLabels } = await import('./model-label.ts');

const price = (model, input, output, weekAgo = null) => ({
  model,
  inputUSDPerMillion: input,
  outputUSDPerMillion: output,
  weekAgo,
});
const label = (id) =>
  ({ qwen: 'Qwen 3.8 27B', gemma: 'Gemma 4 26B', gpt: 'GPT-OSS 20B' })[id] ??
  id;

test('the board is read defensively: a malformed model row is left out, never priced at 0', () => {
  const board = readNetworkBoard({
    prices: {
      at: 100,
      fresh: true,
      models: [
        price('qwen', 0.035, 2.2, {
          inputUSDPerMillion: 0.03,
          outputUSDPerMillion: 2,
        }),
        price('broken', 'x', 1),
        price('gemma', 0.042, 0.22, {
          inputUSDPerMillion: -1,
          outputUSDPerMillion: 0.2,
        }),
        null,
      ],
    },
    day: {
      requests: 4310000,
      promptTokens: null,
      outputTokens: 5,
      coveredSeconds: 3600,
    },
  });
  assert.deepEqual(
    board.prices.models.map((m) => m.model),
    ['qwen', 'gemma'],
  );
  assert.equal(board.prices.models[1].weekAgo, null);
  assert.equal(board.day.promptTokens, null);
  assert.equal(board.day.coveredSeconds, 3600);
  for (const bad of [
    null,
    [],
    {},
    { prices: {}, day: {} },
    { prices: { models: [] } },
  ])
    assert.equal(readNetworkBoard(bad), null);
});

test('the headline names the highest price per word, never as pay (Models has pay per hour)', () => {
  const models = [
    price('qwen', 0.035, 2.2),
    price('gemma', 0.042, 0.22),
    price('gpt', 0.018, 0.09),
  ];
  // The 1.62 review: "Qwen 3.8 27B pays 10× Gemma 4 26B per word written" read as "switch to
  // Qwen" while Models said Gemma pays this Mac best.
  assert.equal(
    priceHeadline(models, 'gemma', label),
    'Per word written, Qwen 3.8 27B has the highest price.',
  );
  assert.equal(
    priceHeadline(models, 'qwen', label),
    'Per word written, Qwen 3.8 27B has the highest price, and this Mac serves it.',
  );
  assert.equal(
    priceHeadline(models, null, label),
    priceHeadline(models, 'gemma', label),
  );
  for (const m of [null, 'gemma', 'qwen'])
    assert.doesNotMatch(priceHeadline(models, m, label), /pays|×/);
  // One model, or no price: no headline.
  assert.equal(priceHeadline([price('a', 1, 1)], null, label), null);
  assert.equal(
    priceHeadline([price('a', 1, 0), price('b', 1, 0)], null, label),
    null,
  );
  assert.equal(timesText(2.46), '2.5×');
  assert.equal(timesText(24.4), '24×');
});

test('Network names the model this Mac serves as everywhere else; a variant keeps its quantization', () => {
  const ids = [
    'gemma-4-26b',
    'gemma-4-26b-8bit',
    'gemma-4-26b-qat-4bit',
    'gpt-oss-20b',
  ];
  const short = (id) =>
    id.startsWith('gemma') ? 'Gemma 4 26B' : 'GPT-OSS 20B';
  const distinct = distinctLabels(ids, short);
  const name = networkLabels('gemma-4-26b-qat-4bit', short, distinct);
  assert.equal(name('gemma-4-26b-qat-4bit'), 'Gemma 4 26B');
  assert.equal(name('gemma-4-26b-8bit'), 'Gemma 4 26B 8-bit');
  // No quantization to tell it apart: its id, never a second "Gemma 4 26B".
  assert.equal(name('gemma-4-26b'), 'gemma-4-26b');
  assert.equal(name('gpt-oss-20b'), 'GPT-OSS 20B');
  // Serving nothing: the distinct labels as before.
  const none = networkLabels(null, short, distinct);
  for (const id of ids) assert.equal(none(id), distinct(id));
});

test('a week’s move needs at least 1%; a busy hour is speed × output price, a ceiling', () => {
  assert.equal(
    weekMove(
      price('a', 0, 2.2, { inputUSDPerMillion: 0, outputUSDPerMillion: 2 }),
    ),
    'up',
  );
  assert.equal(
    weekMove(
      price('a', 0, 1.8, { inputUSDPerMillion: 0, outputUSDPerMillion: 2 }),
    ),
    'down',
  );
  assert.equal(
    weekMove(
      price('a', 0, 2.01, { inputUSDPerMillion: 0, outputUSDPerMillion: 2 }),
    ),
    null,
  );
  assert.equal(weekMove(price('a', 0, 2)), null);
  // 50 tokens a second for an hour at $2.20 per million: about 40¢.
  assert.ok(Math.abs(busyHourUSD(50, 2.2) - 0.396) < 1e-9);
  for (const [tps, usd] of [
    [null, 1],
    [0, 1],
    [50, null],
    [Number.NaN, 1],
  ])
    assert.equal(busyHourUSD(tps, usd), null);
  assert.equal(shortCount(4310000), '4.31M');
  assert.equal(shortCount(11490000000), '11.5B');
  assert.equal(shortCount(609), '609');
  // One "k" case across Analysis (Activity's 365k, Network's 669k).
  assert.equal(shortCount(669000), '669k');
  assert.equal(shortCount(null), '—');
});

test('the collector serves the board to the phone too, and bundles it', () => {
  const collector = readFileSync(
    new URL('../native/collector.py', import.meta.url),
    'utf8',
  );
  const route = collector.slice(
    collector.indexOf("if path == '/api/network/board':"),
  );
  assert.match(route.slice(0, 400), /network_board\.report\(/);
  assert.doesNotMatch(
    route.slice(0, route.indexOf('self.respond_json(data)')),
    /remote_view/,
  );
  assert.match(
    readFileSync(
      new URL('../native/bundle-resources.txt', import.meta.url),
      'utf8',
    ),
    /^network_board\.py$/m,
  );
});
