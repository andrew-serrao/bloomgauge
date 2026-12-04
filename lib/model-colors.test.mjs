import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

test('a model keeps its colour under another spelling (JMe, Oct 4)', () => {
  // model-earnings.ts imports without extensions, so check its looseId rule directly.
  const src = read('./model-earnings.ts');
  const rule = src.match(/function looseId\(model: string\): string \{\n\s*return (.+);\n\}/);
  assert.ok(rule, 'looseId');
  const looseId = new Function('model', `return ${rule[1]};`);
  assert.equal(looseId('EigenLabs/Qwen3.8-27B-4bit-mtp'), 'qwen3.8-27b-4bit-mtp');
  assert.equal(looseId('qwen3.8-27b-4bit-mtp'), 'qwen3.8-27b-4bit-mtp');
  assert.equal(looseId('GPT-OSS-20B'), 'gpt-oss-20b');
  assert.match(src, /if \(Object\.hasOwn\(knownLoose, loose\)\) return knownLoose\[loose\];/);
});

test('Model history draws the selected model in its own colour', () => {
  assert.match(read('../components/dashboard/model-history.tsx'), /modelColor\(selected\.id\)/);
});
