import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ANALYSIS_COMPARE_EVENT,
  consumeAnalysisCompare,
  requestAnalysisCompare,
} from './analysis-intent.ts';

function withWindow(run) {
  const old = globalThis.window;
  globalThis.window = new EventTarget();
  try {
    return run(globalThis.window);
  } finally {
    if (old === undefined) delete globalThis.window;
    else globalThis.window = old;
  }
}

test('a request waits until the Analysis page takes it, once', () =>
  withWindow(() => {
    assert.equal(consumeAnalysisCompare(), null);
    requestAnalysisCompare('gemma-4-26b-qat-4bit');
    assert.deepEqual(consumeAnalysisCompare(), {
      model: 'gemma-4-26b-qat-4bit',
    });
    assert.equal(consumeAnalysisCompare(), null);
  }));

test('a request without a model just opens the table', () =>
  withWindow(() => {
    requestAnalysisCompare();
    assert.deepEqual(consumeAnalysisCompare(), { model: null });
    requestAnalysisCompare('');
    assert.deepEqual(consumeAnalysisCompare(), { model: null });
    requestAnalysisCompare('x'.repeat(513));
    assert.deepEqual(consumeAnalysisCompare(), { model: null });
  }));

test('an open Analysis page hears the request, and the newest one wins', () =>
  withWindow((window) => {
    const heard = [];
    window.addEventListener(ANALYSIS_COMPARE_EVENT, () =>
      heard.push(consumeAnalysisCompare()),
    );
    requestAnalysisCompare('gpt-oss-20b');
    requestAnalysisCompare('qwen3.5-35b-a3b');
    assert.deepEqual(heard, [
      { model: 'gpt-oss-20b' },
      { model: 'qwen3.5-35b-a3b' },
    ]);
    assert.equal(consumeAnalysisCompare(), null);
  }));
