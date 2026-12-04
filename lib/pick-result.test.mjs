import test from 'node:test';
import assert from 'node:assert/strict';
import { pickResultStillTrue } from './manual-control.ts';

const failed = { status: 'failed', model: 'gemma-4-26b-qat-4bit' };

test('a failed pick stays while another model serves', () => {
  assert.equal(pickResultStillTrue(failed, ['qwen3.5-9b']), true);
  assert.equal(pickResultStillTrue({ ...failed, status: 'cancelled' }, []), true);
});

test('it goes once the picked model is the one serving (Oct 21: Gemma came back)', () => {
  assert.equal(pickResultStillTrue(failed, ['gemma-4-26b-qat-4bit']), false);
  assert.equal(
    pickResultStillTrue(failed, ['other', 'gemma-4-26b-qat-4bit']),
    false,
  );
});

test('a pick that went back to the old model keeps its card; other states and none show nothing', () => {
  assert.equal(
    pickResultStillTrue({ ...failed, recovered: true }, ['gemma-4-26b-qat-4bit']),
    true,
  );
  assert.equal(pickResultStillTrue({ ...failed, status: 'completed' }, []), false);
  assert.equal(pickResultStillTrue(null, []), false);
});
