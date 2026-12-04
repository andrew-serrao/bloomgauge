// More › This Mac › Disk writes (lib/disk-writes.ts) and the Qwen note above Confirm.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  QWEN_WRITES_NOTE,
  bytesText,
  diskWritesView,
  isQwen,
  readDiskWrites,
  writesNote,
} from './disk-writes.ts';
import { confirmText } from './mode-confirm.ts';

const GB = 1e9;
const base = {
  available: true,
  windowSeconds: 86400,
  countedSeconds: 86400,
  darkbloomBytes: 85 * GB,
  macBytes: 1.66e12,
  heavyBytes: 500 * GB,
};

test('sizes are decimal, one decimal under 10', () => {
  assert.equal(bytesText(85.4 * GB), '85 GB');
  assert.equal(bytesText(9.34 * GB), '9.3 GB');
  assert.equal(bytesText(1.66e12), '1.7 TB');
  assert.equal(bytesText(230e6), '230 MB');
  assert.equal(bytesText(500 * GB), '500 GB');
});

test('the answer is checked before it is shown', () => {
  assert.deepEqual(readDiskWrites(base), base);
  assert.equal(readDiskWrites({ ...base, darkbloomBytes: 'x' }), null);
  assert.equal(readDiskWrites({ ...base, heavyBytes: 0 }), null);
  assert.equal(readDiskWrites(null), null);
  assert.equal(readDiskWrites({ available: false }).available, false);
});

test('two bars on one scale, nothing amber under the line', () => {
  const v = diskWritesView(base);
  assert.equal(v.state, 'ok');
  assert.equal(v.heavy, false);
  assert.equal(v.line, null);
  assert.equal(v.counted, null);
  assert.deepEqual(
    v.rows.map((r) => [r.label, r.text]),
    [
      ['Darkbloom', '85 GB'],
      ['This Mac', '1.7 TB'],
    ],
  );
  assert.equal(v.rows[1].share, 1);
  assert.ok(Math.abs(v.rows[0].share - 85 / 1660) < 1e-9);
});

test('over 500 GB from Darkbloom is amber with the plain line; the Mac total alone never is', () => {
  const heavy = diskWritesView({ ...base, darkbloomBytes: 620 * GB });
  assert.equal(heavy.heavy, true);
  assert.equal(
    heavy.line,
    'Darkbloom wrote over 500 GB. Heavy writing wears your SSD faster.',
  );
  assert.match(heavy.info, /Amber above 500 GB for Darkbloom\.$/);
  assert.equal(diskWritesView({ ...base, macBytes: 4e12 }).heavy, false);
  assert.equal(diskWritesView({ ...base, darkbloomBytes: 500 * GB }).heavy, true);
  assert.equal(diskWritesView({ ...base, darkbloomBytes: 499 * GB }).heavy, false);
});

test('a short count says so; the states without numbers', () => {
  assert.equal(
    diskWritesView({ ...base, countedSeconds: 6 * 3600 }).counted,
    'Counted for 6 h so far.',
  );
  assert.equal(
    diskWritesView({ ...base, countedSeconds: 20 * 60 }).counted,
    'Counted for 20 min so far.',
  );
  assert.equal(
    diskWritesView({ ...base, darkbloomBytes: null, macBytes: null }).state,
    'counting',
  );
  assert.equal(diskWritesView({ available: false }).state, 'unavailable');
  assert.equal(diskWritesView(null).state, 'unavailable');
  const macOnly = diskWritesView({ ...base, darkbloomBytes: null });
  assert.deepEqual(macOnly.rows.map((r) => r.key), ['mac']);
});

test('Qwen models get the note, others none', () => {
  assert.ok(isQwen('EigenLabs/Qwen3.8-27B-4bit-mtp'));
  assert.ok(isQwen('qwen3.5-35b-a3b'));
  assert.ok(!isQwen('gemma-4-26b-qat-4bit'));
  assert.equal(writesNote(['gemma-4-26b-qat-4bit']), null);
  assert.equal(writesNote(['gemma-4-26b-qat-4bit', 'Qwen3.5-9B']), QWEN_WRITES_NOTE);
});

const applied = (over = {}) => ({
  mode: 'manual',
  serving: ['gemma-4-26b-qat-4bit'],
  running: true,
  home: null,
  takeover: null,
  enrolled: false,
  canJoin: false,
  ...over,
});
const preview = (over = {}) => ({
  mode: 'manual',
  picks: [],
  runFor: 0,
  then: 'previous',
  change: '',
  home: '',
  ...over,
});
const name = (id) => id;
const QWEN = 'EigenLabs/Qwen3.8-27B-4bit-mtp';

test('Confirm carries the note when it would start Qwen', () => {
  const start = confirmText(applied(), preview({ picks: [QWEN] }), name);
  assert.equal(start.ready, true);
  assert.equal(start.note, QWEN_WRITES_NOTE);
  // A timed run is a trial: same note.
  const trial = confirmText(applied(), preview({ picks: [QWEN], runFor: 1 }), name);
  assert.equal(trial.note, QWEN_WRITES_NOTE);
  // The Manager's Change model.
  const trip = confirmText(
    applied({ mode: 'manager', home: 'gemma-4-26b-qat-4bit' }),
    preview({ mode: 'manager', change: QWEN }),
    name,
  );
  assert.equal(trip.note, QWEN_WRITES_NOTE);
});

test('no note for Gemma, for Qwen already running, or when Confirm is disabled', () => {
  assert.equal(
    confirmText(applied(), preview({ picks: ['gemma-4-26b-qat-4bit', 'other'] }), name).note,
    undefined,
  );
  assert.equal(
    confirmText(
      applied({ serving: [QWEN] }),
      preview({ mode: 'manager', change: QWEN }),
      name,
    )?.note,
    undefined,
  );
  const blocked = confirmText(applied({ enrolled: true }), preview({ picks: [QWEN] }), name);
  assert.equal(blocked.ready, false);
  assert.equal(blocked.note, undefined);
});
