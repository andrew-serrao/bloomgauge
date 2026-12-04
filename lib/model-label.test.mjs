import test from 'node:test';
import assert from 'node:assert/strict';
import { modelLabel } from './model-label.ts';

test('one readable name per model id', () => {
  for (const [id, label] of [
    ['gemma-4-26b-qat-4bit', 'Gemma 4 26B'],
    ['gpt-oss-20b', 'GPT-OSS 20B'],
    ['qwen3.6-35b-a3b-vl-mtp-mxfp8', 'Qwen 3.6 35B A3B VL MTP'],
    ['nemotron-3.5-lightning', 'Nemotron 3.5 Lightning'],
    ['gemma-3n-e4b-it-bf16', 'Gemma 3n E4B IT'],
  ])
    assert.equal(modelLabel(id), label);
});

test('same-named variants in one list get their quantization, others keep the short name', async () => {
  const { distinctLabels, quantLabel } = await import('./model-label.ts');
  const ids = [
    'gemma-4-26b',
    'gemma-4-26b-8bit',
    'gemma-4-26b-qat-4bit',
    'gpt-oss-20b',
  ];
  const label = distinctLabels(ids);
  assert.deepEqual(ids.map(label), [
    'Gemma 4 26B',
    'Gemma 4 26B 8-bit',
    'Gemma 4 26B QAT 4-bit',
    'GPT-OSS 20B',
  ]);
  assert.equal(
    distinctLabels(['gemma-4-26b-qat-4bit', 'gpt-oss-20b'])(
      'gemma-4-26b-qat-4bit',
    ),
    'Gemma 4 26B',
  );
  assert.equal(quantLabel('qwen3.6-35b-a3b-vl-mtp-mxfp8'), 'MXFP8');
  assert.equal(quantLabel('gemma-3n-e4b-it-bf16'), 'BF16');
  assert.equal(quantLabel('gpt-oss-20b'), '');
});

test('one name per model: Darkbloom’s catalog name once the app has seen it, else from the id', async () => {
  const { modelLabel, idLabel, rememberModelNames, forgetModelNames } =
    await import('./model-label.ts');
  // From the id: no org prefix, no quantization word inside it, the size always kept, and
  // the family word spaced from its version as the catalog writes it ("Qwen 3.5 9B").
  assert.equal(idLabel('EigenLabs/Qwen3.8-27B-4bit-mtp'), 'Qwen 3.8 27B MTP');
  assert.equal(idLabel('Qwen3.5-9B'), 'Qwen 3.5 9B');
  assert.equal(idLabel('qwen3.5-35b-a3b'), 'Qwen 3.5 35B A3B');
  // Rules showed "Qwen 3.5" and "Qwen3.5" for these two (Oct 6): never one name for both.
  rememberModelNames([
    { id: 'Qwen3.5-9B', name: 'Qwen 3.5 9B' },
    { id: 'qwen3.5-35b-a3b', name: 'Qwen3.5 35B A3B' },
  ]);
  rememberModelNames({
    'EigenLabs/Qwen3.8-27B-4bit-mtp': 'Qwen 3.8 27B',
    'gpt-oss-20b': 'gpt-oss-20b', // no catalog: the id itself, ignored
    'gemma-4-26b-qat-4bit': '  ', // blank, ignored
    'odd-model': 'another-raw-id', // id-like, ignored
  });
  assert.equal(modelLabel('Qwen3.5-9B'), 'Qwen 3.5 9B');
  // The catalog's own "Qwen3.5 35B A3B" is spelled like the rest of its family.
  assert.equal(modelLabel('qwen3.5-35b-a3b'), 'Qwen 3.5 35B A3B');
  assert.equal(modelLabel('EigenLabs/Qwen3.8-27B-4bit-mtp'), 'Qwen 3.8 27B');
  assert.equal(modelLabel('gpt-oss-20b'), 'GPT-OSS 20B');
  assert.equal(modelLabel('gemma-4-26b-qat-4bit'), 'Gemma 4 26B');
  assert.equal(modelLabel('odd-model'), 'Odd Model');
  rememberModelNames(null);
  rememberModelNames({ 'Qwen3.5-9B': 7 });
  assert.equal(modelLabel('Qwen3.5-9B'), 'Qwen 3.5 9B');
  forgetModelNames();
  // Without the catalog, the id's name is the catalog's spelling too (the phone, Oct 6).
  assert.equal(modelLabel('Qwen3.5-9B'), 'Qwen 3.5 9B');
});

