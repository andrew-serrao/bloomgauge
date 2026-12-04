// The switch readout's shared shape (1.61 G1): lib/switch-readout.ts against the golden payloads
// in native/switch_readout_golden.json, which native/test_switch_readout.py builds from the same
// recorded steps.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  LIGHT_IDS,
  ROW_CATALOG,
  focusLight,
  headerLight,
  isLive,
  isSteady,
  kindChip,
  lightName,
  macNow,
  mmss,
  modelPill,
  clockText,
  readSwitchReadout,
  stateWord,
} from './switch-readout.ts';

const golden = JSON.parse(
  readFileSync(
    new URL('../native/switch_readout_golden.json', import.meta.url),
    'utf8',
  ),
);
const snapshots = golden.cases.flatMap((c) =>
  c.phases.flatMap((p) => p.snapshots.map((s) => ({ ...s, case: c.id }))),
);
const CT = 'America/Chicago';

test('the catalog is the golden file’s: six lights, eleven rows, steps 0 to 10 once each', () => {
  assert.deepEqual([...LIGHT_IDS], golden.stages);
  assert.deepEqual(
    ROW_CATALOG.map((r) => ({ ...r })),
    golden.rowCatalog,
  );
  assert.deepEqual(
    ROW_CATALOG.map((r) => r.step).sort((a, b) => a - b),
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10],
  );
  for (const id of LIGHT_IDS) {
    assert.ok(
      ROW_CATALOG.some((r) => r.light === id),
      `${id} has a row`,
    );
  }
});

test('the golden file covers every kind', () => {
  const kinds = new Set(snapshots.map((s) => s.expected.kind));
  assert.deepEqual(
    [...kinds].sort((a, b) => a.localeCompare(b)),
    [
      'checking',
      'done',
      'failed',
      'held',
      'notready',
      'ready',
      'restored',
      'restoring',
      'switching',
    ],
  );
});

test('every golden payload reads back unchanged', () => {
  for (const s of snapshots) {
    assert.deepEqual(
      readSwitchReadout(s.expected),
      s.expected,
      `${s.case} ${s.label}`,
    );
  }
});

test('the header light, MODEL pill, chip, light names and state words match the approved wording', () => {
  for (const s of snapshots) {
    const r = readSwitchReadout(s.expected);
    const at = `${s.case} ${s.label} (${r.kind})`;
    assert.deepEqual(headerLight(r), s.ui.headerLight, `${at} header light`);
    assert.deepEqual(modelPill(r), s.ui.modelPill, `${at} pill`);
    assert.deepEqual(
      kindChip(r.kind),
      { chip: s.ui.header.chip, tone: s.ui.header.tone },
      `${at} chip`,
    );
    assert.deepEqual(
      r.stages.map((st) => lightName(st.id, r.kind)),
      s.ui.lightNames,
      `${at} names`,
    );
    assert.deepEqual(
      r.stages.map((st) => stateWord(st.state, r.kind)),
      s.ui.stateWords,
      `${at} words`,
    );
    assert.equal(focusLight(r), s.ui.focusLight, `${at} focus`);
  }
});

test('steady and live kinds', () => {
  assert.deepEqual(['ready', 'notready', 'checking'].map(isSteady), [
    true,
    true,
    true,
  ]);
  assert.deepEqual(
    ['switching', 'held', 'failed', 'restoring', 'done', 'restored'].map(
      isSteady,
    ),
    [false, false, false, false, false, false],
  );
  assert.deepEqual(['switching', 'restoring'].map(isLive), [true, true]);
  assert.equal(isLive('held'), false);
});

test('clock text and elapsed time follow the Mac’s clock', () => {
  const normal = golden.cases.find((c) => c.id === 'normal').phases[0];
  const first = normal.snapshots[0].expected;
  assert.equal(clockText(first.startedAt, true, CT), '4:46:48 PM');
  assert.equal(clockText(first.startedAt, false, CT), '4:46 PM');
  assert.equal(mmss(20.4), '0:20');
  assert.equal(mmss(896.2), '14:56');
  assert.equal(mmss(-3), '0:00');
  // 9 s after the payload arrived: its time plus 9, whatever this device’s clock says.
  assert.equal(macNow(first, 1_000_000, 1_009_000), first.at + 9);
  // A device clock that stepped back never runs the Mac’s time backwards.
  assert.equal(macNow(first, 1_000_000, 990_000), first.at);
  // The wording in the card header uses the same clock.
  const header = normal.snapshots[3].ui.header;
  assert.ok(header.sub.endsWith(clockText(first.startedAt, true, CT)));
});

test('a malformed payload reads as nothing, never as red or green', () => {
  const good = snapshots[0].expected;
  assert.equal(readSwitchReadout(null), null);
  assert.equal(readSwitchReadout('ready'), null);
  assert.equal(readSwitchReadout({}), null);
  assert.equal(readSwitchReadout({ ...good, kind: 'working' }), null);
  assert.equal(readSwitchReadout({ ...good, at: 'now' }), null);
  assert.equal(readSwitchReadout({ ...good, at: Number.NaN }), null);
  assert.equal(
    readSwitchReadout({ ...good, stages: good.stages.slice(1) }),
    null,
  );
  assert.equal(
    readSwitchReadout({
      ...good,
      stages: good.stages.map((s, i) => (i ? s : { ...s, state: 'green' })),
    }),
    null,
  );
  assert.equal(readSwitchReadout({ ...good, rows: good.rows.slice(1) }), null);
  assert.equal(readSwitchReadout({ ...good, rows: 'none' }), null);
});

test('a missing number is hidden, never 0 or NaN', () => {
  const good = golden.cases
    .find((c) => c.id === 'normal')
    .phases[0].snapshots.at(-2).expected;
  const bad = readSwitchReadout({
    ...good,
    startedAt: 'soon',
    endedAt: Number.POSITIVE_INFINITY,
    estimateSeconds: 0,
    downtimeSeconds: -1,
    nextTryAt: Number.NaN,
    lastReadyAt: null,
    readySince: undefined,
    notEarningSince: '5:25',
    attempt: 0,
    stages: good.stages.map((s) => ({ ...s, since: 'x', at: Number.NaN })),
    rows: good.rows.map((r) => ({ ...r, at: undefined, detail: 7 })),
  });
  for (const key of [
    'startedAt',
    'endedAt',
    'estimateSeconds',
    'downtimeSeconds',
    'nextTryAt',
    'lastReadyAt',
    'readySince',
    'notEarningSince',
  ]) {
    assert.equal(bad[key], null, key);
  }
  assert.equal(bad.attempt, 1);
  assert.ok(bad.stages.every((s) => s.since === null && s.at === null));
  assert.ok(bad.rows.every((r) => r.at === null && r.detail === ''));
});

test('the log is kept to its newest entries and drops entries without a time or title', () => {
  const good = snapshots[0].expected;
  const log = [
    ...Array.from({ length: 70 }, (_, i) => ({
      at: 1000 + i,
      title: `entry ${i}`,
      text: '',
    })),
    { at: Number.NaN, title: 'no time', text: '' },
    { at: 5, title: '', text: 'no title' },
  ];
  const read = readSwitchReadout({ ...good, log });
  assert.equal(read.log.length, 60);
  assert.equal(read.log.at(-1).title, 'entry 69');
  assert.equal(read.log[0].title, 'entry 10');
});
