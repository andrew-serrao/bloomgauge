// The first paid request after a switch (native/first_request.py): the Manager's planned
// change. The page side of native/test_first_request.py.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  readFirstRequest,
  readManager,
  readManagerSummary,
  withSummary,
} from './optimizer-manager.ts';

const now = 1_790_000_000;
const GEMMA = 'gemma-4-26b-qat-4bit';
const GPT = 'gpt-oss-20b';
const BUSY =
  'First paid request usually within 2 min; about 1 in 6 switches waits 10+ min.';
const QUIET =
  'First paid request usually within about 5 min; about 1 in 4 waits 10+ min.';

const line = (kind, text, source = 'network') => ({
  kind,
  source,
  text,
  pressure: 0.7,
  queued: 0,
  switches: source === 'mac' ? 102 : null,
  medianSeconds: 69,
  slowShare: 0.176,
});
test('the Manager’s planned change carries the line for the model it switches to', () => {
  const notice = {
    model: GEMMA,
    from: GPT,
    at: now,
    until: now + 7200,
    usdPerHour: 0.048,
    ownUsdPerHour: 0.011,
    currentUsdPerHour: null,
    cell: 'M5 Pro|48',
    firstRequest: line('busy', BUSY),
  };
  const view = readManager({
    strategy: 'manager',
    active: true,
    home: { model: GPT, source: 'current', at: now },
    homeNotice: notice,
    pinned: false,
    blocked: [],
  });
  assert.deepEqual(view.homeNotice.firstRequest, {
    kind: 'busy',
    source: 'network',
    text: BUSY,
  });
  // The 3-second control summary moves the deadline but keeps the line.
  const summary = readManagerSummary({
    at: now + 3,
    active: true,
    home: GPT,
    pinned: false,
    homeNotice: { model: GEMMA, from: GPT, at: now, until: now + 3600 },
  });
  const merged = withSummary(view, summary);
  assert.equal(merged.homeNotice.until, now + 3600);
  assert.equal(merged.homeNotice.firstRequest.text, BUSY);
  // Without one (an older backend) or malformed: no line.
  const plain = readManager({
    ...view,
    homeNotice: { ...notice, firstRequest: undefined },
  });
  assert.equal(plain.homeNotice.firstRequest, null);
  assert.equal(
    readFirstRequest({ kind: 'busy', source: 'cloud', text: BUSY }),
    null,
  );
  assert.equal(
    readFirstRequest({ kind: 'busy', source: 'mac', text: '' }),
    null,
  );
  assert.deepEqual(readFirstRequest(line('quiet', QUIET, 'mac')), {
    kind: 'quiet',
    source: 'mac',
    text: QUIET,
  });
});