test('raw ids in a backend sentence read as model names; other words are left alone', async () => {
  const { labelIds } = await import('./model-label.ts');
  const ids = [
    'gemma-4-26b-qat-4bit',
    'qwen3.6-35b-a3b-vl-mtp-mxfp8',
    'gpt',
    null,
  ];
  assert.equal(
    labelIds(
      'Holding home model gemma-4-26b-qat-4bit (best paid on this Mac).',
      ids,
    ),
    'Holding home model Gemma 4 26B (best paid on this Mac).',
  );
  assert.equal(
    labelIds('Loading qwen3.6-35b-a3b-vl-mtp-mxfp8', ids),
    'Loading Qwen 3.6 35B A3B VL MTP',
  );
  assert.equal(labelIds('gpt stays a word', ids), 'gpt stays a word');
});

test('an id is replaced only whole, never inside a longer id or word', async () => {
  const { labelIds } = await import('./model-label.ts');
  const label = (id) => ({ 'gemma-4-26b': 'Gemma 4 26B' })[id] ?? id;
  assert.equal(
    labelIds(
      'Loading gemma-4-26b-8bit; gemma-4-26b is home.',
      ['gemma-4-26b'],
      label,
    ),
    'Loading gemma-4-26b-8bit; Gemma 4 26B is home.',
  );
  assert.equal(
    labelIds(
      'x/gemma-4-26b and (gemma-4-26b), gemma-4-26b.',
      ['gemma-4-26b'],
      label,
    ),
    'x/gemma-4-26b and (Gemma 4 26B), Gemma 4 26B.',
  );
  assert.equal(labelIds('gemma-4-26b', ['gemma-4-26b'], label), 'Gemma 4 26B');
});

test('one spelling per family: the family word spaced from its version, nothing else moved', async () => {
  const { modelName, idLabel } = await import('./model-label.ts');
  for (const [name, spelled] of [
    ['Qwen3.5 35B A3B', 'Qwen 3.5 35B A3B'],
    ['Qwen 3.5 9B', 'Qwen 3.5 9B'],
    ['Qwen3 VL 30B', 'Qwen 3 VL 30B'],
    ['Qwen3.8', 'Qwen 3.8'],
    ['Gemma 3n E4B IT', 'Gemma 3n E4B IT'],
    ['Gemma3n E4B', 'Gemma3n E4B'], // not a plain version number: left alone
    ['GPT-OSS 20B', 'GPT-OSS 20B'],
    ['Xiaomi: MiMo-V2.6-Flash', 'Xiaomi: MiMo-V2.6-Flash'],
    ['R1 Distill', 'R1 Distill'], // one letter is no family word
    ['Nemotron 3.5 Lightning', 'Nemotron 3.5 Lightning'],
  ])
    assert.equal(modelName(name), spelled, name);
  // The id's name and the catalog's name of the same model now match on every screen.
  assert.equal(idLabel('qwen3.5-35b-a3b'), modelName('Qwen3.5 35B A3B'));
  assert.equal(idLabel('Qwen3.5-9B'), 'Qwen 3.5 9B');
});

test('the Python side writes the same name for every id in the shared cases', async () => {
  const { readFileSync } = await import('node:fs');
  const { idLabel } = await import('./model-label.ts');
  const { cases } = JSON.parse(
    readFileSync(new URL('../native/model_label_cases.json', import.meta.url), 'utf8'),
  );
  for (const [id, label] of cases) assert.equal(idLabel(id), label, id);
});

test('a model no code names reads from the catalog, else from its id (Inkling 2 Mini)', async () => {
  const { modelLabel, rememberModelNames, forgetModelNames } =
    await import('./model-label.ts');
  const id = 'thinkingmachines/Inkling-2-Mini';
  forgetModelNames();
  assert.equal(modelLabel(id), 'Inkling 2 Mini'); // org prefix dropped
  rememberModelNames([{ id, name: 'Thinking Machines: Inkling 2 Mini' }]);
  assert.equal(modelLabel(id), 'Thinking Machines: Inkling 2 Mini');
  forgetModelNames();
});
