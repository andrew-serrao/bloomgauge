// The Pulse meter's per-model lines (59): a pair with one model that can't load.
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
const { modelLines } = await import('./model-lines.ts');
const name = (id) => ({ nemo: 'Nemotron 3.5 Lightning', qwen: 'Qwen 3.5 9B' })[id] ?? id;

test('a pair with one model refused for memory shows both lines with the GB numbers', () => {
  const view = modelLines(
    {
      status: 'partial',
      perModel: [
        { model: 'nemo', loaded: false, reason: 'memory', needGB: 27.8, freeGB: 19.6 },
        { model: 'qwen', loaded: true, reason: null },
      ],
    },
    name,
  );
  assert.deepEqual(
    view.lines.map((l) => `${l.name}: ${l.text}`),
    ['Nemotron 3.5 Lightning: Not loaded · needs 27.8 GB, 19.6 GB free', 'Qwen 3.5 9B: Loaded'],
  );
  assert.equal(view.recheck, false);
});

test('one loaded model shows no line; one cold model does', () => {
  assert.deepEqual(modelLines({ perModel: [{ model: 'qwen', loaded: true }] }, name).lines, []);
  assert.deepEqual(
    modelLines({ perModel: [{ model: 'qwen', loaded: false, reason: 'loading' }] }, name).lines.map(
      (l) => l.text,
    ),
    ['Loading'],
  );
});

test('an unchecked warm-up offers Re-check; bad input shows nothing', () => {
  const view = modelLines(
    { verify: 'unchecked', perModel: [{ model: 'qwen', loaded: true }] },
    name,
  );
  assert.equal(view.recheck, true);
  assert.deepEqual(modelLines(null), { lines: [], recheck: false });
  assert.deepEqual(modelLines({ perModel: 'x', verify: 'unchecked' }), { lines: [], recheck: false });
  assert.equal(
    modelLines({ perModel: [{ model: 'nemo', loaded: false, reason: 'memory' }] }, name).lines[0].text,
    'Not loaded · not enough memory',
  );
});

// 1.61 G3: with a switch readout the model line says where the model is now, and a memory
// number appears only when it is from the current attempt, with its time.
const attempt = { since: 1000, timeZone: 'America/Chicago' };
const refused = (at) => ({
  perModel: [
    {
      model: 'nemo',
      loaded: false,
      reason: 'memory',
      needGB: 18,
      freeGB: 13.5,
      at,
    },
  ],
});

test('with a readout a memory number needs the current attempt’s time and shows it', () => {
  const text = (at, a = attempt) =>
    modelLines(refused(at), name, { lead: null, attempt: a }).lines[0].text;
  // 1792016705 s is 5:25:05 PM in Chicago.
  assert.equal(
    text(1792016705, { since: 1792016000, timeZone: 'America/Chicago' }),
    'Not loaded · needs 18.0 GB, 13.5 GB free (5:25:05 PM)',
  );
  // An older attempt, or a number with no time at all, shows no number.
  assert.equal(text(900), 'Not loaded · not enough memory');
  assert.equal(text(undefined), 'Not loaded · not enough memory');
  assert.equal(text(null), 'Not loaded · not enough memory');
  assert.equal(text('5:25 PM'), 'Not loaded · not enough memory');
  // No attempt boundary known: any timed number counts, still labelled.
  assert.match(
    text(1000, { since: null, timeZone: 'America/Chicago' }),
    /\(\d+:\d\d:\d\d [AP]M\)$/,
  );
  // Without a readout nothing changes: the number shows as before, with no time.
  assert.equal(
    modelLines(refused(900), name).lines[0].text,
    'Not loaded · needs 18.0 GB, 13.5 GB free',
  );
});

test('the readout’s own line leads, always shown, and replaces that model’s row', () => {
  const lead = {
    model: 'qwen',
    name: 'Qwen 3.5 9B',
    loaded: true,
    checking: false,
    text: 'Loaded',
  };
  const only = modelLines(
    { perModel: [{ model: 'qwen', loaded: true }] },
    name,
    {
      lead,
      attempt,
    },
  );
  assert.deepEqual(
    only.lines.map((l) => [l.name, l.text, l.lead]),
    [['Qwen 3.5 9B', 'Loaded', true]],
  );
  // Nothing in the tracking at all: the readout's line is still there.
  assert.equal(modelLines(null, name, { lead, attempt }).lines.length, 1);
  // A pair: the readout's model first, the other model's own row after it.
  const pair = modelLines(
    {
      verify: 'unchecked',
      perModel: [
        { model: 'qwen', loaded: false, reason: 'loading' },
        {
          model: 'nemo',
          loaded: false,
          reason: 'memory',
          needGB: 18,
          freeGB: 13.5,
        },
      ],
    },
    name,
    { lead, attempt },
  );
  assert.deepEqual(
    pair.lines.map((l) => `${l.name}: ${l.text}`),
    [
      'Qwen 3.5 9B: Loaded',
      'Nemotron 3.5 Lightning: Not loaded · not enough memory',
    ],
  );
  assert.equal(pair.recheck, true);
  // A readout that names no model leaves the older rule (one loaded model: no line).
  assert.deepEqual(
    modelLines({ perModel: [{ model: 'qwen', loaded: true }] }, name, {
      lead: null,
      attempt,
    }).lines,
    [],
  );
});
